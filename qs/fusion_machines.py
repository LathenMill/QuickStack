"""Machine and Stack commands: set up machines and save named workholding stacks per machine."""

import math
import os
import traceback

import adsk.core
import adsk.fusion

from . import names as nm
from . import defaults as qd
from .library import (Library, LibraryError, OP1_WCS, WCS_CHOICES, WCS_LABELS, WORK_OFFSETS, OP1_OFFSET,
                      SOFTJAW_ZEROS, SOFTJAW_ZERO_OP2, SOFTJAW_ZERO_OP1, PLATE_WCS_CHOICES,
                      machine_op1_offset, machine_softjaw_zero, offset_label)
from .orient import StockRule
from .fusion_register import library_path, load_config, open_library

MACHINE_CMD = 'QuickStack_Machine'
STACK_CMD = 'QuickStack_Stack'
NEW = '(new)'

def _named(entries):
    """{label: entry} with a unique label per entry: two fixtures with the same name show as
    "Name" and "Name (2)" instead of one hiding the other."""
    out, seen = {}, {}
    for e in sorted(entries, key=lambda x: (x['name'].lower(), x.get('urn', ''))):
        n = seen.get(e['name'], 0) + 1
        seen[e['name']] = n
        out[e['name'] if n == 1 else '{} ({})'.format(e['name'], n)] = e
    return out


def _label(table, entry):
    """The label `entry` has in a _named() table."""
    if entry is None:
        return None
    return next((lab for lab, e in table.items() if e.get('urn') == entry.get('urn')), entry['name'])

KEEP_MACHINE = 'Keep the current one (not on this computer)'
NONE = '(none)'
_handlers = []


# ------------------------------------------------------------------ helpers

def _ui():
    return adsk.core.Application.get().userInterface


def _length_units():
    from .fusion_register import active_design
    design = active_design()
    try:
        return design.unitsManager.defaultLengthUnits
    except Exception:
        return 'mm'


def _fill(dd, labels, selected=None):
    """Replace a dropdown's items; keep `selected` if present, else the first."""
    dd.listItems.clear()
    if not labels:
        return
    pick = selected if selected in labels else labels[0]
    for lab in labels:
        dd.listItems.add(lab, lab == pick)


def _label_above(children, input_id, text):
    """A full-width label line above an input. Fusion gives the label column a fixed share of the
    dialog's width, so long labels get cut off beside the field; a label of its own never is."""
    t = children.addTextBoxCommandInput('lbl_' + input_id, '', text, 1, True)
    t.isFullWidth = True
    return t


def _wide(inp):
    """Make an input fill the dialog's width (its name is not shown; see _label_above)."""
    inp.isFullWidth = True
    return inp


def _sel(inputs, input_id):
    item = inputs.itemById(input_id).selectedItem
    return item.name if item else None


def _length(inputs, input_id, cm):
    inputs.itemById(input_id).value = cm


def _cmd_def(cmd_id, name, tip, resources, folder):
    ui = _ui()
    from .fusion_ui import clear_command
    clear_command(ui, cmd_id)
    cd = ui.commandDefinitions.itemById(cmd_id)
    if cd is None:
        cd = ui.commandDefinitions.addButtonDefinition(
            cmd_id, name, tip, os.path.join(resources, folder))
    return cd


class _Handler(object):
    """Wires one command's events to a controller object with build/changed/validate/execute."""

    def __init__(self, controller_cls):
        self.controller_cls = controller_cls

    def created(self):
        outer = self

        class Created(adsk.core.CommandCreatedEventHandler):
            def notify(self, args):
                try:
                    ctl = outer.controller_cls(args.command)
                    ctl.build()

                    class Changed(adsk.core.InputChangedEventHandler):
                        def notify(self, a):
                            try:
                                ctl.changed(a.input)
                            except Exception:
                                _ui().messageBox(traceback.format_exc())

                    class Validate(adsk.core.ValidateInputsEventHandler):
                        def notify(self, a):
                            try:
                                a.areInputsValid = ctl.valid()
                            except Exception:
                                a.areInputsValid = False

                    class Execute(adsk.core.CommandEventHandler):
                        def notify(self, a):
                            try:
                                ctl.execute()
                            except LibraryError as ex:
                                _ui().messageBox(str(ex), 'QuickStack: not saved')
                            except Exception:
                                _ui().messageBox(traceback.format_exc(), 'QuickStack')

                    class Destroy(adsk.core.CommandEventHandler):
                        def notify(self, a):
                            # Show in 3D / Check fit open a new design, which only works once the
                            # dialog has closed (as in Library).
                            show = getattr(ctl, 'pending_show', None)
                            if show:
                                from . import fusion_preview
                                fusion_preview.queue(*show)

                    hs = [Changed(), Validate(), Execute(), Destroy()]
                    args.command.inputChanged.add(hs[0])
                    args.command.validateInputs.add(hs[1])
                    args.command.execute.add(hs[2])
                    args.command.destroy.add(hs[3])
                    _handlers.extend(hs)
                except Exception:
                    _ui().messageBox(traceback.format_exc(), 'QuickStack')

        h = Created()
        _handlers.append(h)
        return h


