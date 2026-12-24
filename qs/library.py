"""The shop library: workholding files, machines, and named stacks per machine.

A plain JSON file (no Fusion dependency) that can live on a shared drive.

  workholding  {urn: {urn, name, kind, joint_origins, jaw_interface?, jaw_counts?,
                      notes, updated}}
  machines     {id: {id, name, plates: [urn, ...], stock: StockRule dict,
                     fusion_machine: str, notes, wcs?: {'op1': 'stock_top'|'pallet'|'stock_bottom'}}}
  stacks       {id: {id, name, machine, adapter: {urn, position, rotation} | None,
                     plate: {urn, position, pattern, rotation} | None,
                     fixture: urn, mount: joint origin name (fixtures only),
                     jaws: {urn, position, reversed, seat, count?} | None,
                     offsets: {x_cm, y_cm, z_cm, rot_deg}, notes}}

A stack is everything the New Job dialog needs to build a station except the part itself.
"""

import copy
import datetime
import json
import os
import re
import tempfile

from . import names as nm
from . import reach as RE
from .orient import StockRule

SCHEMA = 1
DEFAULT_PATH = os.path.join(os.path.expanduser('~'), 'Documents', 'QuickStack', 'library.json')


class LibraryError(ValueError):
    pass


TABLES = ('workholding', 'machines', 'stacks')


def merge_tables(base, ours, theirs):
    """Three-way merge of library tables, entry by entry.

    base: the tables as they were when this computer loaded the library; ours: this computer's
    tables now; theirs: what is in the file now (someone else saved meanwhile). Entries we added,
    changed or removed since base are applied on top of theirs; everything else is theirs, so
    another computer's edits are kept. When both changed the same entry, ours wins.
    Returns (merged tables, list of 'table/key' entries both sides changed)."""
    merged, clashes = {}, []
    for t in TABLES:
        b, o, th = base.get(t, {}), ours.get(t, {}), dict(theirs.get(t, {}))
        for key in set(b) | set(o):
            if o.get(key) == b.get(key):
                continue                                  # we didn't touch it
            if key in th and th.get(key) != b.get(key):
                clashes.append('{}/{}'.format(t, key))
            if key in o:
                th[key] = o[key]                          # we added or changed it
            else:
                th.pop(key, None)                         # we removed it
        merged[t] = th
    return merged, clashes


# Where new setups put their WCS. OP 1's is Settings > Defaults, or the machine's own choice; OP 2's is
# picked per job in Orient. 'Top' is the side toward the spindle in that op, 'bottom' the side on the jaws.
WCS_MODEL_TOP = 'model_top'        # the part's box, top center
WCS_STOCK_TOP = 'stock_top'        # stock box, top center
WCS_PALLET = 'pallet'              # where the stack sits on the machine: the plate's FM_PlateMount
WCS_STOCK_BOTTOM = 'stock_bottom'  # stock box, bottom center
WCS_MODEL_BOTTOM = 'model_bottom'  # OP 2: the part's side down on the jaws, center
WCS_LABELS = {WCS_MODEL_TOP: 'Model Top Center',
              WCS_STOCK_TOP: 'Stock Top Center',
              WCS_PALLET: 'Pallet Top Center',
              WCS_STOCK_BOTTOM: 'Stock Bottom Center',
              WCS_MODEL_BOTTOM: 'Model Bottom Center'}
OP1_WCS = (WCS_STOCK_TOP, WCS_STOCK_BOTTOM, WCS_MODEL_TOP, WCS_PALLET)
OP2_WCS = (WCS_PALLET, WCS_MODEL_TOP, WCS_MODEL_BOTTOM)
OP2_WCS_DEFAULT = WCS_PALLET
WCS_SETUPS = ('op1',)

# Work offsets (Fusion's setup 'WCS Offset', job_workOffset): 1 = G54 ... 6 = G59.
WORK_OFFSETS = tuple((n, 'G{}'.format(53 + n)) for n in range(1, 7))
OP1_OFFSET = 1                     # OP 1 is always G54
OP2_OFFSETS = WORK_OFFSETS[1:]     # OP 2: G55-G59 (G54 is OP 1's)
OP2_OFFSET_DEFAULT = 2             # OP 2 defaults to G55, picked per job in Orient


