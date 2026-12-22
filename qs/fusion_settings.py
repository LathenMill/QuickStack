"""Settings: where jobs are saved (a Fusion folder) and where the library lives (a disk folder)."""

import os
import shutil
import traceback

import adsk.core

from .fusion_register import load_config, save_config, library_path
from .library import DEFAULT_PATH, LibraryError, OP1_WCS, machine_wcs, op2_wcs_choices, WCS_LABELS, OP2_OFFSETS
from . import config_file
from . import defaults as qd

CMD_ID = 'QuickStack_Settings'
_handlers = []


def _ui():
    return adsk.core.Application.get().userInterface


def _folder_label(cfg):
    if not cfg.get('jobs_folder_id'):
        return 'Not set: jobs save to whatever folder is open in the Data Panel.'
    return '{} / {}'.format(cfg.get('jobs_project_name', '?'), cfg.get('jobs_folder_name', '?'))


class _Controller(object):
    def __init__(self, cmd):
        self.cmd = cmd
        self.inputs = cmd.commandInputs
        self.cfg = load_config()
        self.new_lib_dir = None

    def build(self):
        i = self.inputs
        if self.cfg.get(config_file.UNREADABLE):
            i.addTextBoxCommandInput('err', '', 'The settings file can\'t be read right now (another program may '
                                                'have it open). Close this and try again in a moment.', 4, True)
            self.cmd.isOKButtonVisible = False
            return
        if self.cfg.get(config_file.LOST):
            i.addTextBoxCommandInput('lost', '', 'Your settings were damaged and need setting again. Check Where '
                                                 'jobs are saved first: jobs are not saved until you click OK.', 3, True)
        # Every group starts closed: open the one you want to change.
        # 1. Where jobs go
        grp = i.addGroupCommandInput('g_jobs', 'Where jobs are saved')
        grp.isExpanded = False
        g = grp.children
        g.addBoolValueInput('local_jobs', 'On this computer (never the cloud)', True, '',
                            bool(self.cfg.get('local_jobs')))
        g.addTextBoxCommandInput('local', 'Folder', self.cfg.get('local_folder') or 'No folder chosen', 2, True)
        g.addBoolValueInput('local_browse', 'Choose folder…', False, '', False)
        g.addTextBoxCommandInput('local_note', '', 'Fixtures are copied into each job and the job is exported '
                                                   'as .f3d to this folder after every step.', 2, True)
        g.addTextBoxCommandInput('jobs', 'Cloud folder', _folder_label(self.cfg), 2, True)
        g.addBoolValueInput('use_active', 'Use the folder open in the Data Panel', False, '', False)
        # 2. Where the library lives
        grp = i.addGroupCommandInput('g_libwhere', 'Where the library is kept')
        grp.isExpanded = False
        g = grp.children
        g.addBoolValueInput('hub_library', 'In Fusion (a hub folder every computer can reach)', True, '',
                            bool(self.cfg.get('hub_library')))
        g.addTextBoxCommandInput('hub', 'Hub folder', self.cfg.get('hub_library_folder_name') or 'No folder chosen',
                                 2, True)
        g.addBoolValueInput('hub_use_active', 'Use the folder open in the Data Panel', False, '', False)
        g.addTextBoxCommandInput('lib', 'Or on disk', library_path(), 2, True)
        g.addBoolValueInput('browse', 'Choose disk folder…', False, '', False)
        g.addTextBoxCommandInput('note', '', 'On disk: pick a folder every programming PC can see (OneDrive '
                                             'or SharePoint). Your current library is copied there if that '
                                             'folder has none yet.', 3, True)
        # 3. What New Job, New From Job and Orient Part start with
        self._build_defaults(i)
        # 4. Advanced
        adv = i.addGroupCommandInput('g_adv', 'Advanced')
        adv.isExpanded = False
        g = adv.children
        g.addTextBoxCommandInput('prep', 'Dovetail prep template', self.cfg.get('prep_template') or 'Not set',
                                 2, True)
        g.addBoolValueInput('prep_browse', 'Choose template file…', False, '', False)
        g.addBoolValueInput('prep_generate', 'Generate template toolpaths (all setups)', True, '',
                            self.cfg.get('prep_generate', True))
        g.addBoolValueInput('offline_sync', 'Save fixtures for offline', True, '', False)
        g.addTextBoxCommandInput('offline_note', '', 'Saves a copy of every library fixture on this computer '
                                                     'when you click OK (needs Fusion online). Offline, '
                                                     'stacks are built from these copies. Fixtures you use '
                                                     'online are saved automatically.', 3, True)
        self.cmd.setDialogInitialSize(460, 640)

    def _build_defaults(self, i):
        from .fusion_job import SRC_BY_KEY, MODE_DOWN, MODE_UP
        from .orient import MODE_LABELS
        d = qd.get(self.cfg)
        grp = i.addGroupCommandInput('g_defaults', 'Defaults')
        grp.isExpanded = False
        g = grp.children
        dd = adsk.core.DropDownStyles.TextListDropDownStyle
        self.def_items = {}

        def heading(key, text):
            g.addTextBoxCommandInput('def_h_' + key, '', '<b>{}</b>'.format(text), 1, True)

        def drop(key, label, items, now, tip):
            inp = g.addDropDownCommandInput('def_' + key, label, dd)
            for k, text in items:
                inp.listItems.add(text, k == now)
            inp.tooltip = tip
            self.def_items[key] = dict((text, k) for k, text in items)

        g.addTextBoxCommandInput('def_note', '', 'What New Job, New From Job and Orient Part start '
                                                 'with. A job you already built keeps its own choices.', 2, True)
        heading('newjob', 'New Job')
        drop('part_from', 'Part from', [(k, SRC_BY_KEY[k]) for k in qd.PART_FROM], d['part_from'],
             'New Job: where the part comes from.')
        heading('newfrom', 'New From Job')
        drop('newfrom_part_from', 'Part from', [(k, SRC_BY_KEY[k]) for k in qd.NEWFROM_PART_FROM],
             d['newfrom_part_from'], 'New From Job: where the new part comes from.')
        heading('orient', 'Orient Part')
        drop('face_is', 'Face is', [(qd.FACE_DOWN, MODE_DOWN), (qd.FACE_UP, MODE_UP)], d['face_is'],
             'Orient Part: whether the face you pick sits down on the jaws or faces up to the spindle.')
        drop('op1_wcs', 'OP 1 WCS', [(k, WCS_LABELS[k]) for k in OP1_WCS], d['op1_wcs'],
             'Where new OP 1 setups put X0 Y0 Z0, on every machine that doesn\'t have its own choice in '
             'Machine.\nModel Top Center: the part\'s box, top center.\nStock Top / Bottom Center: the stock.\n'
             'Table Top Center: where the stack\'s bottom plate sits on the machine (FM_PlateMount).\n'
             'Setups that already exist are not changed.')
        self._own_wcs(g)
        drop('op2_wcs', 'OP 2 WCS', [(k, WCS_LABELS[k]) for k in op2_wcs_choices(d['op2_wcs'])], d['op2_wcs'],
             'Orient Part: where the OP 2 setup puts X0 Y0 Z0.\nTable Top Center: where the stack\'s bottom '
             'plate sits on the machine.\nModel Top Center: the center of the part\'s side that faces the '
             'spindle in OP 2.')
        drop('op2_offset', 'OP 2 offset', list(OP2_OFFSETS), d['op2_offset'],
             'Orient Part: work offset for OP 2. OP 1 is always G54.')
        drop('stock_mode', 'Stock mode', list(MODE_LABELS), d['stock_mode'],
             'Orient Part: how the stock is sized.')

    def _own_wcs(self, g):
        """Machines with their own OP 1 WCS don't follow the setting above: name them, with a box to
        make them follow it."""
        self.lib, own = None, []
        try:
            from .fusion_register import open_library
            self.lib = open_library()
            own = ['{} ({})'.format(m['name'], WCS_LABELS[machine_wcs(m)]) for m in self.lib.machine_list()
                   if machine_wcs(m)]
        except Exception:
            pass                                      # Settings must open even when the library can't
        if not own:
            return
        g.addTextBoxCommandInput('own_wcs', '', 'These machines have their own OP 1 WCS: ' + ', '.join(own), 3, True)
        g.addBoolValueInput('own_wcs_reset', 'Use this OP 1 WCS on them too', True, '', False).tooltip = (
            'Clears those machines\' own choice, so they follow OP 1 WCS above. The library is shared: this '
            'changes them for everyone who uses it.')

    def _reset_own_wcs(self):
        box = self.inputs.itemById('own_wcs_reset')
        if box is None or not box.value:
            return None
        names = []
        for m in self.lib.machine_list():
            if machine_wcs(m):
                m['wcs'] = {'op1': None}
                names.append(m['name'])
        try:
            self.lib.save()
        except (LibraryError, OSError) as ex:
            return '✖ Machines not changed: {}'.format(ex)
        return 'OP 1 WCS now follows Settings on: ' + ', '.join(names)

    def _read_defaults(self):
        out = {}
        for key, by_text in self.def_items.items():
            item = self.inputs.itemById('def_' + key).selectedItem
            if item is not None and item.name in by_text:
                out[key] = by_text[item.name]
        self.cfg['defaults'] = qd.get({'defaults': out})

    def changed(self, inp):
        app = adsk.core.Application.get()
        if inp.id == 'use_active':
            folder = app.data.activeFolder
            if folder is None:
                _ui().messageBox('Open the jobs folder in the Data Panel first.', 'QuickStack')
                return
            self.cfg['jobs_folder_id'] = folder.id
            self.cfg['jobs_folder_name'] = folder.name
            try:
                self.cfg['jobs_project_name'] = app.data.activeProject.name
            except Exception:
                self.cfg['jobs_project_name'] = '?'
            self.inputs.itemById('jobs').text = _folder_label(self.cfg)
        elif inp.id == 'prep_browse':
            dlg = _ui().createFileDialog()
            dlg.title = 'Dovetail prep template'
            dlg.filter = 'CAM templates (*.f3dhsm-template;*.F3DHSM-TEMPLATE);;All files (*.*)'
            if dlg.showOpen() == adsk.core.DialogResults.DialogOK:
                self.cfg['prep_template'] = dlg.filename
                self.inputs.itemById('prep').text = dlg.filename
        elif inp.id == 'prep_generate':
            self.cfg['prep_generate'] = inp.value
        elif inp.id == 'hub_library':
            self.cfg['hub_library'] = inp.value
        elif inp.id == 'hub_use_active':
            app = adsk.core.Application.get()
            fold = app.data.activeFolder
            if fold is None:
                _ui().messageBox('Open the folder for the library in the Data Panel first.', 'QuickStack')
                return
            self.cfg['hub_library_folder_id'] = fold.id
            try:
                proj = app.data.activeProject.name
            except Exception:
                proj = '?'
            self.cfg['hub_library_folder_name'] = '{} / {}'.format(proj, fold.name)
            self.inputs.itemById('hub').text = self.cfg['hub_library_folder_name']
        elif inp.id == 'local_jobs':
            self.cfg['local_jobs'] = inp.value
        elif inp.id == 'local_browse':
            dlg = _ui().createFolderDialog()
            dlg.title = 'Local jobs folder'
            if dlg.showDialog() == adsk.core.DialogResults.DialogOK:
                self.cfg['local_folder'] = dlg.folder
                self.inputs.itemById('local').text = dlg.folder
        elif inp.id == 'browse':
            dlg = _ui().createFolderDialog()
            dlg.title = 'QuickStack library folder'
            if dlg.showDialog() == adsk.core.DialogResults.DialogOK:
                self.new_lib_dir = dlg.folder
                self.inputs.itemById('lib').text = os.path.join(dlg.folder, 'library.json')

    def execute(self):
        msgs = []
        if self.new_lib_dir:
            target = os.path.join(self.new_lib_dir, 'library.json')
            current = library_path()
            if not os.path.exists(target) and os.path.exists(current) and \
                    os.path.normcase(current) != os.path.normcase(target):
                shutil.copy2(current, target)
                msgs.append('Copied your library to {}.'.format(target))
            elif os.path.exists(target):
                msgs.append('Using the library already in {}.'.format(self.new_lib_dir))
            self.cfg['library_path'] = target
        self._read_defaults()
        self.cfg.pop(config_file.LOST, None)         # looked at and set again
        save_config(self.cfg)
        note = self._reset_own_wcs()
        if note:
            msgs.append(note)
        if self.inputs.itemById('offline_sync').value:
            from . import fusion_fixcache
            fusion_fixcache.queue_sync()
            msgs.append('Saving fixtures for offline after this closes …')
        if self.cfg.get('hub_library'):
            if not self.cfg.get('hub_library_folder_id'):
                self.cfg['hub_library'] = False
                msgs.append('Library in Fusion is OFF: choose its hub folder first.')
            else:
                # Save the choice first. Fusion won't list a folder's files while a command is
                # running, so the sync (download, or first upload, merging both) runs right after
                # this dialog closes, and then reports what it found.
                save_config(self.cfg)
                from . import fusion_hublib
                fusion_hublib.queue_refresh(report=True)
                msgs.append('Library: in Fusion, {} (syncing after this closes …)'.format(
                    self.cfg['hub_library_folder_name']))
            save_config(self.cfg)
        if self.cfg.get('local_jobs'):
            if not self.cfg.get('local_folder'):
                msgs.append('✖ Jobs stay on this computer, but NO FOLDER is chosen: jobs won\'t be saved until '
                            'you choose one.')
            else:
                msgs.append('Jobs: on this computer, exported to ' + self.cfg['local_folder'])
        else:
            msgs.append('Jobs folder: ' + _folder_label(self.cfg))
        if not (self.cfg.get('hub_library') and self.cfg.get('hub_library_folder_id')):
            msgs.append('Library: on this computer, ' + (self.cfg.get('library_path') or DEFAULT_PATH))
        msgs.append('Prep template: ' + (self.cfg.get('prep_template') or 'not set'))
        _ui().messageBox('\n'.join(msgs), 'QuickStack settings')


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
                    except Exception:
                        _ui().messageBox(traceback.format_exc(), 'QuickStack')

            hs = [Changed(), Execute()]
            args.command.inputChanged.add(hs[0])
            args.command.execute.add(hs[1])
            _handlers.extend(hs)
        except Exception:
            _ui().messageBox(traceback.format_exc(), 'QuickStack')


def start(panel, resources):
    ui = _ui()
    from .fusion_ui import clear_command
    clear_command(ui, CMD_ID)
    cd = ui.commandDefinitions.itemById(CMD_ID) or ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'Settings', 'Where jobs and the library are saved, and what New Job, New From Job and '
                            'Orient Part start with.',
        os.path.join(resources, 'settings'))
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