# ------------------------------------------------------------------ Machine command

class MachineController(object):
    def __init__(self, cmd):
        self.cmd = cmd
        self.inputs = cmd.commandInputs
        self.lib = open_library()
        self.units = _length_units()
        self.plates = self.lib.of_kind(*nm.MACHINE_PLATES)     # zero-point and adapter plates
        self.by_label = {}

    def build(self):
        i = self.inputs
        machines = self.lib.machine_list()
        self.by_label = {m['name']: m for m in machines}
        _label_above(i, 'machine', 'Machine')
        dd = _wide(i.addDropDownCommandInput('machine', '', adsk.core.DropDownStyles.TextListDropDownStyle))
        _fill(dd, [m['name'] for m in machines] + [NEW])
        _label_above(i, 'name', 'Name')
        _wide(i.addStringValueInput('name', '', ''))
        grp = i.addGroupCommandInput('plates', 'Plates on this machine')
        for n, p in enumerate(self.plates):
            grp.children.addBoolValueInput('plate_{}'.format(n), p['name'], True, '', False)
        if not self.plates:
            grp.children.addTextBoxCommandInput('noplates', '', 'No plates registered.', 1, True)
        st = i.addGroupCommandInput('stock', 'Stock sizing for new jobs')
        c = st.children
        for key, label in (('xy', 'Per side X/Y'), ('top', 'Top (OP 1 facing)'),
                           ('bottom', 'Bottom (under part)'), ('round', 'Round stock up to'),
                           ('clamp', 'Jaws grip (for jaws not measured)')):
            _label_above(c, key, label)
            _wide(c.addValueInput(key, '', self.units, adsk.core.ValueInput.createByReal(0.0)))
        c.itemById('clamp').tooltip = (
            'How much of the bottom of the stock flat jaws hold. Build Job warns when there is less than '
            'this under the part, because the tool could then hit the jaws.\n'
            'Used only for jaws that weren\'t measured when they were registered; measured jaws use their '
            'own. It doesn\'t change the stock size. 0 = no warning for those jaws.')
        _label_above(i, 'fusion_machine', 'Fusion machine')
        fm = _wide(i.addDropDownCommandInput('fusion_machine', '', adsk.core.DropDownStyles.TextListDropDownStyle))
        fm.tooltip = 'The machine from your Fusion machine library. Assigned to Prep, OP 1 and OP 2.'
        try:
            from . import fusion_machinelib
            self.fusion_machines = fusion_machinelib.list_machines()
        except Exception:
            self.fusion_machines = []
        for key, label, tip, more in (
                ('op1', 'OP 1 WCS default', 'Where new OP 1 setups on this machine put X0 Y0 Z0.\n',
                 'Stock Top Center / Stock Bottom Center: the center of the top or bottom of the stock.\n'),
                ('op2', 'OP 2 WCS default', 'Where OP 2 and later start in Build Job when their stack is on this '
                                            'machine. You can change it there for one job.\n', '')):
            _label_above(i, 'wcs_' + key, label)
            dd = _wide(i.addDropDownCommandInput('wcs_' + key, '', adsk.core.DropDownStyles.TextListDropDownStyle))
            dd.tooltip = tip + ('Table Top Center: where the stack\'s bottom plate sits on the machine (its FM_PlateMount).\n'
                                'Zero Point Top Center: the top center of the zero-point plate (its FM_WCS).\n'
                                'Model Top Center: the model box point, center of the part\'s side that faces '
                                'the spindle.\n'
                                'Model Bottom Center: the center of the part\'s side that sits down.\n' + more +
                                'Setups that already exist are not changed.')
        _label_above(i, 'op1_offset', 'OP 1 offset (work offset new jobs start with)')
        dd = _wide(i.addDropDownCommandInput('op1_offset', '', adsk.core.DropDownStyles.TextListDropDownStyle))
        _fill(dd, [lab for _, lab in WORK_OFFSETS])
        dd.tooltip = ('The work offset OP 1 starts with in a new job on this machine. You can change it for one '
                      'job in Build Job. OP 2 and later start on the next ones up.')
        _label_above(i, 'softjaw_zero', 'Soft jaw cutting WCS (OP2 Softjaws setup)')
        dd = _wide(i.addDropDownCommandInput('softjaw_zero', '', adsk.core.DropDownStyles.TextListDropDownStyle))
        _fill(dd, [lab for _, lab in SOFTJAW_ZEROS])
        dd.tooltip = ('Where the setup that cuts the soft jaws puts X0 Y0 Z0.\n'
                      'Same zero and offset as OP 2: you set it once for both. When OP 2\'s zero is on the part, '
                      'the jaws use their own top center.\n'
                      'Same zero and offset as OP 1: for a zero that stays on the plate. Needs OP 1 WCS set to '
                      'Zero Point Top Center or Table Top Center, else OP 2\'s is used.')
        _label_above(i, 'notes', 'Notes')
        _wide(i.addStringValueInput('notes', '', ''))
        _label_above(i, 'delete', 'Delete this machine')
        i.addBoolValueInput('delete', '', True, '', False)
        self.cmd.setDialogInitialSize(400, 740)
        self._load()

    def _current(self):
        return self.by_label.get(_sel(self.inputs, 'machine'))

    def _load(self):
        i, m = self.inputs, self._current()
        i.itemById('name').value = m['name'] if m else ''
        on = set(m.get('plates', [])) if m else set()
        for n, p in enumerate(self.plates):
            i.itemById('plate_{}'.format(n)).value = p['urn'] in on
        rule = StockRule.from_dict(m.get('stock') if m else
                                  {'xy_cm': 0.127, 'top_cm': 0.0508, 'bottom_cm': 0.635, 'round_cm': 0.3175})
        for key, val in (('xy', rule.xy), ('top', rule.top), ('bottom', rule.bottom), ('round', rule.round_to),
                         ('clamp', rule.clamp)):
            _length(i, key, val)
        labels = [NONE] + [lab for lab, url in self.fusion_machines]
        cur = next((lab for lab, url in self.fusion_machines if m and url == m.get('fusion_machine')), NONE)
        # A Fusion machine this computer doesn't have (another PC's library) is kept, not cleared.
        self._kept_machine = None
        if m and m.get('fusion_machine') and cur == NONE:
            self._kept_machine = m['fusion_machine']
            labels.insert(1, KEEP_MACHINE)
            cur = KEEP_MACHINE
        _fill(i.itemById('fusion_machine'), labels, cur)
        cfg = load_config()
        for key, now, choices in (('op1', qd.op1_wcs(m, cfg), OP1_WCS), ('op2', qd.later_wcs(m, cfg), WCS_CHOICES)):
            _fill(i.itemById('wcs_' + key), [WCS_LABELS[k] for k in choices], WCS_LABELS[now])
        _fill(i.itemById('op1_offset'), [lab for _, lab in WORK_OFFSETS], offset_label(machine_op1_offset(m)))
        _fill(i.itemById('softjaw_zero'), [lab for _, lab in SOFTJAW_ZEROS],
              dict(SOFTJAW_ZEROS)[machine_softjaw_zero(m)])
        i.itemById('notes').value = m.get('notes', '') if m else ''
        i.itemById('delete').value = False
        i.itemById('delete').isVisible = m is not None
        i.itemById('lbl_delete').isVisible = m is not None

    def _fusion_machine_url(self):
        lab = _sel(self.inputs, 'fusion_machine')
        if lab == KEEP_MACHINE:
            return getattr(self, '_kept_machine', None) or ''
        return next((url for l, url in self.fusion_machines if l == lab), '')

    def changed(self, inp):
        if inp.id == 'machine':
            self._load()

    def valid(self):
        return bool(self.inputs.itemById('name').value.strip())

    def execute(self):
        i, m = self.inputs, self._current()
        if m and i.itemById('delete').value:
            self.lib.remove_machine(m['id'])
            self.lib.save()
            _ui().messageBox('Deleted machine "{}".'.format(m['name']), 'QuickStack')
            return
        plates = [p['urn'] for n, p in enumerate(self.plates) if i.itemById('plate_{}'.format(n)).value]
        rule = StockRule(i.itemById('xy').value, i.itemById('top').value,
                         i.itemById('bottom').value, i.itemById('round').value, i.itemById('clamp').value)
        by_label = {lab: k for k, lab in WCS_LABELS.items()}
        wcs = {k: by_label.get(_sel(i, 'wcs_' + k)) for k in ('op1', 'op2')}
        wcs['op1_offset'] = next((n for n, lab in WORK_OFFSETS if lab == _sel(i, 'op1_offset')), OP1_OFFSET)
        wcs['softjaw'] = next((k for k, lab in SOFTJAW_ZEROS if lab == _sel(i, 'softjaw_zero')), SOFTJAW_ZERO_OP2)
        saved = self.lib.save_machine(i.itemById('name').value, plates, rule,
                                      self._fusion_machine_url(), i.itemById('notes').value,
                                      machine_id=m['id'] if m else None,
                                      wcs=wcs)
        self.lib.save()
        note = ''
        zero = qd.op1_wcs(saved, load_config())
        if wcs['softjaw'] == SOFTJAW_ZERO_OP1 and zero not in PLATE_WCS_CHOICES:
            note = ('\n\n⚠ Soft jaw cutting can only use OP 1\'s zero when it\'s on the table or zero point. OP 1 WCS '
                    'is {}, so OP 2\'s zero and offset will be used, or the top center of the jaws when OP 2\'s zero is '
                    'on the part.'.format(WCS_LABELS[zero]))
        _ui().messageBox('Saved machine "{}" with {} plate(s).{}'.format(saved['name'], len(plates), note),
                         'QuickStack')