def op2_offset(value):
    """A job's OP 2 work offset number (2-6, G55-G59), G55 (2) when unset, G54 or out of range."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return OP2_OFFSET_DEFAULT
    return n if any(n == k for k, _ in OP2_OFFSETS) else OP2_OFFSET_DEFAULT


def offset_label(n):
    return dict(WORK_OFFSETS).get(n, 'G{}'.format(53 + n))


def clean_wcs(wcs):
    """A machine's {'op1': choice}. Unknown or missing is Stock Top Center (machines saved by 0.40
    with 'part' included); the old per-machine 'op2' is dropped, OP 2 is chosen per job now."""
    wcs = wcs if isinstance(wcs, dict) else {}
    return {'op1': wcs.get('op1') if wcs.get('op1') in OP1_WCS else WCS_STOCK_TOP}


def machine_wcs(machine, setup_key='op1'):
    """The OP 1 WCS choice a machine sets (Stock Top Center if none)."""
    return clean_wcs((machine or {}).get('wcs'))['op1'] if setup_key == 'op1' else None


def op2_wcs(choice):
    """A job's OP 2 WCS choice, Pallet Top Center when unset or unknown."""
    return choice if choice in OP2_WCS else OP2_WCS_DEFAULT


def _now():
    return datetime.datetime.now().isoformat(timespec='seconds')


def slug(text):
    s = re.sub(r'[^a-z0-9]+', '-', text.strip().lower()).strip('-')
    return s or 'item'


def atomic_write_json(path, data):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.qs_', suffix='.json', dir=folder or None)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, sort_keys=True)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


