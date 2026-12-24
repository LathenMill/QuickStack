"""Register command: add the active workholding design to the QuickStack library."""

import json
import os
import traceback

import adsk.core
import adsk.fusion

from . import names as nm
from . import reach as RE
from . import rig as R
from .library import Library, LibraryError, DEFAULT_PATH

ADDIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Settings live outside the add-in folder, so reinstalling or replacing it doesn't wipe them.
CONFIG_DIR = os.path.join(os.path.expanduser('~'), 'Documents', 'QuickStack')
CONFIG_PATH = os.path.join(CONFIG_DIR, 'config.json')
_OLD_CONFIG = os.path.join(ADDIN_DIR, 'config.json')

CMD_ID = 'QuickStack_Register'

def active_design():
    """The active document's design, whichever workspace (Design or Manufacture) is showing."""
    app = adsk.core.Application.get()
    d = adsk.fusion.Design.cast(app.activeProduct)
    if d is not None:
        return d
    try:
        return adsk.fusion.Design.cast(app.activeDocument.products.itemByProductType('DesignProductType'))
    except Exception:
        return None

_handlers = []  # Fusion drops event handlers that aren't referenced


# ------------------------------------------------------------------ config

_CONFIG_NOTES = set()


def load_config():
    from . import config_file
    cfg, note = config_file.load(CONFIG_PATH, _OLD_CONFIG)
    if note and note not in _CONFIG_NOTES:
        _CONFIG_NOTES.add(note)                      # tell the user once per session
        try:
            adsk.core.Application.get().userInterface.messageBox(note, 'QuickStack')
        except Exception:
            pass
    return cfg


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2)


def library_path():
    cfg = load_config()
    if cfg.get('hub_library') and cfg.get('hub_library_folder_id'):
        from .fusion_hublib import CACHE
        return CACHE
    return cfg.get('library_path') or DEFAULT_PATH


def open_library():
    """The library, from Fusion (hub folder) when Settings says so, else from disk."""
    cfg = load_config()
    if cfg.get('hub_library') and cfg.get('hub_library_folder_id'):
        from . import fusion_hublib
        path, ro = fusion_hublib.fetch(cfg)
        lib = Library(path)
        lib.read_only = ro
        if ro and ro not in _CONFIG_NOTES:              # say so once per session, never silently
            _CONFIG_NOTES.add(ro)
            try:
                adsk.core.Application.get().userInterface.messageBox(
                    '{}\n\nChanges to the library can\'t be saved until Fusion can reach the library '
                    'folder again.'.format(ro), 'QuickStack')
            except Exception:
                pass
        lib.after_save.append(fusion_hublib.queue_upload)
        return lib
    return Library(cfg.get('library_path') or DEFAULT_PATH)


# ------------------------------------------------------------------ reading the design

def joint_origin_keys(design):
    """Names of every joint origin: 'FM_X' at top level, 'Occ:FM_X' inside occurrences."""
    root = design.rootComponent
    keys = [jo.name for jo in root.jointOrigins]
    for occ in root.allOccurrences:
        for jo in occ.component.jointOrigins:
            keys.append('{}:{}'.format(occ.name, jo.name))
    return keys


def loose_occurrences(design):
    """Top-level occurrences that will not move with the design (not grounded, no joint)."""
    root = design.rootComponent
    jointed = set()
    for j in list(root.joints) + list(root.asBuiltJoints):
        for side in ('occurrenceOne', 'occurrenceTwo'):
            try:
                occ = getattr(j, side)   # raises when that side is the root/ground
            except Exception:
                occ = None
            if occ:
                jointed.add(occ.name)
    return [o.name for o in root.occurrences
            if not o.isGrounded and not o.isGroundToParent and o.name not in jointed]


def configuration_table(design):
    """Name and row count of the design's configuration table, or None if it has none.

    Design.isConfiguredDesign alone gave false positives on plain imported designs, so
    only an actual top table counts."""
    try:
        table = design.configurationTopTable
    except Exception:
        return None
    if table is None:
        return None
    try:
        rows = table.rows.count
    except Exception:
        rows = '?'
    try:
        name = table.name
    except Exception:
        name = 'configuration table'
    return '{} ({} rows)'.format(name, rows)


