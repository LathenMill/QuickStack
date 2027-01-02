"""Settings: tabs for where jobs and the library are saved, Defaults (a section per command) and Advanced."""

import os
import shutil
import traceback

import adsk.core

from .fusion_register import atomic_write_json, forget_shop, load_config, save_config, library_path
from .library import DEFAULT_PATH, OP2_OFFSETS
from . import backup, config_file, fusion_backup, ready, shop
from . import defaults as qd

CMD_ID = 'QuickStack_Settings'
_handlers = []


def _ui():
    return adsk.core.Application.get().userInterface


SHOP_NAMES = {'posts': 'some posts', 'prep_from': 'Prep template', 'op1_template': 'OP 1 template',
              'op2_template': 'OP 2 template', 'softjaw_template': 'Jaw cut'}
SHOP_EDIT_LABEL = 'Change the shop settings (for everyone)'
WORK_ORDERS_LABEL = 'A folder for each work order'
PREP_FILE_LABEL = 'Template file (below)'


def _folder_label(cfg):
    if not cfg.get('jobs_folder_id'):
        return 'Not set: jobs save to whatever folder is open in the Data Panel.'
    return '{} / {}'.format(cfg.get('jobs_project_name', '?'), cfg.get('jobs_folder_name', '?'))


class _Controller(object):
    def __init__(self, cmd):
        self.cmd = cmd
        self.inputs = cmd.commandInputs
        forget_shop()                                  # the shop file as it is now
        self.cfg = load_config()
        self.shop_was = self.cfg.get(shop.KEY)
        self.shop_new = self.shop_moved = False
        try:
            self.shop_seen = shop.read(self.shop_was) if self.shop_was else None
        except (OSError, ValueError):
            self.shop_seen = None
        self.new_lib_dir = None

    def build(self):
        # A group inside a group can't be folded (Fusion), so the top level is tabs and every tab
        # has its own groups. They all start closed: open the one you want to change.
        tabs = self.inputs
        if self.cfg.get(config_file.UNREADABLE):
            tabs.addTextBoxCommandInput('err', '', 'The settings file can\'t be read right now (another program may '
                                                   'have it open). Close this and try again in a moment.', 4, True)
            self.cmd.isOKButtonVisible = False
            return
        i = tabs.addTabCommandInput('t_folders', 'Folders').children
        if self.cfg.get(config_file.LOST):
            i.addTextBoxCommandInput('lost', '', 'Your settings were damaged and need setting again. Check Where '
                                                 'jobs are saved first: jobs are not saved until you click OK.', 3, True)
        # 1. Where jobs go
        grp = i.addGroupCommandInput('g_jobs', 'Where jobs are saved')
        grp.isExpanded = False
        g = grp.children
        g.addBoolValueInput('local_jobs', 'On this computer (never the cloud)', True, '',
                            bool(self.cfg.get('local_jobs')))
        g.addTextBoxCommandInput('local', 'Folder', self.cfg.get('local_folder') or 'No folder chosen', 2, True)
        g.addBoolValueInput('local_browse', 'Choose folder…', False, '', False)
        g.addTextBoxCommandInput('local_note', '', self._local_text(), 4, True)
        g.addBoolValueInput('work_orders', WORK_ORDERS_LABEL, True, '', bool(self.cfg.get('work_orders'))).tooltip = (
            'You choose the folder above once: the one all your work orders go in. New Job asks for the work order '
            'number, and the first Build makes that work order\'s folder in it, with CAMPLETE, '
            'POSTED G-CODE, SETUP SHEETS and TOOLING in it. The job is saved there, and Post sorts the posted '
            'programs into it.\nA folder called WORK ORDER TEMPLATE next to them is copied for each new one.')
        g.addTextBoxCommandInput('jobs', 'Cloud folder', _folder_label(self.cfg), 2, True)
        g.addBoolValueInput('use_active', 'Use the folder open in the Data Panel', False, '', False)
        g.addStringValueInput('job_ending', 'Add to job names', self.cfg.get('job_ending') or '').tooltip = (
            'Goes on the end of a new job\'s file name, after the part\'s name. With Machining, a job for '
            'Bracket is saved as Bracket Machining.\nLeave it blank to use just the part\'s name. A name you '
            'type in New From Job is used as typed. Jobs already saved keep their names.')
        # 2. The shop's settings file
        grp = i.addGroupCommandInput('g_shop', 'Shop settings (the same on every computer)')
        grp.isExpanded = False
        g = grp.children
        g.addTextBoxCommandInput('shop_path', 'File', self.cfg.get(shop.KEY) or 'Not used', 2, True)
        g.addBoolValueInput('shop_browse', 'Choose the shop folder…', False, '', False)
        g.addBoolValueInput('shop_stop', 'Stop using it on this computer', False, '', False)
        g.addBoolValueInput('shop_edit', SHOP_EDIT_LABEL, True, '', False).tooltip = (
            'Unlocks everything the shop file sets. Click OK to save it for every computer that uses the file.')
        g.addTextBoxCommandInput('shop_note', '', self._shop_text(), 5, True)
        # 3. Where the library lives
        grp = i.addGroupCommandInput('g_libwhere', 'Where the library is kept')
        grp.isExpanded = False
        g = grp.children
        self.hub_was = (bool(self.cfg.get('hub_library')), self.cfg.get('hub_library_folder_id'))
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
        g.addBoolValueInput('library_backup', 'Back it up to the hub folder once a day', True, '',
                            bool(self.cfg.get(backup.KEY))).tooltip = (
            'For a library kept on disk. A copy goes to the hub folder above on days the library has changed. '
            'QuickStack keeps working from the one on disk.')
        g.addTextBoxCommandInput('backup_note', '', fusion_backup.last_line() if self.cfg.get(backup.KEY) else
                                 'Off.', 1, True)
        self.backup_was = (bool(self.cfg.get(backup.KEY)), self.cfg.get('hub_library_folder_id'))
        self._build_defaults(tabs.addTabCommandInput('t_defaults', 'Defaults').children)
        # 4. Advanced
        g = tabs.addTabCommandInput('t_adv', 'Advanced').children
        g.addBoolValueInput('offline_sync', 'Save fixtures for offline', True, '', False)
        g.addTextBoxCommandInput('offline_note', '', 'Saves a copy of every library fixture on this computer '
                                                     'when you click OK (needs Fusion online). Offline, '
                                                     'stacks are built from these copies. Do it again '
                                                     'after adding or changing a fixture.', 3, True)
        g.addBoolValueInput('ready_stacks', 'Ready-made stack files', True, '', bool(self.cfg.get(ready.KEY)))
        g.addTextBoxCommandInput('ready_folder', 'Kept in', self.cfg.get(ready.FOLDER_NAME) or 'No folder chosen', 2, True)
        g.addBoolValueInput('ready_use_active', 'Use the folder open in the Data Panel', False, '', False)
        g.addTextBoxCommandInput('ready_note', '', 'Faster Builds. The first time a job uses a plate, vise and hard '
                                                   'jaws together, QuickStack saves them as one Fusion file in '
                                                   'this folder, and later jobs bring in that file. In the job, '
                                                   'each piece is still linked to its own file.', 4, True)
        self._shop_locks()
        self.cmd.setDialogInitialSize(560, 640)

    def _local_text(self):
        warning = config_file.synced_warning(self.cfg.get('local_folder')) if self.cfg.get('local_jobs') else ''
        return warning or ('Fixtures are copied into each job and the job is exported as .f3d to this folder after '
                           'every step.')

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

        i.addTextBoxCommandInput('def_note', '', 'What New Job, New From Job and Build Job start '
                                                 'with. A job you already built keeps its own choices.', 2, True)
        g = section('newjob', 'New Job')
        drop(g, 'part_from', 'Part from', [(k, SRC_BY_KEY[k]) for k in qd.PART_FROM], d['part_from'],
             'New Job: where the part comes from.')
        g = section('newfrom', 'New From Job')
        drop(g, 'newfrom_part_from', 'Part from', [(k, SRC_BY_KEY[k]) for k in qd.NEWFROM_PART_FROM],
             d['newfrom_part_from'], 'New From Job: where the new part comes from.')
        g = section('orient', 'Build Job')
        drop(g, 'face_is', 'Face is', [(qd.FACE_DOWN, MODE_DOWN), (qd.FACE_UP, MODE_UP)], d['face_is'],
             'Build Job: whether the face you pick sits down on the jaws or faces up to the spindle.')
        drop(g, 'setups', 'Setups', [(n, str(n)) for n in qd.SETUPS], d['setups'],
             'Build Job: how many setups a new job starts with. 1 is OP 1 only, 2 adds OP 2, and so on.')
        drop(g, 'op2_offset', 'OP 2 offset', list(OP2_OFFSETS), d['op2_offset'],
             'Build Job: work offset for OP 2. It starts higher when OP 1 (set in Machine) is on this one or above.')
        g.addTextBoxCommandInput('def_wcs_note', '', 'WCS and the OP 1 offset are set on each machine: '
                                                     'click Machine.', 2, True)
        drop(g, 'stock_mode', 'Stock mode', list(MODE_LABELS), d['stock_mode'],
             'Build Job: how the stock is sized.')
        drop(g, 'jaw_rows', 'Jaw choices', list(qd.JAW_ROW_LABELS), d['jaw_rows'],
             'Build Job: where Jaws, Jaw position, Reversed jaws, Rests on and Number of jaws show.\n'
             'Under every stack: use one saved stack and change its jaws for each job.\n'
             'Only under Build for this job: a saved stack is used as it is. A job that already has its own jaws '
             'still shows them.')
        from .fusion_machines import _length_units
        clear = g.addValueInput('def_op1_clear_cm', 'OP 1 jaw clearance', _length_units(),
                                adsk.core.ValueInput.createByReal(d['op1_clear_cm']))
        clear.minimumValue = 0.0
        clear.isMinimumInclusive = True
        clear.tooltip = ('The least room you want between the bottom of the part and the top of the flat OP 1 jaws. '
                         'Build Job warns when there is less, on every job.\n'
                         'It\'s added to what the jaws grip, and doesn\'t change the stock size. '
                         '0 = warn only when the part sits down between the jaws.')
        relief = g.addValueInput('def_relief_tool_cm', 'Soft jaw relief end mill', _length_units(),
                                 adsk.core.ValueInput.createByReal(d['relief_tool_cm']))
        relief.tooltip = ('Soft Jaws: the Corner relief end mill a job starts with, until you cut its jaws with '
                          'another one.')
        from .dovetail import MAX_SLOT_CUTTER
        from .fusion_softjaw import RELIEF_TIP
        from .softjaw import RELIEF_LABELS
        drop(g, 'relief_style', 'Soft jaw relief style', list(RELIEF_LABELS), d['relief_style'],
             'Soft Jaws: the Relief style a job starts with, until you cut its jaws with another one.\n' + RELIEF_TIP)
        bolts = g.addValueInput('def_bolt_clear_cm', 'Soft jaw bolt clearance', _length_units(),
                                adsk.core.ValueInput.createByReal(d['bolt_clear_cm']))
        bolts.minimumValue, bolts.isMinimumInclusive = 0.0, True
        bolts.tooltip = ('The least room you want between the pocket and the bolts modelled in your soft jaws. With less, '
                         'Soft Jaws doesn\'t cut them. Drilled corner reliefs count with their 118° drill point.\n'
                         '0 = not checked before the cut: it only warns when the pocket runs into a bolt.\n'
                         'Your own setting: a shop settings file doesn\'t change it.')
        g = section('dovetail', 'Dovetail prep')
        g.addTextBoxCommandInput('def_dt_note', '', 'The sketches to pick Prep\'s toolpaths from, on a dovetail '
                                                    'fixture. For new jobs: one you already built keeps its own.', 2, True)
        for key, name, tip in (
                ('slot_cutter_cm', 'Pin slot end mill', 'The end mill that roughs the pin slot. The Pin slot cutter path '
                                                        'sketch is as wide as this. At most 4 mm, or it won\'t fit the slot.'),
                ('plunge_clear_cm', 'Pin slot plunge clearance', 'How far clear of the dovetail that end mill is when it '
                                                                 'plunges.'),
                ('line_past_cm', 'Guide lines past the block', 'How far the Dovetail corner lines run past each end of '
                                                               'the block.')):
            box = g.addValueInput('def_' + key, name, _length_units(), adsk.core.ValueInput.createByReal(d[key]))
            box.minimumValue, box.isMinimumInclusive = 0.0, key != 'slot_cutter_cm'
            if key == 'slot_cutter_cm':
                box.maximumValue, box.isMaximumInclusive = MAX_SLOT_CUTTER, True
            box.tooltip = tip
        self._build_stack_defaults(section('stacks', 'Stacks and templates'), drop, d)
        g = section('toolpaths', 'Toolpaths')
        drop(g, 'generate', 'Generate', list(qd.GENERATE_LABELS), d['generate'],
             'After Build Job or Soft Jaws: generate the toolpaths that have never been generated, '
             'right after you close the result message, or leave them for you to right-click > Generate. '
             'Operations copied by New From Job are never generated: they need re-picking first.')
        g.addTextBoxCommandInput('def_gen_note', '', 'Every Build: only toolpaths that have never been '
                                                     'generated. Regenerate out-of-date ones yourself.', 2, True)
        g = section('view', 'After Build')
        drop(g, 'show_first_op', 'Show', list(qd.SHOW_LABELS), d['show_first_op'],
             'When Build adds stacks to a job: leave them all showing, or only the first op\'s (Prep if there is one, '
             'else OP 1). Turn the others on with their light bulbs. What you show or hide later stays that way.')
        g = section('notes', 'Setup notes')
        drop(g, 'setup_notes', 'Workholding in setup notes', list(qd.NOTES_LABELS), d['setup_notes'],
             'Build Job and Soft Jaws write the stack, plate, vise or chuck and jaws in each setup\'s notes, so '
             'a post that prints the notes puts them at the top of the program. Your own notes are kept.')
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

        pick('prep_from', 'Prep template', [(qd.PREP_NONE, ft.NONE), (qd.PREP_FILE, PREP_FILE_LABEL)], templates,
             'Keep the saved template (not found on this computer)',
             'Build Job: the toolpath template for a new Prep setup (cuts the dovetail). Pick one from your '
             'template library, or use a template file.')
        g.addTextBoxCommandInput('prep', 'Template file', self.cfg.get('prep_template') or 'Not set', 2, True)
        g.addBoolValueInput('prep_browse', 'Choose template file…', False, '', False)
        stack('op1_stack', 'OP 1 stack', 'First in the list',
              'Build Job: the OP 1 stack a new job starts with, on its machine.')
        template('op1_template', 'OP 1 template', 'Build Job: the toolpath template for a new OP 1 setup.')
        stack('op2_stack', 'OP 2 stack', '(none)',
              'Build Job: the OP 2 stack a job starts with when you set Setups to 2 or more.')
        template('op2_template', 'OP 2 template', 'Build Job: the toolpath template for machining the part in '
                                                  'a new OP 2 setup.')
        template('softjaw_template', 'Jaw cut', 'Build Job: the toolpath template for cutting the soft jaws, used '
                                                'in the OP2 Softjaws setup.')

    # -------------------------------------------------------- shop settings

    def _shop_text(self):
        path = self.cfg.get(shop.KEY)
        if not path:
            return ('One file that sets up every computer the same: work order folders, never the cloud, posts, '
                    'templates and defaults. Choose a folder everyone can reach.')
        if self.shop_new:
            return 'No shop settings there yet. Click OK to make them from what\'s set on this computer now.'
        if self.shop_moved:
            return 'This computer uses these shop settings after you click OK.'
        return (self.cfg.get(shop.NOTE) or 'In use. Settings that are greyed out are set by the shop.') + \
            ' Folders, buttons and the library are set on each computer.'

    def _shop_locks(self):
        """Grey out what the shop file sets, unless it's being changed."""
        edit = self.inputs.itemById('shop_edit').value
        for key, group, input_id in [('work_orders', 'top', 'work_orders'), ('local_jobs', 'top', 'local_jobs')] + \
                [(k, 'defaults', 'def_' + k) for k in shop.DEFAULT_KEYS]:
            inp = self.inputs.itemById(input_id)
            if inp is not None:
                inp.isEnabled = edit or not shop.sets(self.cfg, key, group)
        used = shop.in_use(self.cfg)
        self.inputs.itemById('shop_stop').isVisible = used
        self.inputs.itemById('shop_edit').isVisible = used and not self.shop_new and not self.shop_moved

    def _shop_changed(self, inp):
        if inp.id == 'shop_browse':
            dlg = _ui().createFolderDialog()
            dlg.title = 'Folder for the shop settings file'
            if dlg.showDialog() != adsk.core.DialogResults.DialogOK:
                return
            path = os.path.join(dlg.folder, shop.FILE_NAME)
            self.shop_new = not os.path.exists(path)
            self.shop_moved = not self.shop_new
            self.cfg[shop.KEY] = path
        elif inp.id == 'shop_stop':
            self.cfg.pop(shop.KEY, None)
            self.shop_new = self.shop_moved = False
        self.inputs.itemById('shop_path').text = self.cfg.get(shop.KEY) or 'Not used'
        self.inputs.itemById('shop_note').text = self._shop_text()
        self._shop_locks()

    def _save_shop(self):
        """Write the shop file when it's new or being changed. Returns a line for the message."""
        path = self.cfg.get(shop.KEY)
        if not path:
            return 'Shop settings: not used any more on this computer.' if self.shop_was else None
        if not (self.shop_new or self.inputs.itemById('shop_edit').value):
            return 'Shop settings: ' + path
        data, left = shop.make(self.cfg, qd.get(self.cfg))
        try:
            if self.shop_new and os.path.exists(path):
                raise RuntimeError('someone else just made them. Open Settings again to use theirs.')
            if not self.shop_new and shop.read(path) != self.shop_seen:
                raise RuntimeError('someone else changed them while this was open. Open Settings again.')
            atomic_write_json(path, data)
        except (OSError, ValueError, RuntimeError) as ex:
            if self.shop_new:
                self.cfg.pop(shop.KEY, None)           # nothing there to follow
            return '✖ Shop settings NOT saved: {}'.format(ex)
        line = 'Shop settings saved for everyone: ' + path
        if (self.shop_seen or {}).get('local_jobs') and not data.get('local_jobs'):
            line += ('\n⚠ The shop no longer sets On this computer (never the cloud), but it stays on at each '
                     'computer until someone unticks it there.')
        if left:
            line += ('\n⚠ Not shared: {}. They\'re in this computer\'s Local library. Put them in the Cloud library '
                     'and pick them again.'.format(', '.join(SHOP_NAMES.get(k, k) for k in left)))
        return line

    def _prep_text(self):
        path, url = qd.prep_source(None, self.cfg)
        if url:
            return next((lab for lab, k in self.def_items['prep_from'].items() if k == url), url)
        return path or ('none' if qd.get(self.cfg)['prep_from'] == qd.PREP_NONE else 'not set')

    def _backup_line(self):
        """What the daily backup does now, for the message. Makes the first one when it was just turned on."""
        if not self.cfg.get(backup.KEY):
            return None
        if self.cfg.get('hub_library'):
            return 'Library backup: not needed, the library is in Fusion.'
        if not self.cfg.get('hub_library_folder_id'):
            return '✖ Library backup: NO HUB FOLDER is chosen, so none is made.'
        if not backup.on(self.cfg):
            return 'Library backup: none is made while jobs stay on this computer (never the cloud).'
        now = (True, self.cfg['hub_library_folder_id'])
        if now != self.backup_was:
            fusion_backup.queue(self.cfg, report=True)
        return 'Library backup: once a day to ' + (self.cfg.get('hub_library_folder_name') or 'the hub folder')

    def _read_defaults(self):
        from .dovetail import PREP_SIZES
        out = {}
        for key, by_text in self.def_items.items():
            item = self.inputs.itemById('def_' + key).selectedItem
            if item is not None and item.name in by_text:
                out[key] = by_text[item.name]
        out['op1_clear_cm'] = self.inputs.itemById('def_op1_clear_cm').value
        out['relief_tool_cm'] = self.inputs.itemById('def_relief_tool_cm').value
        out['bolt_clear_cm'] = self.inputs.itemById('def_bolt_clear_cm').value
        for key in PREP_SIZES:
            out[key] = self.inputs.itemById('def_' + key).value
        out['milling_buttons'] = [k for k in qd.MILLING_IDS if self.inputs.itemById('def_mill_' + k).value]
        self.cfg['defaults'] = qd.keep_saved_wcs(qd.get({'defaults': out}), self.cfg)

    def changed(self, inp):
        app = adsk.core.Application.get()
        if inp.id in ('shop_browse', 'shop_stop', 'shop_edit'):
            self._shop_changed(inp)
        elif inp.id == 'use_active':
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
                for item in self.inputs.itemById('def_prep_from').listItems:
                    if item.name == PREP_FILE_LABEL:
                        item.isSelected = True         # picking a file means: use it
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
        elif inp.id == 'ready_stacks':
            self.cfg[ready.KEY] = inp.value
        elif inp.id == 'ready_use_active':
            fold = app.data.activeFolder
            if fold is None:
                _ui().messageBox('Open the folder for the stack files in the Data Panel first.', 'QuickStack')
                return
            self.cfg[ready.FOLDER], self.cfg[ready.FOLDER_NAME] = fold.id, fold.name
            self.inputs.itemById('ready_folder').text = fold.name
        elif inp.id == 'library_backup':
            self.cfg[backup.KEY] = inp.value
        elif inp.id == 'local_jobs':
            self.cfg['local_jobs'] = inp.value
            self.inputs.itemById('local_note').text = self._local_text()
        elif inp.id == 'work_orders':
            self.cfg['work_orders'] = inp.value
        elif inp.id == 'local_browse':
            dlg = _ui().createFolderDialog()
            dlg.title = 'Local jobs folder'
            if dlg.showDialog() == adsk.core.DialogResults.DialogOK:
                self.cfg['local_folder'] = dlg.folder
                self.inputs.itemById('local').text = dlg.folder
                self.inputs.itemById('local_note').text = self._local_text()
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
        self.cfg['job_ending'] = ' '.join(self.inputs.itemById('job_ending').value.split())
        self.cfg.pop(config_file.LOST, None)         # looked at and set again
        shop_line = self._save_shop()
        save_config(self.cfg)
        buttons = self.cfg['defaults']['milling_buttons']
        forget_shop()
        self.cfg = load_config()                       # what's really in use now, for the message
        if buttons != before:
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
                if self.hub_was != (True, self.cfg['hub_library_folder_id']):
                    fusion_hublib.start_again(self.cfg, not self.hub_was[0])
                fusion_hublib.queue_refresh(report=True)
                msgs.append('Library: in Fusion, {} (syncing after this closes …)'.format(
                    self.cfg['hub_library_folder_name']))
            save_config(self.cfg)
        line = self._backup_line()
        if line:
            msgs.append(line)
        if self.cfg.get(ready.KEY) and not ready.on(self.cfg):
            msgs.append('✖ Ready-made stack files: NO FOLDER is chosen, so none are made.' if not self.cfg.get(ready.FOLDER)
                        else 'Ready-made stack files: not used while jobs stay on this computer (never the cloud).')
        if self.cfg.get('local_jobs'):
            if not self.cfg.get('local_folder'):
                msgs.append('✖ Jobs stay on this computer, but NO FOLDER is chosen: jobs won\'t be saved until '
                            'you choose one.')
            else:
                msgs.append('Jobs: on this computer, exported to ' + self.cfg['local_folder'])
                if config_file.synced_by(self.cfg['local_folder']):
                    msgs.append(config_file.synced_warning(self.cfg['local_folder']))
        else:
            msgs.append('Jobs folder: ' + _folder_label(self.cfg))
        if self.cfg.get('work_orders'):
            msgs.append('Work orders: each in its own folder' if self.cfg.get('local_folder') else
                        '✖ Work order folders are on, but NO FOLDER is chosen to put them in.')
        if not (self.cfg.get('hub_library') and self.cfg.get('hub_library_folder_id')):
            msgs.append('Library: on this computer, ' + (self.cfg.get('library_path') or DEFAULT_PATH))
        if shop_line:
            msgs.append(shop_line)
        msgs.append('Prep template: ' + self._prep_text())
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
                            'Build Job start with, whether new toolpaths are generated, and '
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