# ------------------------------------------------------------------ Stack command

ROT_LABELS = ['0°', '90°', '180°', '270°']
_show_after_save = [False]      # the Show in 3D checkbox remembers its last setting this session
_fit_after_save = [False]       # and so does Check fit


class StackController(object):
    def __init__(self, cmd):
        self.cmd = cmd
        self.inputs = cmd.commandInputs
        self.lib = open_library()
        self.units = _length_units()
        self.machines = {m['name']: m for m in self.lib.machine_list()}
        self.stacks = {}
        self.plates = {}
        self.adapters = {}
        self.positions = {}
        self.holders = {}
        self.jaws = {}
        self.pending_show = None    # (stack id, jaw opening cm) to show once the dialog closes

    # --- build

    def build(self):
        i = self.inputs
        dd = adsk.core.DropDownStyles.TextListDropDownStyle
        if not self.machines:
            i.addTextBoxCommandInput('err', '', 'Set up a machine first (Machine button).', 2, True)
            self.cmd.isOKButtonVisible = False
            return
        _fill(i.addDropDownCommandInput('machine', 'Machine', dd), sorted(self.machines))
        i.addDropDownCommandInput('stack', 'Stack', dd)
        i.addStringValueInput('name', 'Stack name', '')

        g = i.addGroupCommandInput('g_adapter', 'Adapter plate').children
        g.addDropDownCommandInput('adapter', 'Adapter plate', dd)
        g.addDropDownCommandInput('apos', 'Mounting spot', dd)
        _fill(g.addDropDownCommandInput('arot', 'Rotation on adapter', dd), ROT_LABELS)

        g = i.addGroupCommandInput('g_plate', 'Zero-point plate').children
        g.addDropDownCommandInput('plate', 'Plate', dd)
        g.addDropDownCommandInput('position', 'Position', dd)
        _fill(g.addDropDownCommandInput('rotation', 'Rotation on plate', dd), ROT_LABELS)
        g.addDropDownCommandInput('riser', 'Riser', dd)
        g.addDropDownCommandInput('riser_pos', 'Vise on riser receiver', dd)
        _fill(g.addDropDownCommandInput('riser_rot', 'Vise rotation on riser', dd), ROT_LABELS)
        g.addBoolValueInput('dual', 'Second vise on this plate', True, '', False)
        g.addDropDownCommandInput('position2', 'Second vise position', dd)
        _fill(g.addDropDownCommandInput('rotation2', 'Second vise rotation', dd), ROT_LABELS)

        g = i.addGroupCommandInput('g_hold', 'Vise / fixture and jaws').children
        g.addDropDownCommandInput('holder', 'Vise / chuck / fixture', dd)
        g.addDropDownCommandInput('jaws', 'Jaws', dd)
        g.addDropDownCommandInput('jawpos', 'Jaw position', dd)
        g.addDropDownCommandInput('seat', 'Stock sits on', dd)
        g.addBoolValueInput('reversed', 'Reversed jaws', True, '', False)
        g.addDropDownCommandInput('count', 'Number of jaws', dd)

        g = i.addGroupCommandInput('g_off', 'Adjustment').children
        g.isExpanded = False
        for key in ('ox', 'oy', 'oz'):
            g.addValueInput(key, key[1].upper() + ' offset', self.units, adsk.core.ValueInput.createByReal(0))
        g.addValueInput('orot', 'Rotation', 'deg', adsk.core.ValueInput.createByReal(0))

        i.addStringValueInput('notes', 'Notes', '')
        i.addBoolValueInput('delete', 'Delete this stack', True, '', False)
        show = i.addBoolValueInput('show3d', 'Show in 3D after saving', True, '', _show_after_save[0])
        show.tooltip = ('OK saves the stack, then opens it in a new design to check it. A stack with no picture '
                        'gets one there (Build Job shows it under the stack list).')
        show.tooltipDescription = ('After OK saves the stack, open it in a new design (like Library > Show '
                                   'in 3D) with the jaws at the middle of the clamping range, to check it '
                                   'goes together the way you want. If not, open Stack again and change it.')
        fit = i.addBoolValueInput('checkfit', 'Check fit after saving', True, '', _fit_after_save[0])
        fit.tooltip = 'Check fit after saving'
        fit.tooltipDescription = ('After OK saves the stack, build it in a new design at the smallest and '
                                  'largest jaw opening of its clamping range and look for parts that '
                                  'overlap: a jaw sitting into its carrier, jaws or carriers running into '
                                  'each other, a vise not sitting on its plate. Overlaps are listed and '
                                  'shown in red (a problem) or yellow (usually a bolt or screw modelled in '
                                  'its hole, which is normal). Takes a few seconds.')
        i.addTextBoxCommandInput('check', 'Check', '', 4, True)
        self.cmd.setDialogInitialSize(420, 660)
        self._machine_changed()
        self._check()

    # --- cascading refresh

    def _machine(self):
        return self.machines.get(_sel(self.inputs, 'machine'))

    def _machine_changed(self):
        m = self._machine()
        self.stacks = {s['name']: s for s in self.lib.stacks_for(m['id'])}
        _fill(self.inputs.itemById('stack'), sorted(self.stacks) + [NEW])
        # The machine's own plates; a machine that lists none offers every registered one.
        listed = [self.lib.item(u) for u in m.get('plates', []) if self.lib.item(u)]
        self.plates = _named([e for e in listed if e['kind'] == nm.PLATE] if listed
                             else self.lib.of_kind(nm.PLATE))
        self.adapters = _named([e for e in listed if e['kind'] == nm.ADAPTER] if listed
                               else self.lib.of_kind(nm.ADAPTER))
        self.holders = _named(self.lib.of_kind(*nm.MOUNTABLE))
        _fill(self.inputs.itemById('holder'), sorted(self.holders))
        self._stack_changed()

    def _stack_changed(self):
        i, s = self.inputs, self.stacks.get(_sel(self.inputs, 'stack'))
        i.itemById('delete').value = False
        i.itemById('delete').isVisible = s is not None
        i.itemById('name').value = s['name'] if s else ''
        i.itemById('notes').value = s.get('notes', '') if s else ''
        adapter = (s or {}).get('adapter') or {}
        ae = self.lib.item(adapter.get('urn')) if adapter else None
        _fill(i.itemById('adapter'), [NONE] + sorted(self.adapters), _label(self.adapters, ae) if ae else
              (sorted(self.adapters)[0] if self.adapters and not s else NONE))
        i.itemById('arot').listItems.item(nm.ROTATIONS.index(adapter.get('rotation', 0))).isSelected = True
        self._adapter_changed(adapter)
        plate = (s or {}).get('plate') or {}
        pe = self.lib.item(plate.get('urn')) if plate else None
        _fill(i.itemById('plate'), [NONE] + sorted(self.plates), _label(self.plates, pe) if pe else
              (sorted(self.plates)[0] if self.plates and not s else NONE))
        if s:
            h = self.lib.item(s['fixture'])
            _fill(i.itemById('holder'), sorted(self.holders), _label(self.holders, h) if h else None)
            i.itemById('rotation').listItems.item(
                nm.ROTATIONS.index(plate.get('rotation', 0)) if plate else 0).isSelected = True
        # A new stack starts with zero offsets, not the last one viewed (the group is collapsed,
        # so leftover offsets were easy to miss).
        off = (s or {}).get('offsets', {})
        i.itemById('ox').value = off.get('x_cm', 0.0)
        i.itemById('oy').value = off.get('y_cm', 0.0)
        i.itemById('oz').value = off.get('z_cm', 0.0)
        i.itemById('orot').value = math.radians(off.get('rot_deg', 0.0))
        self._holder_changed(s)
        self._plate_changed(plate)
        self._riser_changed((s or {}).get('riser'))
        p2 = (s or {}).get('plate2')
        i.itemById('dual').value = bool(p2)
        if p2:
            i.itemById('rotation2').listItems.item(nm.ROTATIONS.index(p2.get('rotation', 0))).isSelected = True
        self._dual_changed(p2)

    def _holder_changed(self, s=None):
        i = self.inputs
        h = self.holders.get(_sel(i, 'holder'))
        jawed = h is not None and h['kind'] in nm.JAWED
        jaws = (s or {}).get('jaws') or {}
        for key in ('jaws', 'jawpos', 'seat', 'reversed', 'count'):
            i.itemById(key).isVisible = jawed
        if jawed:
            self.jaws = _named(self.lib.jaws_for(h['urn']))
            je = self.lib.item(jaws.get('urn')) if jaws else None
            _fill(i.itemById('jaws'), sorted(self.jaws) or [NONE], _label(self.jaws, je) if je else None)
            # Position R is the A seats with the jaws turned around: the same as A + Reversed jaws
            # (Rig and RigFixture always put R seats on the A seats), so it isn't offered twice. A
            # stack saved with R shows as A with Reversed jaws ticked; the library still accepts R.
            positions = [p for p in self.lib.jaw_positions(h) if p != 'R'] or self.lib.jaw_positions(h)
            cur = jaws.get('position')
            if cur == 'R' and 'R' not in positions:
                cur = 'A' if 'A' in positions else positions[0]
            _fill(i.itemById('jawpos'), positions, cur)
            i.itemById('count').isVisible = h['kind'] == nm.CHUCK
            counts = h.get('jaw_counts') or [2]
            _fill(i.itemById('count'), [str(c) for c in counts], str(nm.start_jaw_count(counts, jaws.get('count'))))
        self._jaws_changed(jaws)
        self._plate_changed()

    def _jaws_changed(self, jaws=None):
        i = self.inputs
        h = self.holders.get(_sel(i, 'holder'))
        je = self.jaws.get(_sel(i, 'jaws')) if h and h['kind'] in nm.JAWED else None
        if je is None:
            return
        rev = i.itemById('reversed')
        rev.isVisible = nm.is_reversible(je['joint_origins'])
        rev.value = bool((jaws or {}).get('reversed') or (jaws or {}).get('position') == 'R') and rev.isVisible
        self._fill_seats(h, je, (jaws or {}).get('seat', nm.SEAT_STEP))

    def _fill_seats(self, h, je, cur):
        """Stock sits on. A chuck's jaws can have other steps when they are reversed."""
        turned = h['kind'] == nm.CHUCK and self.inputs.itemById('reversed').value
        seats, labels = list(nm.jaw_seat_options(je['joint_origins'], turned)), nm.seat_labels(h['kind'])
        if h['kind'] == nm.VISE and nm.has(h['joint_origins'], nm.BASE_TOP):
            seats.append(nm.SEAT_BASE_TOP)
        _fill(self.inputs.itemById('seat'), [labels[x] for x in seats], labels.get(cur))

    def _seat(self, h):
        label = _sel(self.inputs, 'seat')
        return next((k for k, v in nm.seat_labels(h['kind']).items() if v == label), nm.SEAT_STEP)

    def _reversed_changed(self):
        h = self.holders.get(_sel(self.inputs, 'holder'))
        je = self.jaws.get(_sel(self.inputs, 'jaws')) if h and h['kind'] == nm.CHUCK else None
        if je is not None:
            self._fill_seats(h, je, self._seat(h))

    def _adapter_changed(self, adapter=None):
        """Mounting spots on the chosen adapter plate (the group is hidden with no adapters)."""
        i = self.inputs
        i.itemById('g_adapter').isVisible = bool(self.adapters)
        ae = self.adapters.get(_sel(i, 'adapter'))
        i.itemById('apos').isVisible = ae is not None
        i.itemById('arot').isVisible = ae is not None
        try:   # relabel when the API allows it; harmless if the name is read-only
            i.itemById('g_plate').name = 'Zero-point plate (on the adapter)' if ae else 'Zero-point plate'
        except Exception:
            pass
        if ae is None:
            return
        spots = nm.adapter_spots(ae['joint_origins'])
        cur = (adapter or {}).get('position')
        if cur not in spots:
            cur = 'Center' if 'Center' in spots else None
        _fill(i.itemById('apos'), spots or [NONE], cur)

    def _plate_changed(self, plate=None):
        """Positions on the chosen plate whose pattern the chosen holder has a stud for."""
        i = self.inputs
        pe = self.plates.get(_sel(i, 'plate'))
        i.itemById('position').isVisible = pe is not None
        i.itemById('rotation').isVisible = pe is not None
        if pe is None:
            return
        h = self.holders.get(_sel(i, 'holder'))
        studs = set(nm.studs(h['joint_origins'])) if h else set()
        self.positions = {}
        for pos, pats in sorted(nm.plate_receivers(pe['joint_origins']).items()):
            for pat in pats:
                if not studs or pat in studs:
                    self.positions['{} · {}'.format(pos, pat)] = (pos, pat)
        cur = None
        if plate:
            cur = '{} · {}'.format(plate.get('position'), plate.get('pattern'))
        else:
            cur = next((k for k in self.positions if k.lower().startswith('center')), None)
        _fill(i.itemById('position'), list(self.positions) or [NONE], cur)

    def _riser_changed(self, riser=None, keep=False):
        """Riser choices (only with a plate) and which riser receiver the vise goes on."""
        i = self.inputs
        pe = self.plates.get(_sel(i, 'plate'))
        self.risers = _named(self.lib.of_kind(nm.RISER))
        dd = i.itemById('riser')
        dd.isVisible = pe is not None and bool(self.risers)
        if not dd.isVisible:
            i.itemById('riser_pos').isVisible = False
            i.itemById('riser_rot').isVisible = False
            return
        if not keep:
            cur = _label(self.risers, self.lib.item(riser['urn'])) if riser and self.lib.item(riser['urn']) else NONE
            _fill(dd, [NONE] + sorted(self.risers), cur)
        re_ = self.risers.get(_sel(i, 'riser'))
        pos = i.itemById('riser_pos')
        pos.isVisible = re_ is not None
        rot = i.itemById('riser_rot')
        rot.isVisible = re_ is not None
        # With a riser, the plate rotation turns the riser; the vise has its own rotation on it.
        try:   # relabel when the API allows it; harmless if the name is read-only
            i.itemById('rotation').name = 'Riser rotation on plate' if re_ is not None else 'Rotation on plate'
        except Exception:
            pass
        if re_ is not None and riser and not keep:
            rot.listItems.item(nm.ROTATIONS.index(riser.get('rotation', 0))).isSelected = True
        if re_ is not None:
            self.riser_positions = {}
            for p, pats in sorted(nm.plate_receivers(re_['joint_origins']).items()):
                for pat in pats:
                    self.riser_positions['{} · {}'.format(p, pat)] = (p, pat)
            want = '{} · {}'.format(riser['position'], riser['pattern']) if riser else None
            if want not in self.riser_positions:
                want = next((k for k in self.riser_positions if k.lower().startswith('center')), None)
            _fill(pos, list(self.riser_positions) or [NONE], want)

    def _dual_changed(self, p2=None):
        """Second-vise inputs: shown for a vise on a plate; positions other than the first."""
        i = self.inputs
        h = self.holders.get(_sel(i, 'holder'))
        pe = self.plates.get(_sel(i, 'plate'))
        allowed = pe is not None and h is not None and h['kind'] == nm.VISE
        i.itemById('dual').isVisible = allowed
        if not allowed:
            i.itemById('dual').value = False
        on = allowed and i.itemById('dual').value
        i.itemById('position2').isVisible = on
        i.itemById('rotation2').isVisible = on
        if on:
            first = _sel(i, 'position')
            labels = [k for k in self.positions if k != first]
            cur = '{} · {}'.format(p2.get('position'), self.positions.get(first, (None, ''))[1]) if p2 else None
            if cur not in labels:
                cur = next((k for k in labels if k.lower().startswith(('right', 'left'))), None)
            _fill(i.itemById('position2'), labels or [NONE], cur)
            if not p2:   # default the second vise to the first vise's rotation
                r = _sel(i, 'rotation')
                if r in ROT_LABELS:
                    i.itemById('rotation2').listItems.item(ROT_LABELS.index(r)).isSelected = True

    def changed(self, inp):
        if inp.id == 'machine':
            self._machine_changed()
        elif inp.id == 'stack':
            self._stack_changed()
        elif inp.id == 'holder':
            self._holder_changed()
        elif inp.id == 'jaws':
            self._jaws_changed()
        elif inp.id == 'reversed':
            self._reversed_changed()
        elif inp.id == 'plate':
            self._plate_changed()
        elif inp.id == 'adapter':
            self._adapter_changed()
        if inp.id == 'riser':
            self._riser_changed(keep=True)
        elif inp.id == 'plate':
            self._riser_changed()
        if inp.id in ('machine', 'stack', 'holder', 'plate', 'position', 'dual'):
            if inp.id != 'stack':
                self._dual_changed()
        self._check()

    # --- result

    def _stack_dict(self):
        i = self.inputs
        h = self.holders.get(_sel(i, 'holder'))
        s = {'name': i.itemById('name').value.strip(), 'machine': self._machine()['id'],
             'fixture': h['urn'] if h else None, 'notes': i.itemById('notes').value,
             'offsets': {'x_cm': i.itemById('ox').value, 'y_cm': i.itemById('oy').value,
                         'z_cm': i.itemById('oz').value,
                         'rot_deg': round(math.degrees(i.itemById('orot').value), 6)}}
        cur = self.stacks.get(_sel(i, 'stack'))
        if cur:
            s['id'] = cur['id']
        ae = self.adapters.get(_sel(i, 'adapter'))
        s['adapter'] = {'urn': ae['urn'], 'position': _sel(i, 'apos'),
                        'rotation': nm.ROTATIONS[ROT_LABELS.index(_sel(i, 'arot'))]} if ae else None
        pe = self.plates.get(_sel(i, 'plate'))
        pos = self.positions.get(_sel(i, 'position')) if pe else None
        s['plate'] = {'urn': pe['urn'], 'position': pos[0] if pos else None,
                      'pattern': pos[1] if pos else None,
                      'rotation': nm.ROTATIONS[ROT_LABELS.index(_sel(i, 'rotation'))]} if pe else None
        re_ = getattr(self, 'risers', {}).get(_sel(i, 'riser')) if pe and i.itemById('riser').isVisible else None
        if re_ is not None:
            rp = getattr(self, 'riser_positions', {}).get(_sel(i, 'riser_pos'))
            s['riser'] = {'urn': re_['urn'], 'position': rp[0] if rp else None,
                          'pattern': rp[1] if rp else None,
                          'rotation': nm.ROTATIONS[ROT_LABELS.index(_sel(i, 'riser_rot'))]}
        if pe and i.itemById('dual').value and i.itemById('dual').isVisible:
            pos2 = self.positions.get(_sel(i, 'position2'))
            s['plate2'] = {'position': pos2[0] if pos2 else None,
                           'rotation': nm.ROTATIONS[ROT_LABELS.index(_sel(i, 'rotation2'))]}
        if h and h['kind'] in nm.JAWED:
            je = self.jaws.get(_sel(i, 'jaws'))
            s['jaws'] = {'urn': je['urn'] if je else None, 'position': _sel(i, 'jawpos'),
                         'reversed': bool(i.itemById('reversed').value and i.itemById('reversed').isVisible),
                         'seat': self._seat(h)}
            if h['kind'] == nm.CHUCK:
                s['jaws']['count'] = int(_sel(i, 'count'))
        else:
            s['jaws'] = None
            s['mount'] = nm.MOUNT
        return s

    def _check(self):
        box = self.inputs.itemById('check')
        if box is None:
            return []
        errs = self.lib.check_stack(self._stack_dict())
        h = self.holders.get(_sel(self.inputs, 'holder'))
        if h is not None and h['kind'] in nm.JAWED and not self.lib.jaws_for(h['urn']):
            others = ['{} ("{}")'.format(j['name'], j.get('jaw_interface') or 'blank')
                      for j in self.lib.of_kind(*nm.JAWS)]
            errs.insert(0, 'No jaws fit {}: its jaw type is "{}". Jaws in the library: {}. Make the '
                           'text match in Register (on the vise or the jaws), then reopen Stack.'.format(
                               h['name'], h.get('jaw_interface') or 'blank', ', '.join(others) or 'none'))
        lines = ['✖ ' + e for e in errs]
        if not errs:
            st = self._stack_dict()
            r, note = self.lib.clamp_range(st), self.lib.range_note(st)
            lines = ['✔ Ready to save.'] + (['These jaws clamp {}.'.format(nm.range_text(r))] if r else []) \
                + (['⚠ ' + note] if note else [])
        box.text = '\n'.join(lines)
        return errs

    def valid(self):
        # No writes here: changing inputs during validation can re-trigger it.
        if self.inputs.itemById('delete') and self.inputs.itemById('delete').value:
            return True
        return not self.lib.check_stack(self._stack_dict())

    def execute(self):
        i = self.inputs
        cur = self.stacks.get(_sel(i, 'stack'))
        if cur and i.itemById('delete').value:
            self.lib.remove_stack(cur['id'])
            self.lib.save()
            from . import fusion_pictures
            fusion_pictures.tidy(self.lib)
            _ui().messageBox('Deleted stack "{}".'.format(cur['name']), 'QuickStack')
            return
        saved = self.lib.save_stack(self._stack_dict())
        self.lib.save()
        _show_after_save[0] = bool(i.itemById('show3d').value)
        _fit_after_save[0] = bool(i.itemById('checkfit').value)
        if _fit_after_save[0]:
            # Check fit shows the stack in 3D too, so it takes the place of Show in 3D.
            self.pending_show = (saved['id'], 0.0, 'fit', self.units)
        elif _show_after_save[0]:
            r = self.lib.clamp_range(saved)
            self.pending_show = (saved['id'], (r[0] + r[1]) / 2.0 if r else 2 * 2.54)
        _ui().messageBox('Saved stack "{}" on {}.'.format(saved['name'], self._machine()['name']),
                         'QuickStack')


# ------------------------------------------------------------------ start / stop

_DEFS = [
    (MACHINE_CMD, 'Machine', 'Set up a machine: its zero-point and adapter plates and stock sizing.',
     'machine', MachineController),
    (STACK_CMD, 'Stack', 'Save a named workholding stack (adapter plate, zero-point plate, vise, jaws) for a machine.',
     'stack', StackController),
]


def start(panel, resources):
    for cmd_id, name, tip, folder, ctl in _DEFS:
        cd = _cmd_def(cmd_id, name, tip, resources, folder)
        cd.commandCreated.add(_Handler(ctl).created())
        ctrl = panel.controls.itemById(cmd_id) or panel.controls.addCommand(cd)
        ctrl.isPromoted = True


def stop(panel):
    ui = _ui()
    for cmd_id, *_ in _DEFS:
        if panel:
            c = panel.controls.itemById(cmd_id)
            if c:
                c.deleteMe()
        cd = ui.commandDefinitions.itemById(cmd_id)
        if cd:
            cd.deleteMe()
    _handlers.clear()