def jaw_reach(design):
    """(distances, problem): the jaw's bolt-to-gripping-face distances and how far its bodies stick out
    (reach.measure), from the file's top-level joint origins and visible bodies. Distances are None,
    and problem says what to do, when any of it can't be measured: without the bodies, a jaw that
    sticks out past its gripping face would seem to close further than it can."""
    root = design.rootComponent
    frames = {}
    for jo in root.jointOrigins:
        try:
            m = jo.transform
            frames[jo.name] = [[m.getCell(r, c) for c in range(4)] for r in range(4)]
        except Exception:
            pass
    bolt = nm.find(list(frames), nm.BOLT)
    if bolt is None or nm.find(list(frames), nm.GRIP) is None:
        return None, 'Could not measure this jaw: it needs FM_Bolt and FM_Grip at the top level of the file.'
    b = frames[bolt]
    x, y, o = ([b[r][c] for r in range(3)] for c in (0, 1, 3))
    along, across = adsk.core.Vector3D.create(*x), adsk.core.Vector3D.create(*y)
    mm = adsk.core.Application.get().measureManager
    ends = []
    for body in list(root.bRepBodies) + [q for occ in root.allOccurrences if occ.isLightBulbOn
                                         for q in occ.bRepBodies]:
        if not (body.isSolid and body.isVisible):
            continue
        try:
            box = mm.getOrientedBoundingBox(body, along, across)
            c = box.centerPoint
        except Exception:
            return None, 'Could not measure this jaw: Fusion can\'t measure its body "{}".'.format(body.name)
        mid = (c.x - o[0]) * x[0] + (c.y - o[1]) * x[1] + (c.z - o[2]) * x[2]
        ends += [mid - box.length / 2.0, mid + box.length / 2.0]
    if not ends:
        return None, 'Could not measure this jaw: its bodies are hidden. Show them, then click Register again.'
    return RE.measure(frames, (min(ends), max(ends))), None


# ------------------------------------------------------------------ command

KIND_ITEMS = [(k, nm.KIND_LABELS[k]) for k in nm.KINDS]
NOT_SET = '(not set)'


class _Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            _build(args.command)
        except Exception:
            adsk.core.Application.get().userInterface.messageBox(traceback.format_exc())