class Library(object):

    def __init__(self, path=None):
        self.path = path or DEFAULT_PATH
        self.workholding = {}
        self.machines = {}
        self.stacks = {}
        self.read_only = None        # a reason string when the library can't be saved (offline)
        self.after_save = []         # callbacks run after a successful save
        self.load()

    # ------------------------------------------------------------ file

    def load(self):
        self.workholding, self.machines, self.stacks = {}, {}, {}
        self._base = {t: {} for t in TABLES}
        if not os.path.exists(self.path):
            return
        with open(self.path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if data.get('schema', 1) > SCHEMA:
            raise LibraryError('This library was written by a newer QuickStack: ' + self.path)
        self.workholding = data.get('workholding', {})
        self.machines = data.get('machines', {})
        self.stacks = data.get('stacks', {})
        self._base = copy.deepcopy(self._tables())

    def _tables(self):
        return {'workholding': self.workholding, 'machines': self.machines, 'stacks': self.stacks}

    def save(self):
        if self.read_only:
            raise LibraryError(self.read_only)
        self.merged_clashes = []
        # Someone else (another computer on a shared drive) may have saved since we loaded:
        # merge their changes in instead of writing over them.
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                now = json.load(f)
        except (OSError, ValueError):
            now = None
        base = getattr(self, '_base', None)
        if now is not None and base is not None:
            theirs = {t: now.get(t, {}) for t in TABLES}
            if theirs != base:
                merged, self.merged_clashes = merge_tables(base, self._tables(), theirs)
                self.workholding, self.machines, self.stacks = (merged['workholding'],
                                                                merged['machines'], merged['stacks'])
        atomic_write_json(self.path, {'schema': SCHEMA, 'workholding': self.workholding,
                                      'machines': self.machines, 'stacks': self.stacks})
        self._base = copy.deepcopy(self._tables())
        for fn in self.after_save:
            fn(self.path)

    def _unique_id(self, table, name, current=None):
        base = slug(name)
        new_id, n = base, 2
        while new_id in table and new_id != current:
            new_id = '{}-{}'.format(base, n)
            n += 1
        return new_id

    # ------------------------------------------------------------ workholding

    def register(self, urn, name, kind, joint_origins, jaw_interface='', jaw_counts=None,
                 notes='', grip=None, ranges_cm=None, centering=True,
                 carriage=None, range_jaw=None, reach=None):
        """Add or update a workholding file. Raises LibraryError if its joint origins don't fit.
        range_jaw: urn of the jaw a vise's clamping range is for. reach: a jaw's measured distances
        (reach.measure); the two together give the range of every other jaw."""
        if not urn:
            raise LibraryError('Save the design before registering it (it has no URN yet).')
        errs = nm.validate(kind, joint_origins)
        if kind in (nm.VISE, nm.CHUCK, nm.HARD_JAW, nm.SOFT_JAW) and not jaw_interface.strip():
            errs.append('Enter a jaw type (e.g. "6in Kurt") so jaws can be matched to it.')
        if kind == nm.CHUCK and not jaw_counts:
            errs.append('Enter the jaw counts this chuck can run, e.g. 3, 6.')
        if kind == nm.VISE and carriage:
            ce = self.item(carriage)
            if ce is None or ce['kind'] != nm.CARRIAGE:
                errs.append('The sliding carrier is not a registered sliding carrier.')
            elif nm.has(joint_origins, nm.SLIDE) and not nm.has(ce['joint_origins'], nm.SLIDE):
                errs.append('{} has no FM_Slide (its bottom on the ways). Rig it again with Slide picked.'.format(
                    ce['name']))
        if kind == nm.VISE and nm.has(joint_origins, nm.SLIDE) and not carriage \
                and any(n == [1] for n in nm.jaw_seats(joint_origins).values()):
            errs.append('This vise has a slide surface but no jaw 2 mount: pick its Sliding carrier.')
        if kind in nm.JAWED and ranges_cm:
            ce = self.item(carriage) if kind == nm.VISE and carriage else None
            positions = nm.vise_positions(joint_origins, (ce or {}).get('joint_origins'))
            allowed = nm.range_keys(positions)
            for pos in ranges_cm:
                if pos not in allowed:
                    errs.append('Clamping range given for jaw position {}, but this {} has no position {} '
                                '(it has {}; add R for reversed jaws, e.g. AR).'.format(
                                    pos, 'vise' if kind == nm.VISE else 'chuck', pos.rstrip('R') or pos,
                                    ', '.join(positions) or 'none'))
        if kind in nm.JAWED and ranges_cm and range_jaw:
            if (self.item(range_jaw) or {}).get('kind') not in nm.JAWS:
                errs.append('The jaw the clamping range is for is not a registered hard or soft jaw.')
        if errs:
            raise LibraryError('\n'.join(errs))
        entry = self.workholding.get(urn, {'urn': urn, 'added': _now()})
        entry.update({'name': name.strip() or urn, 'kind': kind,
                      'joint_origins': sorted(joint_origins), 'notes': notes, 'updated': _now()})
        for key, value in (('jaw_interface', jaw_interface.strip() or None),
                           ('jaw_counts', list(jaw_counts) if kind == nm.CHUCK else None),
                           ('cut_opening_cm', None),   # before 0.43.5; the gap is set per job in Orient
                           ('grip', dict(grip) if kind == nm.HARD_JAW and grip
                            and grip.get('type') == nm.GRIP_DOVETAIL else None),
                           ('ranges_cm', {k: list(v) for k, v in ranges_cm.items()}
                            if kind in nm.JAWED and ranges_cm else None),
                           ('range_jaw', range_jaw if kind in nm.JAWED and ranges_cm and range_jaw else None),
                           ('reach_cm', copy.deepcopy(reach) if kind in nm.JAWS and reach else None),
                           ('centering', False if kind == nm.VISE and not centering else None),
                           ('carriage', carriage if kind == nm.VISE and carriage else None)):
            if value is None:
                entry.pop(key, None)
            else:
                entry[key] = value
        self.workholding[urn] = entry
        return entry

    def item(self, urn):
        return self.workholding.get(urn)

    def of_kind(self, *kinds):
        return sorted((e for e in self.workholding.values() if e['kind'] in kinds),
                      key=lambda e: e['name'].lower())

    def jaw_type_warning(self, kind, jaw_type, urn=None):
        """For Register: a warning when this jaw type pairs with nothing on the other side (jaws
        with no vise / chuck of the same type, or a vise with no jaws of its type), listing what
        is there, so the text can be matched before saving. None when it matches, or when there is
        nothing on the other side yet. `urn` (the file being registered) is left out."""
        if not (jaw_type or '').strip():
            return None
        if kind in nm.JAWS:
            others, what = self.of_kind(*nm.JAWED), 'vise or chuck'
        elif kind in nm.JAWED:
            others, what = self.of_kind(*nm.JAWS), 'jaws'
        else:
            return None
        others = [e for e in others if e['urn'] != urn]
        if not others:
            return None
        want = _iface({'jaw_interface': jaw_type})
        if any(_iface(e) == want for e in others):
            return None
        listed = ', '.join('{} ("{}")'.format(e['name'], e.get('jaw_interface') or '') for e in others)
        if kind in nm.JAWS:
            return ('No {} in the library has jaw type "{}", so Stack won\'t offer these jaws for any '
                    'vise. Type the same text as the vise they fit: {}.'.format(what, jaw_type.strip(), listed))
        return ('No jaws in the library have jaw type "{}", so Stack will have no jaws to offer for this '
                'vise. Use the same text as its jaws: {}.'.format(jaw_type.strip(), listed))

    def jaws_for(self, holder_urn):
        holder = self.item(holder_urn)
        if not holder or holder['kind'] not in nm.JAWED:
            return []
        return self.jaws_of_type(holder.get('jaw_interface'))

    def jaws_of_type(self, jaw_type):
        want = _iface({'jaw_interface': jaw_type})
        return [j for j in self.of_kind(*nm.JAWS) if _iface(j) == want]

    def range_jaw_guess(self, jaw_type, urn=None):
        """For Register: the jaw a vise's clamping range is for. The one it was saved with, else the
        only hard jaw of its type (vendors give the range for their hard jaws), else None."""
        fits = self.jaws_of_type(jaw_type)
        saved = (self.item(urn) or {}).get('range_jaw')
        if any(j['urn'] == saved for j in fits):
            return saved
        hard = [j for j in fits if j['kind'] == nm.HARD_JAW]
        return hard[0]['urn'] if len(hard) == 1 else None

    def remove_item(self, urn):
        """Remove a workholding entry. Refuses while a stack still uses it."""
        users = [s['name'] for s in self.stacks.values() if urn in _stack_urns(s)]
        if users:
            raise LibraryError('Still used by stack(s): ' + ', '.join(sorted(users)))
        users = [m['name'] for m in self.machines.values() if urn in m.get('plates', [])]
        if users:
            raise LibraryError('Still listed as a plate on: ' + ', '.join(sorted(users)))
        users = [w['name'] for w in self.workholding.values() if w.get('carriage') == urn]
        if users:
            raise LibraryError('Still the sliding carrier of: ' + ', '.join(sorted(users)))
        users = [w['name'] for w in self.workholding.values() if w.get('range_jaw') == urn]
        if users:
            raise LibraryError('Still the jaw the clamping range is for on: {}. Pick another in Register '
                               '(Range above is for) first.'.format(', '.join(sorted(users))))
        return self.workholding.pop(urn, None) is not None

    # ------------------------------------------------------------ machines

    def save_machine(self, name, plates=(), stock=None, fusion_machine='', notes='', machine_id=None,
                     wcs=None):
        if not name.strip():
            raise LibraryError('A machine needs a name.')
        for urn in plates:
            e = self.item(urn)
            if not e or e['kind'] not in nm.MACHINE_PLATES:
                raise LibraryError('Not a registered plate or adapter plate: {}'.format(urn))
        clash = [m for m in self.machines.values()
                 if m['name'].strip().lower() == name.strip().lower() and m['id'] != machine_id]
        if clash:
            raise LibraryError('There is already a machine named "{}".'.format(name.strip()))
        mid = machine_id or self._unique_id(self.machines, name)
        rule = stock if isinstance(stock, StockRule) else StockRule.from_dict(stock)
        self.machines[mid] = {'id': mid, 'name': name.strip(), 'plates': list(plates),
                              'stock': rule.to_dict(), 'fusion_machine': fusion_machine,
                              'notes': notes, 'wcs': clean_wcs(wcs)}
        return self.machines[mid]

    def machine_list(self):
        return sorted(self.machines.values(), key=lambda m: m['name'].lower())

    def stock_rule(self, machine_id):
        return StockRule.from_dict(self.machines[machine_id].get('stock'))

    def remove_machine(self, machine_id):
        used = [s['name'] for s in self.stacks.values() if s['machine'] == machine_id]
        if used:
            raise LibraryError('Remove or move its stacks first: ' + ', '.join(sorted(used)))
        return self.machines.pop(machine_id, None) is not None

    # ------------------------------------------------------------ stacks

    def save_stack(self, stack):
        """Validate and store a stack dict. Returns the stored stack (with its id)."""
        stack = dict(stack)
        stack.setdefault('plate', None)
        stack.setdefault('adapter', None)
        stack.setdefault('jaws', None)
        stack.setdefault('mount', '')
        stack.setdefault('notes', '')
        stack['offsets'] = dict({'x_cm': 0.0, 'y_cm': 0.0, 'z_cm': 0.0, 'rot_deg': 0.0},
                                **(stack.get('offsets') or {}))
        errs = self.check_stack(stack)
        clash = [x for x in self.stacks.values()
                 if x['machine'] == stack.get('machine') and x['id'] != stack.get('id')
                 and x['name'].strip().lower() == (stack.get('name') or '').strip().lower()]
        if clash:
            errs.append('This machine already has a stack named "{}".'.format(stack['name'].strip()))
        if errs:
            raise LibraryError('\n'.join(errs))
        stack['name'] = stack['name'].strip()
        stack['id'] = stack.get('id') or self._unique_id(self.stacks, stack['name'])
        self.stacks[stack['id']] = stack
        return stack

    def stacks_for(self, machine_id):
        return sorted((s for s in self.stacks.values() if s['machine'] == machine_id),
                      key=lambda s: s['name'].lower())

    def remove_stack(self, stack_id):
        return self.stacks.pop(stack_id, None) is not None

    def check_stack(self, s):
        """Every reason this stack can't be built, as readable messages."""
        errs = []
        if not (s.get('name') or '').strip():
            errs.append('The stack needs a name.')
        machine = self.machines.get(s.get('machine'))
        if machine is None:
            errs.append('Unknown machine "{}".'.format(s.get('machine')))

        fixture = self.item(s.get('fixture'))
        if fixture is None:
            errs.append('Pick a vise, chuck or fixture.')
            return errs
        if fixture['kind'] not in nm.MOUNTABLE:
            errs.append('"{}" is a {} and cannot be the main workholding.'.format(
                fixture['name'], nm.KIND_LABELS[fixture['kind']].lower()))
            return errs
        if fixture['kind'] == nm.CHUCK:
            # Register accepts chucks, but placing one isn't finished: refuse here rather than fail
            # halfway through Orient.
            errs.append('Chuck stacks can\'t be built yet (chuck support isn\'t finished). Use a vise or '
                        'a fixture for now.')
        fkeys = fixture['joint_origins']

        adapter = s.get('adapter')
        if adapter:
            ae = self.item(adapter.get('urn'))
            if ae is None or ae['kind'] != nm.ADAPTER:
                errs.append('The adapter plate is not a registered adapter plate.')
            else:
                if machine is not None and machine.get('plates') and ae['urn'] not in machine['plates']:
                    errs.append('{} is not on {}.'.format(ae['name'], machine['name']))
                if adapter.get('position') not in nm.adapter_spots(ae['joint_origins']):
                    errs.append('{} has no mounting spot "{}".'.format(ae['name'], adapter.get('position')))
                if adapter.get('rotation', 0) not in nm.ROTATIONS:
                    errs.append('Rotation on the adapter plate must be 0, 90, 180 or 270.')
            if not s.get('plate') and nm.bottom_point(fkeys) is None:
                errs.append('{} has no bottom point to bolt onto the adapter plate (FM_Bottom or a '
                            'FM_ZP_ stud). Rig it again.'.format(fixture['name']))

        plate = s.get('plate')
        if plate:
            pe = self.item(plate.get('urn'))
            if pe is None or pe['kind'] != nm.PLATE:
                errs.append('The plate is not a registered zero point plate.')
            else:
                if machine is not None and machine.get('plates') and pe['urn'] not in machine['plates']:
                    errs.append('{} is not on {}.'.format(pe['name'], machine['name']))
                pats = nm.plate_receivers(pe['joint_origins']).get(plate.get('position'))
                if pats is None:
                    errs.append('{} has no position "{}".'.format(pe['name'], plate.get('position')))
                elif plate.get('pattern') not in pats:
                    errs.append('Position {} on {} has no {} receiver.'.format(
                        plate.get('position'), pe['name'], plate.get('pattern')))
                if not s.get('riser') and plate.get('pattern') not in nm.studs(fkeys):
                    errs.append('{} has no {} stud (FM_ZP_{}).'.format(
                        fixture['name'], plate.get('pattern'), plate.get('pattern')))
                if plate.get('rotation', 0) not in nm.ROTATIONS:
                    errs.append('Plate rotation must be 0, 90, 180 or 270.')

        plate2 = s.get('plate2')
        if plate2:
            if not plate:
                errs.append('A second vise needs a zero point plate.')
            elif fixture['kind'] != nm.VISE:
                errs.append('A second vise needs a vise as the workholding.')
            else:
                pe = self.item(plate.get('urn'))
                recv = nm.plate_receivers(pe['joint_origins']) if pe else {}
                if plate2.get('position') == plate.get('position'):
                    errs.append('The second vise needs a different position from the first.')
                elif plate.get('pattern') not in recv.get(plate2.get('position'), []):
                    errs.append('Position {} has no {} receiver for the second vise.'.format(
                        plate2.get('position'), plate.get('pattern')))
                if plate2.get('rotation', 0) not in nm.ROTATIONS:
                    errs.append('Second vise rotation must be 0, 90, 180 or 270.')

        riser = s.get('riser')
        if riser:
            re_ = self.item(riser.get('urn'))
            if not plate:
                errs.append('A riser needs a zero point plate under it.')
            elif re_ is None or re_['kind'] != nm.RISER:
                errs.append('The riser is not a registered riser.')
            else:
                if plate.get('pattern') not in nm.studs(re_['joint_origins']):
                    errs.append('{} has no {} stud to sit on the plate.'.format(re_['name'], plate.get('pattern')))
                rpats = nm.plate_receivers(re_['joint_origins']).get(riser.get('position'))
                if rpats is None:
                    errs.append('{} has no receiver "{}".'.format(re_['name'], riser.get('position')))
                elif riser.get('pattern') not in rpats:
                    errs.append('{} receiver {} is not a {} pattern.'.format(
                        re_['name'], riser.get('position'), riser.get('pattern')))
                elif riser.get('pattern') not in nm.studs(fkeys):
                    errs.append('{} has no {} stud for the riser.'.format(fixture['name'], riser.get('pattern')))
                if riser.get('rotation', 0) not in nm.ROTATIONS:
                    errs.append('Vise rotation on the riser must be 0, 90, 180 or 270.')

        if fixture['kind'] == nm.FIXTURE:
            if s.get('jaws'):
                errs.append('A single-mount fixture does not take jaws.')
            mount = s.get('mount') or nm.MOUNT
            if not nm.has(fkeys, mount):
                errs.append('{} has no joint origin {}.'.format(fixture['name'], mount))
            return errs

        jaws = s.get('jaws')
        if not jaws:
            errs.append('Pick jaws for {}.'.format(fixture['name']))
            return errs
        je = self.item(jaws.get('urn'))
        if je is None or je['kind'] not in nm.JAWS:
            errs.append('The jaws are not a registered hard or soft jaw.')
            return errs
        if _iface(je) != _iface(fixture):
            errs.append('{} ({}) does not fit {} ({}).'.format(
                je['name'], je.get('jaw_interface'), fixture['name'], fixture.get('jaw_interface')))
        if jaws.get('position') not in self.jaw_positions(fixture):
            errs.append('{} has no jaw position "{}".'.format(fixture['name'], jaws.get('position')))
        if (jaws.get('reversed') or jaws.get('position') == 'R') and not nm.is_reversible(je['joint_origins']):
            errs.append('{} has no reversed grip (FM_GripRev). Re-run RigFixture on the jaw file, '
                        'save, and register it again.'.format(je['name']))
        seat = jaws.get('seat', nm.SEAT_STEP)
        allowed = list(nm.jaw_seat_options(je['joint_origins']))
        if fixture['kind'] == nm.VISE and nm.has(fkeys, nm.BASE_TOP):
            allowed.append(nm.SEAT_BASE_TOP)
        if seat not in allowed:
            errs.append('Seat "{}" is not available with {}.'.format(
                nm.SEAT_LABELS.get(seat, seat), je['name']))
        if fixture['kind'] == nm.CHUCK and jaws.get('count') not in fixture.get('jaw_counts', []):
            errs.append('{} runs {} jaws, not {}.'.format(
                fixture['name'], ' or '.join(str(c) for c in fixture.get('jaw_counts', [])),
                jaws.get('count')))
        own = self._ranges_of(s)[1]
        if not errs and own and own[1] <= own[0] + 1e-6:
            errs.append('{} can\'t be used in jaw position {}: the jaws touch before the vise closes that far. '
                        'Pick another position.'.format(je['name'], jaws.get('position')))
        return errs

    def rename_stack(self, stack_id, name):
        st = dict(self.stacks[stack_id], name=name)
        return self.save_stack(st)

    def duplicate_stack(self, stack_id, name):
        import copy
        st = copy.deepcopy(self.stacks[stack_id])
        st.pop('id', None)
        st['name'] = name
        return self.save_stack(st)

    def rename_machine(self, machine_id, name):
        m = self.machines[machine_id]
        rule = StockRule.from_dict(m.get('stock'))
        return self.save_machine(name, m.get('plates', []), rule, m.get('fusion_machine', ''),
                                 m.get('notes', ''), machine_id=machine_id, wcs=m.get('wcs'))

    def remove_machine_and_stacks(self, machine_id):
        for sid in [s['id'] for s in self.stacks.values() if s['machine'] == machine_id]:
            self.stacks.pop(sid)
        return self.machines.pop(machine_id, None) is not None

    def rename_item(self, urn, name):
        if not name.strip():
            raise LibraryError('The name cannot be empty.')
        self.workholding[urn]['name'] = name.strip()
        self.workholding[urn]['updated'] = _now()
        return self.workholding[urn]

    def users_of(self, urn):
        """Names of stacks (and machines, for plates) that use a workholding entry."""
        stacks = sorted(s['name'] for s in self.stacks.values() if urn in _stack_urns(s))
        machines = sorted(m['name'] for m in self.machines.values() if urn in m.get('plates', []))
        return stacks, machines

    def jaw_positions(self, holder):
        """Jaw positions a stack can use on this vise / chuck: its seats, plus its sliding
        carrier's positions (FM_Bolt_B, ...)."""
        carrier = self.item(holder.get('carriage')) if holder.get('carriage') else None
        return nm.vise_positions(holder.get('joint_origins', []), (carrier or {}).get('joint_origins'))

    def _ranges_of(self, stack):
        """(range as entered on the vise, range with the stack's own jaws), each (lo, hi) cm or None.
        The second is None when it can't be worked out (range_note says why)."""
        holder = self.item(stack.get('fixture')) or {}
        jaws = stack.get('jaws') or {}
        ranges = holder.get('ranges_cm') or {}
        turned = bool(jaws.get('reversed')) or jaws.get('position') == 'R'
        entered = ranges.get(nm.range_key(jaws.get('position'), turned, ranges))
        if not entered:
            return None, None
        entered, ref = tuple(entered), holder.get('range_jaw')
        seat = jaws.get('seat') or nm.SEAT_STEP
        if ref and ref == jaws.get('urn') and seat in (nm.SEAT_STEP, nm.SEAT_BASE_TOP):
            return entered, entered                     # the vendor's own numbers, as they are
        return entered, RE.shifted(entered, (self.item(ref) or {}).get('reach_cm'),
                                   (self.item(jaws.get('urn')) or {}).get('reach_cm'), turned, seat)

    def clamp_range(self, stack):
        """(min, max) cm the stack's own jaws can clamp, or None if the vise has no range recorded.
        The range as entered on the vise when it can't be worked out for these jaws."""
        entered, own = self._ranges_of(stack)
        r = own or entered
        return (r[0], max(r)) if r else None

    def ranges_by_jaw(self, ranges_cm, range_jaw, jaw_type):
        """For Register, before the vise is saved: what each jaw of this jaw type gets from the typed
        ranges when they are for range_jaw. [(jaw name, {position: (lo, hi)} or None when it isn't
        measured)], the jaw they are for first. A position the jaws can't be used in has lo == hi,
        one that can't be worked out (range_jaw doesn't reverse) is None; reversed positions are
        left out for jaws that don't reverse."""
        ref = (self.item(range_jaw) or {}).get('reach_cm')
        out = []
        for j in sorted(self.jaws_of_type(jaw_type), key=lambda e: e['urn'] != range_jaw):
            got = {}
            for key, rng in sorted((ranges_cm or {}).items()):
                turned = key.endswith('R')
                if turned and not nm.is_reversible(j['joint_origins']):
                    continue
                r = tuple(rng) if j['urn'] == range_jaw else RE.shifted(rng, ref, j.get('reach_cm'), turned)
                got[key] = (r[0], max(r)) if r else None
            measured = j['urn'] == range_jaw or (ref and j.get('reach_cm'))
            out.append((j['name'], got if measured else None))
        return out

    def range_note(self, stack):
        """Why the stack's clamping range may be wrong for its jaws and what to do, or None."""
        entered, own = self._ranges_of(stack)
        if entered is None or own is not None:
            return None
        holder = self.item(stack['fixture'])
        jaw, ref = self.item((stack.get('jaws') or {}).get('urn')), self.item(holder.get('range_jaw'))
        if jaw is None:
            return None
        if ref is None:
            if len(self.jaws_for(holder['urn'])) < 2:
                return None                             # one jaw: the range can only be for that one
            return ('The clamping range may be wrong for {}. Open {}, click Register and pick the jaw '
                    'under "Range above is for".'.format(jaw['name'], holder['name']))
        again = [e['name'] for e in ((ref, jaw) if ref is not jaw else (jaw,)) if not e.get('reach_cm')]
        turned = bool(stack['jaws'].get('reversed')) or stack['jaws'].get('position') == 'R'
        if not again and RE.grip_reach(ref['reach_cm'], turned) is None:
            return ('The clamping range may be wrong for {} reversed: it is set for {}, which can\'t be '
                    'reversed. Open {}, click Register and pick the right jaw under "Range above is '
                    'for".'.format(jaw['name'], ref['name'], holder['name']))
        if not again:                                   # measured, but without the grip this stack uses
            again = [jaw['name']]
        return ('The clamping range may be wrong for {}: {} not measured yet. Open {} and click '
                'Register again.'.format(jaw['name'], ' and '.join(again) + (' is' if len(again) == 1 else ' are'),
                                         'it' if len(again) == 1 else 'each'))

    def stack_files(self, stack):
        """What placing a stack needs: ([(urn, name)] of its library files, each once, in the order
        they're placed, [what the stack uses that is no longer in the library])."""
        files, gone = [], []

        def need(urn, what):
            entry = self.item(urn)
            if entry is None:
                if what:
                    gone.append(what)
            elif urn not in [u for u, _ in files]:
                files.append((urn, entry['name']))
            return entry
        for part, what in (('adapter', 'adapter plate'), ('plate', None), ('riser', 'riser')):
            if stack.get(part):
                need(stack[part].get('urn'), what)
        holder = need(stack.get('fixture'), 'vise/fixture')
        if holder is not None and holder['kind'] == nm.VISE:
            need((stack.get('jaws') or {}).get('urn'), 'jaws')
            if holder.get('carriage'):
                need(holder['carriage'], None)
        return files, gone

    def broken_stacks(self):
        """{stack name: [problems]} for stacks that no longer validate (e.g. a file re-registered)."""
        out = {}
        for s in self.stacks.values():
            errs = self.check_stack(s)
            if errs:
                out[s['name']] = errs
        return out


def _iface(entry):
    """Jaw interface for matching: only letters and digits count, case ignored, so
    "Makro-Grip 77", "makro grip 77" and "MakroGrip77" all match."""
    return ''.join(c for c in (entry.get('jaw_interface') or '').lower() if c.isalnum())


def _stack_urns(stack):
    urns = {stack.get('fixture')}
    for part in ('adapter', 'plate', 'jaws', 'riser'):   # plate2 reuses the same plate, riser, vise and jaws
        if stack.get(part):
            urns.add(stack[part].get('urn'))
    urns.discard(None)
    return urns
