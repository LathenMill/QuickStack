"""Library command: look through stacks, machines and workholding; rename, duplicate, delete."""

import os
import traceback

import adsk.core
import adsk.fusion

from . import names as nm
from . import reach as RE
from . import fusion_pictures, pictures
from .library import Library, LibraryError
from .fusion_register import library_path, open_library

CMD_ID = 'QuickStack_Library'
_handlers = []

ST_SHOW = 'Show in 3D (opens a new design)'
ST_PIC = 'Picture from this view'
ST_RENAME, ST_DUP, ST_DEL = 'Rename to the name above', 'Duplicate as the name above', 'Delete this stack'
M_RENAME, M_DEL, M_DEL_ALL = 'Rename to the name above', 'Delete this machine', 'Delete this machine and its stacks'
W_RENAME, W_DEL = 'Rename to the name above', 'Remove from the library (the Fusion file is kept)'
NOTHING = 'Nothing'


def _ui():
    return adsk.core.Application.get().userInterface


def _fill(dd, labels, pick=None):
    dd.listItems.clear()
    for k, lab in enumerate(labels):
        dd.listItems.add(lab, lab == pick if pick in labels else k == 0)


def _sel(inputs, key):
    item = inputs.itemById(key).selectedItem
    return item.name if item else None


def _buttons(t, items):
    """A row of plain buttons (they act as soon as they're clicked)."""
    for bid, label in items:
        t.addBoolValueInput(bid, label, False, '', False)