def _fit_rows(box, text, chars=32):
    """Make a read-only text box tall enough for its text, so it doesn't scroll. The row count is
    estimated from the text: about `chars` characters fit on a row at the dialog's starting width
    (a little under what does, since lines wrap at spaces and slashes)."""
    rows = sum(max(1, -(-len(line) // chars)) for line in (text or '').split('\n'))
    try:
        box.numRows = max(1, rows)
    except Exception:
        pass


def _build(cmd):
    app = adsk.core.Application.get()
    design = active_design()
    inputs = cmd.commandInputs
    if design is None:
        inputs.addTextBoxCommandInput('err', '', 'Open a workholding design first.', 2, True)
        cmd.isOKButtonVisible = False
        return
    doc = app.activeDocument
    keys = joint_origin_keys(design)
    fm_keys = sorted(k for k in keys if nm.leaf(k).upper().startswith('FM_'))
    guess = nm.suggest_kind(fm_keys)

    lib = open_library()
    existing = lib.item(doc.dataFile.id) if doc.dataFile else None
    if existing:
        guess = existing['kind']

    kind = inputs.addDropDownCommandInput('kind', 'Type', adsk.core.DropDownStyles.TextListDropDownStyle)
    for k, label in KIND_ITEMS:
        kind.listItems.add(label, k == guess)
    inputs.addStringValueInput('name', 'Name', existing['name'] if existing else doc.name)
    iface = inputs.addStringValueInput('iface', 'Jaw type',
                                       existing.get('jaw_interface', '') if existing else '')
    iface.tooltip = 'Must be the same text on the vise and on the jaws that fit it.'
    iface.tooltipDescription = ('Stack only offers jaws whose jaw type matches the vise\'s, e.g. "KSC3 125" '
                                'on both. Case, spaces and dashes are ignored. The Check box below warns '
                                'when nothing in the library matches.')
    grip_dd = inputs.addDropDownCommandInput('grip', 'How it grips', adsk.core.DropDownStyles.TextListDropDownStyle)
    cur_grip = nm.grip_of(existing)['type'] if existing else nm.GRIP_FLAT
    for gk, glabel in nm.GRIP_LABELS.items():
        grip_dd.listItems.add(glabel, gk == cur_grip)
    # Dovetail jaws holding plain flat stock (Orient's "Flat stock on the dovetail edge"): where the
    # stock sits and where the lip actually touches it, measured once on the jaw model.
    eg = nm.grip_of(existing) if existing else {}
    units = design.unitsManager.defaultLengthUnits if design else 'mm'
    fl = inputs.addValueInput('edge_floor', 'Flat stock: pocket floor below jaw top', units,
                              adsk.core.ValueInput.createByReal(eg.get('edge_floor_cm',
                                                                       nm.DOVETAIL_5TH_AXIS['depth_cm'])))
    fl.tooltip = ('How far the step at the bottom of the dovetail pocket is below the jaw\'s top face. '
                  'Flat stock sits on that step. Measure it on the jaw (Inspect > Measure).')
    ins = inputs.addValueInput('edge_inset', 'Flat stock: lip tip back from the corner', units,
                               adsk.core.ValueInput.createByReal(eg.get('edge_inset_cm', 0.0)))
    ins.tooltip = ('How far the lip\'s tip (what actually touches the stock) is back from the sharp '
                   'corner where the jaw top meets the 45° face, measured across the jaw. 0 if the '
                   'corner is sharp; the chamfer size if it is broken.')
    car = inputs.addDropDownCommandInput('carriage', 'Sliding carrier', adsk.core.DropDownStyles.TextListDropDownStyle)
    carriages = {c['name']: c['urn'] for c in lib.of_kind(nm.CARRIAGE)}
    carriage_keys = {c['name']: c.get('joint_origins', []) for c in lib.of_kind(nm.CARRIAGE)}
    cur_car = next((n for n, u in carriages.items() if existing and existing.get('carriage') == u), '(none)')
    for lab in ['(none)'] + sorted(carriages):
        car.listItems.add(lab, lab == cur_car)
    state_carriages = carriages
    inputs.addBoolValueInput('centering', 'Both jaws move (self-centering)', True, '',
                             (existing or {}).get('centering', True))
    rng = inputs.addStringValueInput('ranges', 'Clamping range (mm)',
                                     nm.format_ranges((existing or {}).get('ranges_cm')))
    rng.tooltip = ('Per jaw position, as the vendor lists it, e.g. "A 8.3-78, R 60.3-128" '
                   '(A = jaws forward, R = jaws reversed). With more than one position (e.g. a carrier '
                   'with two jaw positions), add R to a position for its reversed range: '
                   '"A 0-60, AR 50-110, B 40-100, BR 90-150". For dovetail jaws this is the dovetail width.')
    rj = inputs.addDropDownCommandInput('range_jaw', 'Range above is for', adsk.core.DropDownStyles.TextListDropDownStyle)
    rj.tooltip = 'The jaw the clamping range you typed is for, usually the vendor\'s hard jaw.'
    rj.tooltipDescription = ('Other jaws grip closer to or further from their bolts, so on the same vise they '
                             'open to a different range. QuickStack works theirs out from this one. Changing it leaves '
                             'the typed range alone and changes what the other jaws get (listed below).')
    inputs.addTextBoxCommandInput('range_list', 'Each jaw gets (mm)', '', 3, True)
    inputs.addStringValueInput('counts', 'Jaw counts (chuck)',
                               ', '.join(str(c) for c in existing.get('jaw_counts', [])) if existing else '3')
    inputs.addStringValueInput('notes', 'Notes', existing.get('notes', '') if existing else '')
    inputs.addTextBoxCommandInput('found', 'Joint origins', '', 6, True)
    inputs.addTextBoxCommandInput('check', 'Check', '', 4, True)
    _fit_rows(inputs.addTextBoxCommandInput('lib', 'Library', library_path(), 2, True), library_path())

    cmd.setDialogInitialSize(420, 520)
    reach, reach_problem = jaw_reach(design)
    state = {'fm_keys': fm_keys, 'design': design, 'doc': doc, 'carriages': state_carriages, 'lib': lib,
             'carriage_keys': carriage_keys, 'urn': doc.dataFile.id if doc.dataFile else None,
             'reach': reach, 'reach_problem': reach_problem, 'range_jaws': {}, 'range_type': None,
             'existing': existing is not None}

    on_change = _Changed(state)
    cmd.inputChanged.add(on_change)
    on_validate = _Validate(state)
    cmd.validateInputs.add(on_validate)
    on_exec = _Execute(state)
    cmd.execute.add(on_exec)
    _handlers.extend([on_change, on_validate, on_exec])
    _refresh(inputs, state)


def _grip(inputs):
    label = inputs.itemById('grip').selectedItem.name
    if label == nm.GRIP_LABELS[nm.GRIP_DOVETAIL]:
        g = {k: v for k, v in nm.DOVETAIL_5TH_AXIS.items() if k != 'label'}
        g['edge_floor_cm'] = max(0.0, inputs.itemById('edge_floor').value)
        g['edge_inset_cm'] = max(0.0, inputs.itemById('edge_inset').value)
        return g
    return None


def _fill_range_jaws(inputs, state):
    """Range above is for: the jaws of the vise's jaw type, refilled when the type changes."""
    jaw_type = inputs.itemById('iface').value
    if state['range_type'] == jaw_type:
        return
    state['range_type'] = jaw_type
    dd = inputs.itemById('range_jaw')
    jaws = state['lib'].jaws_of_type(jaw_type) if jaw_type.strip() else []
    from .fusion_machines import _named
    state['range_jaws'] = {lab: j['urn'] for lab, j in _named(jaws).items()}
    guess = state['lib'].range_jaw_guess(jaw_type, state['urn']) if jaws else None
    dd.listItems.clear()
    for lab in [NOT_SET] + sorted(state['range_jaws']):
        dd.listItems.add(lab, state['range_jaws'].get(lab) == guess)


def _show_ranges(inputs, state, shown):
    """Each jaw gets: the range of every jaw on this vise, from what is typed and picked now."""
    box, jaw, text = inputs.itemById('range_list'), _range_jaw(inputs, state), ''
    if shown and jaw:
        try:
            ranges = nm.parse_ranges(inputs.itemById('ranges').value)
        except ValueError:                             # Check says what is wrong with it
            ranges = {}
        if ranges:
            text = nm.ranges_by_jaw_text(state['lib'].ranges_by_jaw(ranges, jaw, inputs.itemById('iface').value))
    box.isVisible = bool(text)
    box.text = text
    _fit_rows(box, text)


def _range_jaw(inputs, state):
    item = inputs.itemById('range_jaw').selectedItem
    return state['range_jaws'].get(item.name) if item else None


def _kind(inputs):
    label = inputs.itemById('kind').selectedItem.name
    return next(k for k, lab in KIND_ITEMS if lab == label)


def _rigged_jaws_on(design):
    """Rig's Jaws mount on choice saved on the design, or None (rigged before it existed)."""
    try:
        attr = design.attributes.itemByName('QuickStack', 'jaws_on')
        return attr.value if attr is not None else None
    except Exception:
        return None


def _problems(inputs, state):
    """(errors, warnings) for the current dialog values."""
    kind = _kind(inputs)
    errs = list(nm.validate(kind, state['fm_keys']))
    warns = []
    child = nm.child_only(state['fm_keys'])
    if child and not errs:
        top_errs = nm.validate(kind, [k for k in state['fm_keys'] if ':' not in k])
        note = ('{} {} inside a child component. QuickStack places fixtures by the joint origins at the '
                'top level of the file.'.format(', '.join(child), 'is' if len(child) == 1 else 'are'))
        if top_errs:          # needed for placement, but placement can't see them: fail now, not in Orient
            errs.append(note + ' Run Rig on this file (it adds them at the top level) or move them up.')
        else:
            warns.append(note + ' They will be ignored.')
    doc, design = state['doc'], state['design']
    if doc.dataFile is None:
        errs.insert(0, 'Save this design first (it needs a URN).')
    elif doc.isModified:
        warns.append('Unsaved changes: save first, or jobs will insert the last saved version.')
    table = configuration_table(design)
    if table:
        errs.append('This design has a configuration table: {}. Save it as an ordinary design '
                    '(no configurations) and register that.'.format(table))
    if kind in (nm.VISE, nm.CHUCK, nm.HARD_JAW, nm.SOFT_JAW) and not inputs.itemById('iface').value.strip():
        errs.append('Enter a jaw type, the same text on the vise and the jaws that fit it (e.g. "Makro-Grip 125").')
    if state.get('lib') is not None:
        w = state['lib'].jaw_type_warning(kind, inputs.itemById('iface').value,
                                          doc.dataFile.id if doc.dataFile else None)
        if w:
            warns.append(w)
    if kind == nm.VISE:
        warns.extend(R.carrier_warnings(_rigged_jaws_on(design),
                                      inputs.itemById('carriage').selectedItem.name != '(none)',
                                      inputs.itemById('centering').value))
    if kind == nm.CHUCK:
        try:
            nm.parse_jaw_counts(inputs.itemById('counts').value)
        except ValueError as ex:
            errs.append(str(ex))
    if kind in nm.JAWED:
        try:
            ranges = nm.parse_ranges(inputs.itemById('ranges').value)
            car = inputs.itemById('carriage').selectedItem
            car_keys = state.get('carriage_keys', {}).get(car.name) if kind == nm.VISE and car else None
            positions = nm.vise_positions(state['fm_keys'], car_keys)
            missing = [p for p in ranges if p not in nm.range_keys(positions)]
            if missing:
                errs.append('Clamping range for jaw position {}, but the jaw positions here are {} '
                            '(add R for reversed jaws, e.g. AR). A carrier\'s extra positions count once '
                            'it is picked as the Sliding carrier.'.format(missing[0], ', '.join(positions) or 'none'))
            elif not ranges:
                warns.append('No clamping range: jobs won\'t check that the stock fits this vise.')
            elif state['range_jaws']:
                jaws = state['lib'].jaws_of_type(inputs.itemById('iface').value)
                if _range_jaw(inputs, state) is None:
                    if len(jaws) > 1:
                        warns.append('Pick the jaw the clamping range is for. Without it, every jaw on this vise '
                                     'gets the same range.')
                else:
                    again = [j['name'] for j in jaws if not j.get('reach_cm')]
                    if again and len(jaws) > 1:
                        warns.append('Not measured yet: {}. Open each one and click Register again, so its own '
                                     'clamping range can be worked out.'.format(', '.join(again)))
        except ValueError as ex:
            errs.append(str(ex))
    if kind in nm.JAWS and not state['reach']:
        warns.append(state['reach_problem'] + ' Until then its own clamping range can\'t be worked out.')
    loose = loose_occurrences(design)
    if loose:
        errs.append('Not grounded (would stay behind when the fixture moves): ' + ', '.join(loose))
    return errs, warns


def _refresh(inputs, state):
    kind = _kind(inputs)
    inputs.itemById('iface').isVisible = kind in (nm.VISE, nm.CHUCK, nm.HARD_JAW, nm.SOFT_JAW)
    inputs.itemById('counts').isVisible = kind == nm.CHUCK
    inputs.itemById('grip').isVisible = kind == nm.HARD_JAW
    dove = kind == nm.HARD_JAW and inputs.itemById('grip').selectedItem.name == nm.GRIP_LABELS[nm.GRIP_DOVETAIL]
    inputs.itemById('edge_floor').isVisible = dove
    inputs.itemById('edge_inset').isVisible = dove
    inputs.itemById('ranges').isVisible = kind in nm.JAWED
    inputs.itemById('range_jaw').isVisible = kind in nm.JAWED
    if kind in nm.JAWED:
        _fill_range_jaws(inputs, state)
    _show_ranges(inputs, state, kind in nm.JAWED)
    inputs.itemById('centering').isVisible = kind == nm.VISE
    inputs.itemById('carriage').isVisible = kind == nm.VISE
    found = state['fm_keys']
    text = '\n'.join(found) if found else 'No FM_ joint origins found.'
    inputs.itemById('found').text = text
    _fit_rows(inputs.itemById('found'), text)
    errs, warns = _problems(inputs, state)
    lines = ['✖ ' + e for e in errs] + ['⚠ ' + w for w in warns]
    if not errs:
        lines.insert(0, '✔ Ready to {}.'.format('update' if state['existing'] else 'register'))
    inputs.itemById('check').text = '\n'.join(lines)
    _fit_rows(inputs.itemById('check'), '\n'.join(lines))


class _Changed(adsk.core.InputChangedEventHandler):
    def __init__(self, state):
        super().__init__()
        self.state = state

    def notify(self, args):
        try:
            _refresh(args.inputs, self.state)
        except Exception:
            pass


class _Validate(adsk.core.ValidateInputsEventHandler):
    def __init__(self, state):
        super().__init__()
        self.state = state

    def notify(self, args):
        try:
            args.areInputsValid = not _problems(args.inputs, self.state)[0]
        except Exception:
            args.areInputsValid = False


class _Execute(adsk.core.CommandEventHandler):
    def __init__(self, state):
        super().__init__()
        self.state = state

    def notify(self, args):
        ui = adsk.core.Application.get().userInterface
        try:
            inputs = args.command.commandInputs
            kind = _kind(inputs)
            lib = open_library()
            counts = nm.parse_jaw_counts(inputs.itemById('counts').value) if kind == nm.CHUCK else None
            entry = lib.register(
                urn=self.state['doc'].dataFile.id,
                name=inputs.itemById('name').value,
                kind=kind,
                joint_origins=self.state['fm_keys'],
                jaw_interface=inputs.itemById('iface').value,
                jaw_counts=counts,
                notes=inputs.itemById('notes').value,
                grip=_grip(inputs) if kind == nm.HARD_JAW else None,
                ranges_cm=nm.parse_ranges(inputs.itemById('ranges').value) if kind in nm.JAWED else None,
                centering=inputs.itemById('centering').value,
                range_jaw=_range_jaw(inputs, self.state) if kind in nm.JAWED else None,
                reach=self.state['reach'] if kind in nm.JAWS else None,
                carriage=self.state['carriages'].get(inputs.itemById('carriage').selectedItem.name)
                if kind == nm.VISE else None)
            lib.save()
            broken = lib.broken_stacks()
            msg = '{} "{}" as {}.\n\nLibrary: {}'.format(
                'Updated' if self.state['existing'] else 'Registered', entry['name'],
                nm.KIND_LABELS[kind].lower(), lib.path)
            if broken:
                msg += '\n\nStacks that no longer check out:\n' + '\n'.join(
                    '{}: {}'.format(k, '; '.join(v)) for k, v in broken.items())
            ui.messageBox(msg, 'QuickStack')
        except LibraryError as ex:
            ui.messageBox(str(ex), 'QuickStack: not registered')
        except Exception:
            ui.messageBox(traceback.format_exc(), 'QuickStack')


# ------------------------------------------------------------------ start / stop

def start(panel, resources):
    ui = adsk.core.Application.get().userInterface
    from .fusion_ui import clear_command
    clear_command(ui, CMD_ID)
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def is None:
        cmd_def = ui.commandDefinitions.addButtonDefinition(
            CMD_ID, 'Register Workholding',
            'Add the active plate, vise, chuck, jaw or fixture design to the QuickStack library.',
            os.path.join(resources, 'register'))
    on_created = _Created()
    cmd_def.commandCreated.add(on_created)
    _handlers.append(on_created)
    ctrl = panel.controls.itemById(CMD_ID) or panel.controls.addCommand(cmd_def)
    ctrl.isPromoted = True


def stop(panel):
    ui = adsk.core.Application.get().userInterface
    if panel:
        ctrl = panel.controls.itemById(CMD_ID)
        if ctrl:
            ctrl.deleteMe()
    cmd_def = ui.commandDefinitions.itemById(CMD_ID)
    if cmd_def:
        cmd_def.deleteMe()
    _handlers.clear()
