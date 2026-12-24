"""Settings: tabs for where jobs and the library are saved, Defaults (a section per command) and Advanced."""

import os
import shutil
import traceback

import adsk.core

from .fusion_register import load_config, save_config, library_path
from .library import DEFAULT_PATH, OP1_WCS, OP2_WCS, WCS_LABELS, OP2_OFFSETS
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
        # A group inside a group can't be folded (Fusion), so the top level is tabs and every tab
        # has its own groups. They all start closed: open the one you want to change.
        tabs = self.inputs
        i = tabs.addTabCommandInput('t_folders', 'Folders').children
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
        # 3. What the commands start with, toolpaths and toolbar buttons
        self._build_defaults(tabs.addTabCommandInput('t_defaults', 'Defaults').children)
        # 4. Advanced
        g = tabs.addTabCommandInput('t_adv', 'Advanced').children
        g.addTextBoxCommandInput('prep', 'Dovetail prep template', self.cfg.get('prep_template') or 'Not set',
                                 2, True)
        g.addBoolValueInput('prep_browse', 'Choose template file…', False, '', False)
        g.addBoolValueInput('offline_sync', 'Save fixtures for offline', True, '', False)
        g.addTextBoxCommandInput('offline_note', '', 'Saves a copy of every library fixture on this computer '
                                                     'when you click OK (needs Fusion online). Offline, '
                                                     'stacks are built from these copies. Do it again '
                                                     'after adding or changing a fixture.', 3, True)
        self.cmd.setDialogInitialSize(460, 640)

    def _build_defaults(self, i):
        from .fusion_job import SRC_BY_KEY, MODE_DOWN, MODE_UP
        from .orient import MODE_LABELS
        d = qd.get(self.cfg)
        dd = adsk.core.DropDownStyles.TextListDropDownStyle
        self.def_items = {}

        def section(key, text):
            grp = i.addGroupCommandInput('g_def_' + key, text)
            grp.isExpanded = False
            return grp.children

        def drop(g, key, label, items, now, tip):
            inp = g.addDropDownCommandInput('def_' + key, label, dd)
            for k, text in items:
                inp.listItems.add(text, k == now)
            inp.tooltip = tip
            self.def_items[key] = dict((text, k) for k, text in items)

        i.addTextBoxCommandInput('def_note', '', 'What New Job, New From Job and Orient Part start '
                                                 'with. A job you already built keeps its own choices.', 2, True)
        g = section('newjob', 'New Job')
        drop(g, 'part_from', 'Part from', [(k, SRC_BY_KEY[k]) for k in qd.PART_FROM], d['part_from'],
             'New Job: where the part comes from.')
        g = section('newfrom', 'New From Job')
        drop(g, 'newfrom_part_from', 'Part from', [(k, SRC_BY_KEY[k]) for k in qd.NEWFROM_PART_FROM],
             d['newfrom_part_from'], 'New From Job: where the new part comes from.')
        g = section('orient', 'Orient Part')
        drop(g, 'face_is', 'Face is', [(qd.FACE_DOWN, MODE_DOWN), (qd.FACE_UP, MODE_UP)], d['face_is'],
             'Orient Part: whether the face you pick sits down on the jaws or faces up to the spindle.')
        drop(g, 'setups', 'Setups', [(n, str(n)) for n in qd.SETUPS], d['setups'],
             'Orient Part: how many setups a new job starts with. 1 is OP 1 only, 2 adds OP 2, and so on.')
        drop(g, 'op1_wcs', 'OP 1 WCS', [(qd.OP1_WCS_MACHINE, 'Set in Machine')] + [(k, WCS_LABELS[k]) for k in OP1_WCS],
             d['op1_wcs'], 'Where new OP 1 setups put X0 Y0 Z0, on every machine.\n'
             'Set in Machine: each machine\'s own OP 1 WCS.\n'
             'Stock Top / Bottom Center: the stock box.\nModel Top Center: the top center of the part.\n'
             'Pallet Top Center: where the stack\'s bottom plate sits on the machine.\n'
             'Setups that already exist are not changed.')
        drop(g, 'op2_wcs', 'OP 2 WCS', [(k, WCS_LABELS[k]) for k in OP2_WCS], d['op2_wcs'],
             'Orient Part: where the OP 2 setup puts X0 Y0 Z0.\n'
             'Pallet Top Center: where the stack\'s bottom plate sits on the machine.\n'
             'Model Top Center: the center of the part\'s side that faces the spindle in OP 2.\n'
             'Model Bottom Center: the center of the part\'s side that sits down on the jaws.')
        drop(g, 'op2_offset', 'OP 2 offset', list(OP2_OFFSETS), d['op2_offset'],
             'Orient Part: work offset for OP 2. OP 1 is always G54.')
        drop(g, 'stock_mode', 'Stock mode', list(MODE_LABELS), d['stock_mode'],
             'Orient Part: how the stock is sized.')
        self._build_stack_defaults(section('stacks', 'Stacks and templates'), drop, d)
        g = section('toolpaths', 'Toolpaths')
        drop(g, 'generate', 'Generate', list(qd.GENERATE_LABELS), d['generate'],
             'After Orient Part or Soft Jaws: generate the toolpaths that have never been generated, '
             'right after you close the result message, or leave them for you to right-click > Generate. '
             'Operations copied by New From Job are never generated: they need re-picking first.')
        g.addTextBoxCommandInput('def_gen_note', '', 'Every Build: only toolpaths that have never been '
                                                     'generated. Regenerate out-of-date ones yourself.', 2, True)
        g = section('milling', 'Milling > Setup buttons')
        g.addTextBoxCommandInput('def_mill_note', '', 'QuickStack buttons to show in Manufacture, on the Milling '
                                                      'tab, next to New Setup. All of them stay on the '
                                                      'QUICKSTACK tab.', 2, True)
        for key, text in qd.MILLING_JOB + qd.MILLING_SET_UP:
            box = g.addBoolValueInput('def_mill_' + key, text, True, '', key in d['milling_buttons'])
            box.tooltip = 'Show {} in Manufacture > Milling > Setup.'.format(text)

    def _build_stack_defaults(self, g, drop, d):
        """The stack and template a new job starts with in OP 1 and OP 2, and the soft jaw cut template."""
        from . import fusion_templates as ft
        from .library import Library
        g.addTextBoxCommandInput('def_stacks_note', '', 'What a new job starts with. The OP 1 stack sets the '
                                                        'machine too. OP 2 shows once Setups is 2 or more.', 2, True)
        try:
            # Read as it is on this computer: Settings never waits for the library in Fusion.
            lib = Library(library_path())
            stacks = [(st['id'], '{} › {}'.format(m['name'], st['name']))
                      for m in lib.machine_list() for st in lib.stacks_for(m['id'])]
        except Exception:
            stacks = []
        templates = sorted(((url, lab) for lab, url in ft.list_templates()), key=lambda t: t[1].lower())

        def pick(key, label, first, items, missing, tip):
            now = d[key]
            if now not in [k for k, _ in first + items]:   # keep it: the list may only be out of reach
                first = first + [(now, missing)]
            drop(g, key, label, first + items, now, tip)

        def stack(key, label, unset, tip):
            pick(key, label, [('', unset)], stacks, 'Keep the saved stack (not found in the library)', tip)

        def template(key, label, tip):
            pick(key, label, [(qd.TPL_LAST, 'Last one I used'), (qd.TPL_NONE, ft.NONE)], templates,
                 'Keep the saved template (not found on this computer)', tip)

        stack('op1_stack', 'OP 1 stack', 'First in the list',
              'Orient Part: the OP 1 stack a new job starts with, on its machine.')
        template('op1_template', 'OP 1 template', 'Orient Part: the toolpath template for a new OP 1 setup.')
        stack('op2_stack', 'OP 2 stack', '(none)',
              'Orient Part: the OP 2 stack a job starts with when you set Setups to 2 or more.')
        template('op2_template', 'OP 2 template', 'Orient Part: the toolpath template for machining the part in '
                                                  'a new OP 2 setup.')
        template('softjaw_template', 'Jaw cut', 'Orient Part: the toolpath template for cutting the soft jaws, used '
                                                'in the OP2 Softjaws setup.')

    def _read_defaults(self):
        out = {}
        for key, by_text in self.def_items.items():
            item = self.inputs.itemById('def_' + key).selectedItem
            if item is not None and item.name in by_text:
                out[key] = by_text[item.name]
        out['milling_buttons'] = [k for k in qd.MILLING_IDS if self.inputs.itemById('def_mill_' + k).value]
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
        before = qd.get(self.cfg)['milling_buttons']
        self._read_defaults()
        save_config(self.cfg)
        if self.cfg['defaults']['milling_buttons'] != before:
            from . import fusion_milling
            fusion_milling.queue_refresh()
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
                self.cfg['local_jobs'] = False
                save_config(self.cfg)
                msgs.append('Jobs on this computer is OFF: choose its folder first.')
            else:
                msgs.append('Jobs: on this computer, exported to ' + self.cfg['local_folder'])
        else:
            msgs.append('Jobs folder: ' + _folder_label(self.cfg))
        if not (self.cfg.get('hub_library') and self.cfg.get('hub_library_folder_id')):
            msgs.append('Library: on this computer, ' + (self.cfg.get('library_path') or DEFAULT_PATH))
        msgs.append('Prep template: ' + (self.cfg.get('prep_template') or 'not set'))
        msgs.append('New toolpaths: ' + ('generated after Build' if qd.generate(self.cfg)
                                         else 'not generated (right-click the setup > Generate)'))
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
        CMD_ID, 'Settings', 'Where jobs and the library are saved, what New Job, New From Job and '
                            'Orient Part start with, whether new toolpaths are generated, and '
                            'which buttons show in Milling > Setup.',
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