def _fit_rows(box, lines, width=52):
    """A read-only text box just tall enough for its lines (long ones wrap), so there's no empty
    gap under it."""
    try:
        box.numRows = max(1, sum(1 + len(ln) // width for ln in lines))
    except Exception:
        pass


def _len(cm):
    return '{:.4f} in'.format(cm / 2.54)


class _Controller(object):
    def __init__(self, cmd):
        self.cmd = cmd
        self.inputs = cmd.commandInputs
        self.lib = open_library()
        self.pending_show = None

    # ---------------------------------------------------------- labels

    def _stack_labels(self):
        out = {}
        for st in self.lib.stacks.values():
            m = self.lib.machines.get(st['machine'], {})
            out['{} › {}'.format(m.get('name', '?'), st['name'])] = st['id']
        return dict(sorted(out.items(), key=lambda kv: kv[0].lower()))

    def _machine_labels(self):
        return {m['name']: m['id'] for m in self.lib.machine_list()}

    def _item_labels(self):
        out = {}
        for e in self.lib.workholding.values():
            out['{}  ({})'.format(e['name'], nm.KIND_LABELS.get(e['kind'], e['kind']).split(' (')[0])] = e['urn']
        return dict(sorted(out.items(), key=lambda kv: kv[0].lower()))

    # ---------------------------------------------------------- build

    def build(self):
        i = self.inputs
        dd = adsk.core.DropDownStyles.TextListDropDownStyle
        self.stack_map, self.machine_map, self.item_map = (
            self._stack_labels(), self._machine_labels(), self._item_labels())

        t = i.addTabCommandInput('t_stacks', 'Stacks').children
        _fill(t.addDropDownCommandInput('st_sel', 'Stack', dd), list(self.stack_map) or ['(none)'])
        fusion_pictures.add_input(t, 'st_pic')
        t.addTextBoxCommandInput('st_info', '', '', 9, True)
        t.addStringValueInput('st_name', 'Name', '')
        op = t.addValueInput('st_open', 'Jaw opening (3D view)', self._units(), adsk.core.ValueInput.createByReal(0))
        op.tooltip = 'How far apart the jaws are in the 3D view: the width they would be clamping.'
        _buttons(t, (('b_st_show', 'Show in 3D'), ('b_st_pic', 'Picture from this view'),
                     ('b_st_rename', 'Rename'), ('b_st_dup', 'Duplicate'), ('b_st_del', 'Delete')))
        t.itemById('b_st_show').tooltip = ('Opens the stack in a new design. A stack with no picture yet gets '
                                           'one, seen from the front-right corner.')
        t.itemById('b_st_pic').tooltip = ('Saves what the 3D view shows right now as this stack\'s picture '
                                          '(Orient Part shows it under the stack list).\n'
                                          'Turn and zoom the view first. Handy in a real job, where the '
                                          'workholding has its colours.')

        t = i.addTabCommandInput('t_machines', 'Machines').children
        _fill(t.addDropDownCommandInput('m_sel', 'Machine', dd), list(self.machine_map) or ['(none)'])
        t.addTextBoxCommandInput('m_info', '', '', 7, True)
        t.addStringValueInput('m_name', 'Name', '')
        _buttons(t, (('b_m_rename', 'Rename'), ('b_m_del', 'Delete machine'),
                     ('b_m_del_all', 'Delete machine and its stacks')))

        t = i.addTabCommandInput('t_items', 'Fixtures').children
        _fill(t.addDropDownCommandInput('w_sel', 'Item', dd), list(self.item_map) or ['(none)'])
        t.addTextBoxCommandInput('w_info', '', '', 8, True)
        t.addStringValueInput('w_name', 'Name', '')
        _buttons(t, (('b_w_rename', 'Rename'), ('b_w_del', 'Remove from library')))

        i.addTextBoxCommandInput('lib', '', _where(self.lib), 3, True)
        self.cmd.setDialogInitialSize(460, 560)
        try:
            self.cmd.okButtonText = 'Close'
            self.cmd.isCancelButtonVisible = False
        except Exception:
            pass
        self._show_stack()
        self._show_machine()
        self._show_item()

    def _units(self):
        try:
            d = adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)
            return d.unitsManager.defaultLengthUnits
        except Exception:
            return 'in'

    def _default_opening(self, st):
        """Middle of the stack's clamping range, else 2 in."""
        r = self.lib.clamp_range(st) if st else None
        return (r[0] + r[1]) / 2.0 if r else 2 * 2.54

    # ---------------------------------------------------------- details

    def _show_stack(self):
        i = self.inputs
        sid = self.stack_map.get(_sel(i, 'st_sel'))
        st = self.lib.stacks.get(sid)
        fusion_pictures.show(i.itemById('st_pic'), pictures.find(self.lib.path, st), pictures.BOX_LIBRARY)
        if st is None:
            i.itemById('st_info').text = 'No stacks yet. Make one with the Stack button.'
            i.itemById('st_name').value = ''
            return
        name = lambda urn: (self.lib.item(urn) or {}).get('name', 'missing!')
        lines = ['Machine: ' + self.lib.machines.get(st['machine'], {}).get('name', 'missing!')]
        a = st.get('adapter')
        if a:
            lines.append('Adapter plate: {} · {} · {}°'.format(name(a['urn']), a['position'], a.get('rotation', 0)))
        p = st.get('plate')
        if p:
            lines.append('Plate: {} · {} {} · {}°'.format(name(p['urn']), p['position'], p['pattern'],
                                                           p.get('rotation', 0)))
        if st.get('riser'):
            lines.append('Riser: {} · vise on {} {} · vise rotation {}°'.format(
                name(st['riser']['urn']), st['riser']['position'], st['riser']['pattern'],
                st['riser'].get('rotation', 0)))
        if st.get('plate2'):
            lines.append('Second vise: {} · {}°'.format(st['plate2']['position'], st['plate2'].get('rotation', 0)))
        lines.append('Workholding: ' + name(st['fixture']))
        j = st.get('jaws')
        if j:
            lines.append('Jaws: {} · position {} · {}{}'.format(
                name(j['urn']), j['position'], nm.SEAT_LABELS.get(j.get('seat'), j.get('seat')),
                ' · reversed' if j.get('reversed') else ''))
        off = st.get('offsets') or {}
        if any(abs(off.get(k, 0)) > 1e-9 for k in ('x_cm', 'y_cm', 'z_cm', 'rot_deg')):
            lines.append('Offsets: X {} Y {} Z {} rot {}°'.format(
                _len(off.get('x_cm', 0)), _len(off.get('y_cm', 0)), _len(off.get('z_cm', 0)),
                off.get('rot_deg', 0)))
        errs = self.lib.check_stack(st)
        r, note = self.lib.clamp_range(st), self.lib.range_note(st)
        if r:
            lines.append('Clamps: ' + nm.range_text(r))
        lines.append('✔ Checks out' if not errs else '✖ ' + '\n✖ '.join(errs))
        if note:
            lines.append('⚠ ' + note)
        i.itemById('st_info').text = '\n'.join(lines)
        _fit_rows(i.itemById('st_info'), lines)
        i.itemById('st_name').value = st['name']
        i.itemById('st_open').value = self._default_opening(st)

    def _show_machine(self):
        i = self.inputs
        m = self.lib.machines.get(self.machine_map.get(_sel(i, 'm_sel')))
        if m is None:
            i.itemById('m_info').text = 'No machines yet. Make one with the Machine button.'
            i.itemById('m_name').value = ''
            return
        rule = m.get('stock', {})
        plates = [(self.lib.item(u) or {}).get('name', 'missing!') for u in m.get('plates', [])]
        stacks = [s['name'] for s in self.lib.stacks_for(m['id'])]
        i.itemById('m_info').text = '\n'.join([
            'Plates: ' + (', '.join(plates) or 'none'),
            'Stock: per side {}, top {}, bottom {}, round to {}'.format(
                _len(rule.get('xy_cm', 0)), _len(rule.get('top_cm', 0)), _len(rule.get('bottom_cm', 0)),
                _len(rule.get('round_cm', 0))),
            'Fusion machine: ' + (self._machine_label(m.get('fusion_machine')) or 'not set'),
            'Stacks ({}): {}'.format(len(stacks), ', '.join(stacks) or 'none')])
        _fit_rows(i.itemById('m_info'), i.itemById('m_info').text.split('\n'))
        i.itemById('m_name').value = m['name']

    def _show_item(self):
        i = self.inputs
        e = self.lib.item(self.item_map.get(_sel(i, 'w_sel')))
        if e is None:
            i.itemById('w_info').text = 'Nothing registered yet. Open a design and click Register.'
            i.itemById('w_name').value = ''
            return
        stacks, machines = self.lib.users_of(e['urn'])
        lines = ['Type: ' + nm.KIND_LABELS.get(e['kind'], e['kind'])]
        if e.get('jaw_interface'):
            lines.append('Jaw type: ' + e['jaw_interface'])
        if e['kind'] == nm.HARD_JAW:
            lines.append('Grips: ' + nm.GRIP_LABELS[nm.grip_of(e)['type']])
        if e['kind'] == nm.VISE:
            lines.append('Jaws: ' + ('self-centering' if e.get('centering', True) else 'fixed jaw 1 (Kurt-style)'))
            if e.get('carriage'):
                lines.append('Sliding carrier: ' + (self.lib.item(e['carriage']) or {}).get('name', 'missing!'))
        if e.get('ranges_cm'):
            lines.append('Clamping range (mm): ' + nm.format_ranges(e['ranges_cm']))
            if e.get('range_jaw'):
                lines.append('Range above is for: ' + (self.lib.item(e['range_jaw']) or {}).get('name', 'missing!'))
        if e['kind'] in nm.JAWS:
            g = RE.grip_reach(e.get('reach_cm'), False)
            lines.append('Bolt to gripping face: ' + ('{:.2f} mm'.format(g * 10) if g is not None else
                                                      'not measured (open it and click Register again)'))
        lines.append('Joint origins: ' + ', '.join(e.get('joint_origins', [])))
        lines.append('Used by stacks: ' + (', '.join(stacks) or 'none'))
        if machines:
            lines.append('Plate on machines: ' + ', '.join(machines))
        lines.append('Registered {} · updated {}'.format(e.get('added', '?'), e.get('updated', '?')))
        i.itemById('w_info').text = '\n'.join(lines)
        _fit_rows(i.itemById('w_info'), lines)
        i.itemById('w_name').value = e['name']

    def _machine_label(self, url):
        if not url:
            return None
        try:
            from . import fusion_machinelib
            return fusion_machinelib.label_for(url) or 'set (not found in this library)'
        except Exception:
            return 'set'

    def changed(self, inp):
        if inp.id == 'st_sel':
            self._show_stack()
        elif inp.id in ACTIONS:
            try:
                self._act(inp.id)
            except (LibraryError, RuntimeError) as ex:
                _ui().messageBox(str(ex), 'QuickStack: not changed')
        elif inp.id == 'm_sel':
            self._show_machine()
        elif inp.id == 'w_sel':
            self._show_item()

    # ---------------------------------------------------------- apply

    def _active(self):
        for tab in ('t_stacks', 't_machines', 't_items'):
            if self.inputs.itemById(tab).isActive:
                return tab
        return 't_stacks'

    def execute(self):
        pass                                  # everything happens on the buttons; Close just closes

    def _act(self, bid):
        tab, act = ACTIONS[bid]
        i, lib = self.inputs, self.lib
        ui = _ui()

        def sure(q):
            return ui.messageBox(q, 'QuickStack library', adsk.core.MessageBoxButtonTypes.YesNoButtonType) == \
                adsk.core.DialogResults.DialogYes

        msg = None
        if tab == 't_stacks':
            sid = self.stack_map.get(_sel(i, 'st_sel'))
            name = i.itemById('st_name').value.strip()
            if not sid:
                return
            if act == ST_SHOW:
                opening = i.itemById('st_open').value
                if opening <= 0:
                    ui.messageBox('Enter a jaw opening bigger than 0.', 'QuickStack')
                    return
                self.pending_show = (sid, opening)      # opened once the dialog has closed
                try:
                    self.cmd.doExecute(True)
                except Exception:
                    ui.messageBox('Click Close to open the 3D view.', 'QuickStack')
                return
            if act == ST_PIC:
                fusion_pictures.take(lib, lib.stacks[sid])
                self._show_stack()
                ui.messageBox('Saved the 3D view as the picture of "{}".'.format(lib.stacks[sid]['name']),
                              'QuickStack library')
                return
            if act == ST_RENAME:
                msg = 'Renamed to "{}".'.format(lib.rename_stack(sid, name)['name'])
            elif act == ST_DUP:
                dup = lib.duplicate_stack(sid, name)
                try:
                    pictures.copy_picture(lib.path, lib.stacks[sid], dup)
                except Exception:
                    pass
                msg = 'Duplicated as "{}". Open it in Stack to change the position.'.format(dup['name'])
            elif act == ST_DEL:
                old = lib.stacks[sid]['name']
                if not sure('Delete stack "{}"?'.format(old)):
                    return
                lib.remove_stack(sid)
                msg = 'Deleted stack "{}".'.format(old)
        elif tab == 't_machines':
            mid = self.machine_map.get(_sel(i, 'm_sel'))
            name = i.itemById('m_name').value.strip()
            if not mid:
                return
            if act == M_RENAME:
                msg = 'Renamed to "{}".'.format(lib.rename_machine(mid, name)['name'])
            elif act == M_DEL:
                old = lib.machines[mid]['name']
                if not sure('Delete machine "{}"?'.format(old)):
                    return
                lib.remove_machine(mid)
                msg = 'Deleted machine "{}".'.format(old)
            elif act == M_DEL_ALL:
                old, n = lib.machines[mid]['name'], len(lib.stacks_for(mid))
                if not sure('Delete machine "{}" and its {} stack(s)?'.format(old, n)):
                    return
                lib.remove_machine_and_stacks(mid)
                msg = 'Deleted machine "{}" and its {} stack(s).'.format(old, n)
        else:
            urn = self.item_map.get(_sel(i, 'w_sel'))
            name = i.itemById('w_name').value.strip()
            if not urn:
                return
            if act == W_RENAME:
                msg = 'Renamed to "{}".'.format(lib.rename_item(urn, name)['name'])
            elif act == W_DEL:
                old = lib.item(urn)['name']
                if not sure('Remove "{}" from the library? Its Fusion design is kept.'.format(old)):
                    return
                lib.remove_item(urn)
                msg = 'Removed "{}" from the library. Its Fusion design is untouched.'.format(old)
        if msg:
            lib.save()
            fusion_pictures.tidy(lib)
            self._refresh()
            ui.messageBox(msg, 'QuickStack library')

    def _refresh(self):
        """Lists again after a rename or delete, keeping the current pick where it still exists."""
        i = self.inputs
        keep = {k: _sel(i, k) for k in ('st_sel', 'm_sel', 'w_sel')}
        self.stack_map, self.machine_map, self.item_map = (
            self._stack_labels(), self._machine_labels(), self._item_labels())
        for key, m in (('st_sel', self.stack_map), ('m_sel', self.machine_map), ('w_sel', self.item_map)):
            _fill(i.itemById(key), list(m) or ['(none)'], keep[key])
        self._show_stack()
        self._show_machine()
        self._show_item()


ACTIONS = {'b_st_show': ('t_stacks', ST_SHOW), 'b_st_pic': ('t_stacks', ST_PIC), 'b_st_rename': ('t_stacks', ST_RENAME),
           'b_st_dup': ('t_stacks', ST_DUP), 'b_st_del': ('t_stacks', ST_DEL),
           'b_m_rename': ('t_machines', M_RENAME), 'b_m_del': ('t_machines', M_DEL),
           'b_m_del_all': ('t_machines', M_DEL_ALL),
           'b_w_rename': ('t_items', W_RENAME), 'b_w_del': ('t_items', W_DEL)}


class _Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            ctl = _Controller(args.command)
            ctl.build()

            class Changed(adsk.core.InputChangedEventHandler):
                def notify(self, a):
                    try:
                        ctl.changed(a.input)
                    except Exception:
                        _ui().messageBox(traceback.format_exc())

            class Execute(adsk.core.CommandEventHandler):
                def notify(self, a):
                    try:
                        ctl.execute()
                    except LibraryError as ex:
                        _ui().messageBox(str(ex), 'QuickStack: not changed')
                    except Exception:
                        _ui().messageBox(traceback.format_exc(), 'QuickStack')

            class Destroy(adsk.core.CommandEventHandler):
                def notify(self, a):
                    if ctl.pending_show:
                        from . import fusion_preview
                        fusion_preview.queue(*ctl.pending_show)

            hs = [Changed(), Execute(), Destroy()]
            args.command.inputChanged.add(hs[0])
            args.command.execute.add(hs[1])
            args.command.destroy.add(hs[2])
            _handlers.extend(hs)
        except Exception:
            _ui().messageBox(traceback.format_exc(), 'QuickStack')


def _where(lib):
    """Where the library lives, in words: the Fusion folder when that's on (the path is only the
    copy on this computer), else the file on disk."""
    try:
        from .fusion_register import load_config
        cfg = load_config()
        if cfg.get('hub_library') and cfg.get('hub_library_folder_id'):
            line = 'Library: in Fusion, ' + (cfg.get('hub_library_folder_name') or 'the chosen folder')
            if getattr(lib, 'read_only', None):
                line += ' (offline: read-only copy on this computer)'
            elif not (lib.workholding or lib.machines or lib.stacks):
                # First open on a computer: the download runs right after this dialog closes.
                line += ('\nEmpty here because this computer hasn\'t downloaded it yet: close this and '
                         'open Library again in a few seconds.')
            return line
    except Exception:
        pass
    return 'Library: on this computer, ' + lib.path


def start(panel, resources):
    ui = _ui()
    from .fusion_ui import clear_command
    clear_command(ui, CMD_ID)
    cd = ui.commandDefinitions.itemById(CMD_ID) or ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'Library', 'Look through stacks, machines and workholding; rename, duplicate or delete them.',
        os.path.join(resources, 'library'))
    h = _Created()
    cd.commandCreated.add(h)
    _handlers.append(h)
    ctrl = panel.controls.itemById(CMD_ID) or panel.controls.addCommand(cd)
    ctrl.isPromoted = True


def stop(panel):
    ui = _ui()
    if panel:
        c = panel.controls.itemById(CMD_ID)
        if c:
            c.deleteMe()
    cd = ui.commandDefinitions.itemById(CMD_ID)
    if cd:
        cd.deleteMe()
    _handlers.clear()
