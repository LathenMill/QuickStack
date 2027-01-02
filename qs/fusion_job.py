"""New Job and Build Job commands.

Stage 1: pick a STEP -> new Z-up design with the part in a `Part` component -> orient it on the
Orient screen -> stock sized by the machine's rule (StockX/Y/Z, FM_Stock) -> job saved.
"""

import json
import math
import re
import os
import traceback

import adsk.core
import adsk.fusion

from . import orient as om
from . import dovetail as dt
from . import names as nm
from . import jaw_choice as jc
from . import moves, ready
from .library import (Library, is_job_stack, stack_signature, with_shift, saved_shift, only_shifted, op2_wcs, WCS_CHOICES,
                      WCS_LABELS, OP2_OFFSETS, op2_offset, WORK_OFFSETS, op1_offset, offset_label)
from . import defaults as qd
from . import ops as qo
from . import softjaw as sjaw
from . import fusion_pictures, pictures
from .fusion_register import library_path, open_library
from . import trail

NEWJOB_CMD = 'QuickStack_NewJob'
NEWFROM_CMD = 'QuickStack_NewFromJob'
ORIENT_CMD = 'QuickStack_Orient'
ATTR = 'QuickStack'
FOLDER_ATTR = 'save_folder_id'     # the Fusion folder another add-in chose for this job
PART_NAME = 'Part'
STOCK_NAME = 'Stock'
_handlers = []

AXIS_LABELS = {'x': 'Lying along X (across the jaws)', 'z': 'Standing on Z'}
MODE_DOWN = 'Picked face sits down on the jaws'
MODE_UP = 'Picked face points up at the spindle'


def _app():
    return adsk.core.Application.get()


def _ui():
    return _app().userInterface


def _design():
    from .fusion_register import active_design
    return active_design()


def _top_occ(design, comp_name):
    for occ in design.rootComponent.occurrences:
        if occ.component.name == comp_name:
            return occ
    return None


def _vec(v):
    return (v.x, v.y, v.z)


# ================================================================== New Job

SRC_FILE = 'A file on my computer'
PREP_NOT_SET = 'Not set: pick a template'
KEEP_TPL = 'Keep the saved template (not found on this computer)'
NO_STACK = '(no stack)'
BUILD_ONE = 'Build for this job…'
from . import newfrom  # noqa: E402
from .newfrom import PARENT_OPS  # noqa: E402
GRIP_CUT = 'Cut a dovetail (Prep op)'
GRIP_EDGE = 'Flat stock on the dovetail edge'
SRC_OPEN = 'The open design (a copy)'
SRC_HERE = 'The open design (work in it, no copy)'
NOTE_COPY = 'The customer model is copied into a new job; the original is never changed.'
NOTE_HERE = ('Works in this design, no copy: its bodies move into a Part component, then stock, '
             'workholding and setups are added and saved here.')
SRC_PANEL = 'A design in the Data Panel folder (a copy)'
SRC_BY_KEY = {'file': SRC_FILE, 'open': SRC_OPEN, 'here': SRC_HERE, 'panel': SRC_PANEL}  # Settings > Defaults
IMPORT_FILTER = ('CAD files (*.step;*.stp;*.STEP;*.STP;*.iges;*.igs;*.IGES;*.IGS;*.sat;*.SAT;*.smt;*.SMT;'
                 '*.f3d;*.F3D);;All files (*.*)')
# Fusion's add-in API imports these straight from disk (no cloud). Anything else (SolidWorks, Parasolid,
# Inventor, CATIA, NX, Creo...) only opens through Fusion's cloud translator: File > Open it first.
LOCAL_CAD = ('.step', '.stp', '.iges', '.igs', '.sat', '.smt', '.f3d')
ANY_CAD_FILTER = ('CAD files (*.step;*.stp;*.iges;*.igs;*.sat;*.smt;*.f3d;*.x_t;*.x_b;*.sldprt;*.sldasm;'
                  '*.ipt;*.iam;*.catpart;*.catproduct;*.prt;*.asm;*.3dm;*.jt;*.dwg;*.STEP;*.STP;*.IGES;*.IGS;'
                  '*.SAT;*.SMT;*.F3D;*.X_T;*.X_B;*.SLDPRT;*.SLDASM;*.IPT;*.IAM;*.CATPart;*.CATPRODUCT;*.PRT;'
                  '*.ASM;*.3DM;*.JT;*.DWG);;All files (*.*)')


class _NewJobCreated(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cmd = args.command
            i = cmd.commandInputs
            dd = adsk.core.DropDownStyles.TextListDropDownStyle
            src = i.addDropDownCommandInput('source', 'Part from', dd)
            from .fusion_register import load_config
            start = SRC_BY_KEY[qd.get(load_config())['part_from']]
            for lab in (SRC_FILE, SRC_OPEN, SRC_HERE, SRC_PANEL):
                src.listItems.add(lab, lab == start)
            src.tooltip = ('A copy keeps the customer file as it was. "Work in it" turns the open design '
                           'itself into the job: use it for a part you modelled and want to program in '
                           'the same file.')
            i.addStringValueInput('part_name', 'Part name', '').tooltip = (
                'Used for the job\'s file name, and with OP1, OP2 ... as each setup\'s program comment. Starts as the '
                'design\'s own name. For a file on your computer it starts blank: leave it blank to use that file\'s '
                'name.')
            wo_on = add_work_order(i)
            pick = i.addDropDownCommandInput('panel_file', 'Design', dd)
            pick.isVisible = start == SRC_PANEL
            i.addTextBoxCommandInput('note', '', NOTE_HERE if start == SRC_HERE else NOTE_COPY,
                                     6 if start == SRC_HERE else 4, True)
            cmd.setDialogInitialSize(350, 330)
            state = {'files': None, 'filled': ''}
            fill_panel_designs(pick, state, start == SRC_PANEL)
            fill_part_name(i, state)

            class Changed(adsk.core.InputChangedEventHandler):
                def notify(self, a):
                    if a.input.id == 'source':
                        mode = a.input.selectedItem.name
                        panel = a.inputs.itemById('panel_file')
                        panel.isVisible = mode == SRC_PANEL
                        fill_panel_designs(panel, state, mode == SRC_PANEL)
                        note = a.inputs.itemById('note')
                        note.text = NOTE_HERE if mode == SRC_HERE else NOTE_COPY
                        note.numRows = 6 if mode == SRC_HERE else 4
                    if a.input.id in ('source', 'panel_file'):
                        fill_part_name(a.inputs, state)

            class Execute(adsk.core.CommandEventHandler):
                def notify(self, a):
                    inp = a.command.commandInputs
                    sel = inp.itemById('panel_file').selectedItem
                    named = inp.itemById('part_name').value.strip()
                    _new_job(inp.itemById('source').selectedItem.name,
                             (state['files'] or {}).get(sel.name) if sel else None, work_order=typed_work_order(inp),
                             job_name=_new_job_name(named) if named else None)

            hs = [Changed(), Execute()]
            if wo_on:
                hs.append(WorkOrderTyped())
                cmd.validateInputs.add(hs[2])
            cmd.inputChanged.add(hs[0])
            cmd.execute.add(hs[1])
            _handlers.extend(hs)
        except Exception:
            _ui().messageBox(traceback.format_exc(), 'QuickStack')


# The jaw rows under each op's stack: input id ending -> what it picks (see jaw_choice).
JAW_LISTS = (('_jw', 'urn'), ('_jp', 'position'), ('_js', 'seat'), ('_jn', 'count'))
JAW_IDS = tuple(suffix for suffix, _ in JAW_LISTS) + ('_jr',)
JOB_ONLY = '\nStarts as the stack has it. A change here is for this job only: the stack in the library stays as it is.'


def add_op_stack(inputs, key, name, style):
    """A line across the dialog, then the op's stack list with the op's name in its label ("OP 1 stack")."""
    inputs.addSeparatorCommandInput('line_' + key)
    return inputs.addDropDownCommandInput('stack' if key == 'op1' else 'stack_' + key, name + ' stack', style)


def show_op_line(inputs, key, on):
    inp = inputs.itemById('line_' + key)
    if inp is not None:
        inp.isVisible = on


def add_work_order(inputs):
    """The Work order box in New Job and New From Job, when Settings keeps a folder for each one."""
    from . import workorder
    from .fusion_register import load_config
    if workorder.root(load_config()) is None:
        return False
    box = inputs.addStringValueInput('work_order', 'Work order', '')
    box.tooltip = ('The work order number. Build Job\'s first Build makes its folder and saves the job in it. '
                   'A folder that is already there is used as it is.')
    return True


def typed_work_order(inputs):
    box = inputs.itemById('work_order')
    return box.value.strip() if box is not None else None


class WorkOrderTyped(adsk.core.ValidateInputsEventHandler):
    """OK stays grey until the work order number can be a folder name."""
    def notify(self, a):
        from . import workorder
        try:
            a.areInputsValid = workorder.problem(typed_work_order(a.firingEvent.sender.commandInputs)) is None
        except Exception:
            a.areInputsValid = True                   # New Job checks it again


def _panel_designs():
    """[(label, DataFile)] for the Fusion designs in the folder open in the Data Panel."""
    out = []
    try:
        for df in _app().data.activeFolder.dataFiles.asArray():     # asked for once: every ask goes to Autodesk
            if (df.fileExtension or '').lower() == 'f3d':
                out.append((df.name, df))
    except Exception:
        pass
    out.sort(key=lambda x: x[0].lower())
    return out


def fill_panel_designs(pick, state, wanted):
    """List the Data Panel's designs in `pick`, the first time they're wanted. Not before: Fusion has to ask
    Autodesk for them, and most jobs start from the open design."""
    if not wanted or state['files'] is not None:
        return
    files = _panel_designs()
    state['files'] = dict(files)
    for k, (lab, _) in enumerate(files):
        pick.listItems.add(lab, k == 0)
    if not files:
        pick.listItems.add('(no designs in the open Data Panel folder)', True)


def fill_part_name(inputs, state):
    """Put the picked design's name in Part name, unless the user typed something else there."""
    box, mode = inputs.itemById('part_name'), inputs.itemById('source').selectedItem.name
    if box.value.strip() != state['filled']:
        return
    name = ''
    if mode in (SRC_OPEN, SRC_HERE):
        doc = _app().activeDocument
        name = nm.part_name(doc.name) if doc else ''
    elif mode == SRC_PANEL:
        sel = inputs.itemById('panel_file').selectedItem
        name = nm.part_name(sel.name) if sel and sel.name in (state['files'] or {}) else ''
    box.value = state['filled'] = name


def _source_bodies(design):
    """Temporary copies of every visible solid in a design, in its world coordinates."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    root = design.rootComponent
    bodies = [b for b in root.bRepBodies]
    for occ in root.allOccurrences:
        if not occ.isLightBulbOn:
            continue
        bodies.extend(occ.bRepBodies)            # proxies: geometry in the root's frame
    out = []
    for b in bodies:
        try:
            if b.isSolid and b.isVisible:
                out.append((b.name, tbm.copy(b)))
        except Exception:
            pass
    return out


def _new_job(source, panel_file, templates=None, seed=None, job_name=None, part_path=None, attributes=(),
             work_order=None, folder_id=None):
    """seed / job_name / part_path: from New From Job (the parent's settings, the name the user typed,
    and the part file already picked in its dialog) or another add-in (fusion_api). attributes:
    (group, name, text) another add-in keeps on the job; they're there before the job is first saved.
    work_order: its number, when Settings keeps a folder for each one (the first Build makes it: _save).
    folder_id: the Fusion folder that add-in chose for the job, else the jobs folder from Settings. Only
    for jobs that go to the cloud: it never overrides keeping them on this computer (_save).
    True when the job was made and Build Job opened; otherwise the user has been told why not."""
    app, ui = _app(), _ui()
    try:
        lib = open_library()
        if not lib.machines:
            ui.messageBox('Set up a machine first (Machine button).', 'QuickStack')
            return
        trail.start('New Job: ' + source)
        missing = _save_block_missing()
        if missing:
            ui.messageBox(missing, 'QuickStack')
            return
        if work_order:
            from . import workorder
            from .fusion_register import load_config
            try:
                workorder.check(workorder.root(load_config()), work_order)
            except ValueError as ex:
                ui.messageBox('The job was not started.\n\n{}'.format(ex), 'QuickStack')
                return
        if source == SRC_HERE:
            _job_in_place(app, work_order, job_name)
            return
        path, bodies, name = None, None, None
        if source == SRC_FILE:
            if part_path:
                path = part_path
            else:
                dlg = ui.createFileDialog()
                dlg.title = 'QuickStack: part to program'
                dlg.filter = IMPORT_FILTER
                if dlg.showOpen() != adsk.core.DialogResults.DialogOK:
                    return
                path = dlg.filename
            name = job_name or _new_job_name(os.path.splitext(os.path.basename(path))[0])
        elif source == SRC_OPEN:
            design = adsk.fusion.Design.cast(app.activeDocument.products.itemByProductType('DesignProductType'))
            if design is None:
                ui.messageBox('Open the design to program first.', 'QuickStack')
                return
            if design.attributes.itemByName(ATTR, 'job'):
                ui.messageBox('That is already a QuickStack job. Use Build Job on it instead.', 'QuickStack')
                return
            bodies = _source_bodies(design)
            name = job_name or _new_job_name(re.sub(r' v\d+$', '', app.activeDocument.name))   # no version suffix
        else:
            if panel_file is None:
                ui.messageBox('Open the folder with the design in the Data Panel first.', 'QuickStack')
                return
            trail.step('New Job: opening {} to copy it'.format(panel_file.name))
            from .fusion_stack import open_document
            src_doc, ours = open_document(app, panel_file)
            try:
                design = adsk.fusion.Design.cast(src_doc.products.itemByProductType('DesignProductType'))
                bodies = _source_bodies(design)
            finally:
                if ours:               # never close a design the user already had open
                    src_doc.close(False)
            name = job_name or _new_job_name(panel_file.name)
        if bodies is not None and not bodies:
            ui.messageBox('No visible solid bodies found to copy.', 'QuickStack')
            return

        # New jobs are Z-up regardless of the user's default, then the default is restored.
        prefs, old = None, None
        try:
            prefs = app.preferences.generalPreferences
            old = prefs.defaultModelingOrientation
            prefs.defaultModelingOrientation = adsk.core.DefaultModelingOrientations.ZUpModelingOrientation
        except Exception:
            prefs = None
        try:
            try:
                doc = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
            except RuntimeError as ex:
                # Offline (air-gap), Fusion refuses to let an add-in create a design ("status.isOk()
                # && files"). A design the user made with File > New Design still works: use it.
                doc = _empty_open_design(app)
                if doc is None:
                    trail.step('New Job: Fusion would not create a design ({})'.format(ex))
                    ui.messageBox('Fusion won\'t let QuickStack create a new design right now (this '
                                  'happens offline).\n\nDo File > New Design yourself, then run New Job '
                                  'again: it will use that empty design.', 'QuickStack')
                    return
                trail.step('New Job: using the empty design that is open ({})'.format(ex))
                if old is not None and old != adsk.core.DefaultModelingOrientations.ZUpModelingOrientation:
                    ui.messageBox('QuickStack is using the design you created, but your default modeling '
                                  'orientation is not Z up, so this design is Y up and the setups may '
                                  'come out turned.\n\nSet Preferences > General > Design > Default '
                                  'modeling orientation to Z up, then make a new design and run New Job '
                                  'again.', 'QuickStack')
                    return
        finally:
            if prefs is not None and old is not None:
                try:
                    prefs.defaultModelingOrientation = old
                except Exception:
                    pass

        design = adsk.fusion.Design.cast(doc.products.itemByProductType('DesignProductType'))
        _mark_local(design)                          # before the part is in it: what follows can fail
        design.designType = adsk.fusion.DesignTypes.ParametricDesignType
        root = design.rootComponent
        occ = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
        comp = occ.component
        comp.name = PART_NAME
        if path:
            trail.step('New Job: importing ' + path)
            _import_file(app, path, comp)
            design.attributes.add(ATTR, 'source_step', path)
        else:
            trail.step('New Job: copying {} bodies'.format(len(bodies)))
            bf = comp.features.baseFeatures.add()
            bf.startEdit()
            for bname, tb in bodies:
                nb = comp.bRepBodies.add(tb, bf)
                try:
                    nb.name = bname
                except Exception:
                    pass
            bf.finishEdit()
            bf.name = 'Customer model'
        design.attributes.add(ATTR, 'source_name', name or 'QuickStack Job')
        design.attributes.add(ATTR, 'export_fresh', '1')     # gets its own export file name
        if work_order:
            design.attributes.add(ATTR, 'work_order', work_order)
        if seed:
            # New From Job: Orient takes its defaults from the parent; setups get its operations.
            design.attributes.add(ATTR, 'seed', json.dumps(seed))
        if templates:
            from . import fusion_templates
            fusion_templates.save_job_choices(design, templates)
        if folder_id:
            design.attributes.add(ATTR, FOLDER_ATTR, folder_id)
        for group, attr_name, text in attributes:
            design.attributes.add(group, attr_name, text)
        app.activeViewport.fit()
        ui.commandDefinitions.itemById(ORIENT_CMD).execute()
        return True
    except Exception:
        ui.messageBox('New Job failed:\n' + traceback.format_exc(), 'QuickStack')


def _new_job_name(part_name):
    """The part's file name plus what Settings adds to job names."""
    from .fusion_register import load_config
    from .names import job_file_name
    return job_file_name(part_name, load_config().get('job_ending'))


def _job_in_place(app, work_order=None, job_name=None):
    """New Job with no copy: the open design becomes the job. Its visible bodies and top-level
    components move into a new Part component (Orient turns and moves that); hidden bodies,
    sketches and construction geometry stay where they are."""
    ui = app.userInterface
    doc = app.activeDocument
    design = adsk.fusion.Design.cast(doc.products.itemByProductType('DesignProductType')) if doc else None
    if design is None:
        ui.messageBox('Open the design to program first.', 'QuickStack')
        return
    if design.attributes.itemByName(ATTR, 'job') or design.attributes.itemByName(ATTR, 'source_name'):
        ui.messageBox('That is already a QuickStack job. Use Build Job on it instead.', 'QuickStack')
        return
    root = design.rootComponent
    bodies = [b for b in root.bRepBodies if b.isSolid and b.isVisible]
    occs = [o for o in root.occurrences if o.isLightBulbOn]
    if not bodies and not occs:
        ui.messageBox('No visible solid bodies or components found in this design.', 'QuickStack')
        return
    try:
        design.activateRootComponent()
    except Exception:
        pass
    if design.designType != adsk.fusion.DesignTypes.ParametricDesignType:
        design.designType = adsk.fusion.DesignTypes.ParametricDesignType
    was_marked = any(design.attributes.itemByName(ATTR, n) is not None for n in (LOCAL_ATTR, UNSURE_ATTR))
    _mark_local(design)                              # before anything moves: what follows can fail
    trail.step('New Job (in place): moving {} bodies and {} components into {}'.format(
        len(bodies), len(occs), PART_NAME))
    if design.snapshots.hasPendingSnapshot:
        design.snapshots.add()            # components dragged but not captured would jump back
    # A top-level body first gets its own component (as Create Components from Bodies does), which
    # then moves into Part. Moved into Part as a bare body, Fusion loses face / edge picks on it in
    # Orient once the preview moves the part (the pick turns into the whole body), and Build then
    # closes without building.
    loose = []
    for b in bodies:
        try:
            nb = b.createComponent()
            comp = nb.parentComponent if nb is not None else None
            occ = next((o for o in root.occurrences if comp is not None and o.component == comp), None)
            if occ is None:
                raise RuntimeError('no component made')
            try:
                comp.name = nb.name
            except Exception:
                pass
            occs.append(occ)
        except Exception as ex:
            trail.step('New Job (in place): {} kept as a body ({})'.format(b.name, ex))
            loose.append(b)
    part = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    part.component.name = PART_NAME
    stuck = []
    for o in occs:
        try:
            if o.moveToComponent(part) is None:
                stuck.append(o.name)
        except Exception:
            stuck.append(o.name)
    for b in loose:
        try:
            if b.moveToComponent(part) is None:
                stuck.append(b.name)
        except Exception:
            stuck.append(b.name)
    if not any(True for _ in part.component.bRepBodies) and not part.component.occurrences.count:
        part.deleteMe()
        if not was_marked:                           # a mark from an earlier try stays
            _unmark_local(design)
        ui.messageBox('Fusion would not move anything into the Part component, so nothing was '
                      'changed. Use "The open design (a copy)" instead.', 'QuickStack')
        return
    free = _lock_to_part(design, part)
    name = job_name or _new_job_name(re.sub(r' v\d+$', '', doc.name))     # drop Fusion's version suffix
    design.attributes.add(ATTR, 'source_name', name or 'QuickStack Job')
    design.attributes.add(ATTR, 'export_fresh', '1')
    design.attributes.add(ATTR, 'in_place', '1')
    if work_order:
        design.attributes.add(ATTR, 'work_order', work_order)
    if stuck:
        ui.messageBox('These stayed where they were and are not part of the job:\n' + '\n'.join(stuck) +
                      '\n\nMove them into the Part component yourself if they belong to the part.',
                      'QuickStack')
    if free:
        ui.messageBox('These components may not move with the part:\n' + '\n'.join(free) +
                      '\n\nBefore you build the job, right-click each one in the browser and choose '
                      'Ground to Parent.', 'QuickStack')
    app.activeViewport.fit()
    ui.commandDefinitions.itemById(ORIENT_CMD).execute()


PART_LOCK = 'Part Lock'


def _lock_to_part(design, part):
    """Make every component inside Part move with it. One that isn't grounded to its parent (or is
    pinned) stays where it was when Orient joints Part to the stock. Returns the names of any that
    could not be locked.

    Ground to Parent does it, but puts a component back where it was first made: one that was moved
    or jointed into place jumps. Then that's undone and a rigid group holds them all as they are,
    together with an empty component that is grounded to Part."""
    inside, todo = [], list(part.childOccurrences)
    while todo:
        occ = todo.pop(0)
        inside.append(occ)
        todo.extend(occ.childOccurrences)
    free = [o for o in inside if not o.isGroundToParent]
    if not free:
        return []
    names = [o.name for o in free]
    before = [o.transform2.copy() for o in inside]
    try:
        for o in free:
            if o.isGrounded:
                o.isGrounded = False
            o.isGroundToParent = True
        _recompute(design)
        if all(_matrix_close(o.transform2, m) for o, m in zip(inside, before)):
            trail.step('New Job (in place): grounded to Part: ' + ', '.join(names))
            return []
        trail.step('New Job (in place): grounding moved a component, using a rigid group')
    except Exception as ex:
        trail.step('New Job (in place): could not ground to Part ({}), using a rigid group'.format(ex))
    try:
        for o in free:
            if o.isGroundToParent:
                o.isGroundToParent = False
        comp = part.component
        lock = comp.occurrences.addNewComponent(adsk.core.Matrix3D.create())
        lock.component.name = PART_LOCK
        lock.isGroundToParent = True
        group = adsk.core.ObjectCollection.create()
        for o in comp.occurrences:
            group.add(o)
        comp.rigidGroups.add(group, True).name = PART_LOCK
        _recompute(design)
        moved = [o.name for o, m in zip(inside, before) if not _matrix_close(o.transform2, m)]
        trail.step('New Job (in place): rigid group made' + (', moved: ' + ', '.join(moved) if moved else ''))
        return moved
    except Exception:
        trail.step('New Job (in place): rigid group failed\n' + traceback.format_exc())
        return names


def _empty_open_design(app):
    """The active document if it's a new, never-saved, empty design (File > New Design), else None."""
    try:
        doc = app.activeDocument
        if doc is None or doc.isSaved:
            return None
        try:
            if doc.dataFile is not None:          # already a cloud file
                return None
        except Exception:
            pass                                  # never saved: no data file to ask about
        design = adsk.fusion.Design.cast(doc.products.itemByProductType('DesignProductType'))
        root = design.rootComponent if design else None
        if root is None or root.occurrences.count or root.bRepBodies.count or root.sketches.count:
            return None
        if design.attributes.itemByName(ATTR, 'source_name'):
            return None
        return doc
    except Exception:
        return None


def _import_file(app, path, comp):
    im = app.importManager
    ext = os.path.splitext(path)[1].lower()
    makers = {'.step': 'createSTEPImportOptions', '.stp': 'createSTEPImportOptions',
              '.iges': 'createIGESImportOptions', '.igs': 'createIGESImportOptions',
              '.sat': 'createSATImportOptions', '.smt': 'createSMTImportOptions',
              '.f3d': 'createFusionArchiveImportOptions'}
    maker = makers.get(ext)
    if maker is None:
        raise RuntimeError('Unsupported file type: ' + ext)
    im.importToTarget(getattr(im, maker)(path), comp)


# ================================================================== Orient

class OrientController(object):
    _building = False                        # True once Build has measured the part
    _last_o = _last_extents = None           # orientation and part size from the last compute()

    def __init__(self, cmd, adjust=False):
        self.adjust = adjust                 # Adjust Stock: same command without the orientation picks
        self.cmd = cmd
        self.inputs = cmd.commandInputs
        self.design = _design()
        self.part = _top_occ(self.design, PART_NAME) if self.design else None
        self.lib = open_library()
        self.machines = {m['name']: m for m in self.lib.machine_list()}
        self.saved_turn = 0                  # OP 1's Turn (quarter turns) already in the saved orientation
        self.cg = None
        self.um = self.design.unitsManager if self.design else None
        self._manual = set()                 # Fixed size fields the user typed (the rest follow the part)
        self._filled = {}                    # what QuickStack last put in each Fixed size field

    # ---------------------------------------------------------- dialog

    def build(self):
        trail.start('Orient opened')
        i = self.inputs
        if self.part is None:
            i.addTextBoxCommandInput('err', '', 'No "Part" component here. Use New Job to start a job '
                                                'from a STEP file.', 2, True)
            self.cmd.isOKButtonVisible = False
            return False
        if not self.machines:
            i.addTextBoxCommandInput('err', '', 'Set up a machine first (Machine button).', 2, True)
            self.cmd.isOKButtonVisible = False
            return False
        units = self.um.defaultLengthUnits
        dd = adsk.core.DropDownStyles.TextListDropDownStyle
        root_inputs = i
        # The result first: it's what you check after every change.
        go = i.addGroupCommandInput('g_orient', 'OP 1 Orientation')
        i = go.children

        face = i.addSelectionInput('face', 'Face', 'Pick a flat face of the part')
        face.addSelectionFilter('PlanarFaces')
        face.setSelectionLimits(0, 1)
        mode = i.addDropDownCommandInput('mode', 'Face is', dd)
        mode.tooltip = 'Whether the picked face sits down on the jaws or faces up to the spindle.'
        from .fusion_register import load_config
        self.qs_cfg = load_config()
        face_up = qd.get(self.qs_cfg)['face_is'] == qd.FACE_UP      # Settings > Defaults
        mode.listItems.add(MODE_DOWN, not face_up)
        mode.listItems.add(MODE_UP, face_up)
        edge = i.addSelectionInput('xedge', 'X along', 'Pick a straight edge to run along machine X')
        edge.addSelectionFilter('LinearEdges')
        edge.setSelectionLimits(0, 1)

        turn1 = i.addDropDownCommandInput('op1_turn', 'Turn', dd)        # filled below, once the job is read
        turn1.tooltip = ('Spin the part on the jaws (counter-clockwise, seen from the spindle). 90° and 270° '
                         'make the jaws grip its other two sides; 180° turns it end for end.')

        i = root_inputs.addGroupCommandInput('g_hold', 'Stacks and templates').children
        names = sorted(self.machines)
        # A job's own record, or for a job made with New From Job, its parent's settings (defaults
        # only: the job is still built as new).
        last = self.design.attributes.itemByName(ATTR, 'job') or self.design.attributes.itemByName(ATTR, 'seed')
        self.seeded = last is not None and last.name == 'seed'
        self.built = last is not None and last.name == 'job'
        self.saved_o = None
        if last:
            try:
                rows = json.loads(last.value).get('orientation')
                if rows:
                    self.saved_o = om.Orientation(*[tuple(r) for r in rows])
            except (ValueError, TypeError):
                pass
        go.isExpanded = True
        last_machine = None
        self.last_rec = {}
        if last:
            try:
                self.last_rec = json.loads(last.value)
                if self.built:                          # with the parameters as they are now
                    from . import fusion_move
                    self.last_rec = fusion_move.records(self.design)[0] or self.last_rec
                last_machine = self.last_rec.get('machine_name')
                # By id first: a machine renamed in Library is still the one.
                by_id = next((n for n in names if self.machines[n].get('id') == self.last_rec.get('machine')),
                             None)
                last_machine = by_id or last_machine
            except (ValueError, AttributeError):
                pass
            if self.seeded:
                trail.step('Orient: defaults from the parent job: ' + ', '.join(
                    '{}={}'.format(k, self.last_rec.get(k)) for k in
                    ('machine_name', 'stack_name', 'stack_prep', 'stack_op2', 'op_count', 'op1_grip', 'dv_pct',
                     'ops')))
        if self.saved_o is not None:
            self.saved_turn = qo.quarter_turns(self.last_rec.get('op1_turn'))
        for q in range(4):
            turn1.listItems.add(qo.turn_label(q), q == self.saved_turn)
        if last_machine not in names:                          # a new job: the default OP 1 stack's machine
            last_machine = qd.start_machine({m['id']: n for n, m in self.machines.items()}, self.lib.stacks,
                                            self.qs_cfg) or names[0]
        md = i.addDropDownCommandInput('machine', 'Machine', dd)
        for n in names:
            md.listItems.add(n, n == last_machine)
        md.tooltip = 'Only needed without an OP 1 stack: a stack already has its machine.'
        # How many setups: a new job starts with the Settings default; each op past OP 1 gets its own fields below.
        oc = i.addDropDownCommandInput('op_count', 'Setups', dd)
        start_ops = qo.start_count(self.last_rec, self.built, qd.get(self.qs_cfg)['setups'])
        for n in range(1, qo.MAX_OPS + 1):
            oc.listItems.add(str(n), n == start_ops)
        oc.tooltip = ('How many setups this job has: OP 1, OP 2, OP 3 ...\n'
                      'Each op after OP 1 holds the part on the side you pick, with its own stack, WCS '
                      'and work offset.\n'
                      'Lowering it never deletes a setup that already exists: delete it yourself if you '
                      'don\'t need it.')
        self.last_stack = None
        self.last_stack_id = None
        if last:
            try:
                self.last_stack = json.loads(last.value).get('stack_name')
            except ValueError:
                pass
        # The job's own stack, None if it was built without one, else Settings > Defaults.
        self.last_stack_id = qd.stack_start('op1', self.last_rec, self.built, self.qs_cfg)
        # In setup order: Prep, OP 1, OP 2.
        self.saved_extra = {}
        if last:
            try:
                j = json.loads(last.value)
                self.saved_extra = dict({'prep': j.get('stack_prep')},
                                        **{k: j.get('stack_' + k) for k in qo.all_later_keys()})
            except ValueError:
                pass
        self.saved_extra['op2'] = qd.stack_start('op2', self.last_rec, self.built, self.qs_cfg)
        from . import fusion_templates as ft
        from .fusion_register import load_config
        self.tpls = dict(ft.list_templates())                 # label -> url
        choices = ft.job_choices(self.design)
        want = {k: qd.template_start(k, choices, self.last_rec, self.built, self.qs_cfg)
                for k in ['op1', 'softjaw'] + qo.all_later_keys()}
        prep_file = load_config().get('prep_template')
        want['prep'] = qd.prep_start(choices, self.qs_cfg)
        self._tpl_want = want

        def tpl_dd(key, label):
            d = i.addDropDownCommandInput('tpl_' + key, label, dd)
            # A template this computer can't see (another PC's library, offline) is kept, not cleared.
            missing = bool(want.get(key)) and want.get(key) != ft.PARENT and want.get(key) not in self.tpls.values()
            # New From Job: the parent's own operations go in this setup (they win over a template).
            parent = bool(want.get(key) == ft.PARENT or
                          (self.seeded and (self.last_rec.get('ops') or {}).get(key)))
            if parent:
                d.listItems.add(PARENT_OPS, True)
            d.listItems.add(ft.NONE, not parent and not want.get(key))
            if missing:
                d.listItems.add(KEEP_TPL, not parent)
            for lab, url in sorted(self.tpls.items(), key=lambda kv: kv[0].lower()):
                d.listItems.add(lab, not parent and url == want.get(key))
            d.tooltip = 'Toolpath template (the ops) applied when QuickStack first creates this setup. ' \
                        'Existing setups are not changed.'
            return d

        def shift_inputs(k, label):
            own = self.last_rec if self.built else {}    # a position for this part: not another job's
            was = saved_shift(own, k)
            ab = i.addBoolValueInput(k + '_adj', 'Adjust position', True, '', was is not None)
            ab.tooltip = ('Move what {} holds away from its usual place on the stack, for this job only.\n'
                          'X, Y and Z are the machine\'s, as you stand at it. The plate, vise and a zero on the '
                          'plate stay where they are on the machine.'.format(label))
            for n_, ax_ in enumerate('XYZ'):
                v = i.addValueInput(k + '_s' + ax_.lower(), 'Shift ' + ax_, units,
                                    adsk.core.ValueInput.createByReal(was[n_] if was else 0.0))
                v.tooltip = {'X': 'Plus is toward machine X+, minus toward X-.',
                             'Y': 'Plus is toward machine Y+, minus toward Y-.',
                             'Z': 'Plus is up (spacers or parallels under it), minus is down (a bar pushed '
                                  'into a collet).'}[ax_]

        def build_inputs(k):
            """The picks under Build for this job: a machine, then what fits on it."""
            i.addDropDownCommandInput(k + '_mc', 'Machine', dd).tooltip = \
                'The machine this op runs on. It sets the plate, zero and work offset.' + JOB_ONLY
            i.addDropDownCommandInput(k + '_fx', 'Fixture', dd).tooltip = (
                'The vise, chuck or fixture, in the middle of that machine\'s plate. Only the ones that fit the '
                'plate are listed.' + JOB_ONLY)

        def jaw_inputs(k, what):
            """How this job uses the stack's jaws. Which rows show: _jaw_rows."""
            i.addDropDownCommandInput(k + '_jw', 'Jaws', dd).tooltip = \
                'Which jaws to use in {}, from the ones registered for this vise or chuck.{}'.format(what, JOB_ONLY)
            i.addDropDownCommandInput(k + '_jp', 'Jaw position', dd).tooltip = \
                'Which mounting position the jaws are in.' + JOB_ONLY
            i.addBoolValueInput(k + '_jr', 'Reversed jaws', True, '', False).tooltip = \
                'The jaws turned end for end.' + JOB_ONLY
            i.addDropDownCommandInput(k + '_js', 'Rests on', dd).tooltip = \
                'What {} sits on in the jaws.{}'.format('the block' if k in ('prep', 'op1') else 'the part', JOB_ONLY)
            i.addDropDownCommandInput(k + '_jn', 'Number of jaws', dd).tooltip = \
                'How many jaws the chuck runs.' + JOB_ONLY

        add_op_stack(i, 'prep', 'Prep', dd).tooltip = 'Prep stack (holds the raw block)'
        build_inputs('prep')
        fusion_pictures.add_input(i, 'pic_prep')
        jaw_inputs('prep', 'Prep')
        prep_ops = self.seeded and (self.last_rec.get('ops') or {}).get('prep')
        pt = i.addDropDownCommandInput('tpl_prep', 'Template', dd)
        self._prep_items = {}
        now = ft.PARENT if prep_ops else want['prep']
        items = [(ft.PARENT, PARENT_OPS)] if prep_ops or now == ft.PARENT else []
        items.append((qd.PREP_NONE, ft.NONE))
        if prep_file or now == qd.PREP_FILE:
            items.append((qd.PREP_FILE, 'File: ' + os.path.basename(prep_file) if prep_file else PREP_NOT_SET))
        items += sorted(((url, lab) for lab, url in self.tpls.items()), key=lambda t: t[1].lower())
        if now not in [k for k, _ in items]:
            items.append((now, KEEP_TPL))
        for k, lab in items:
            self._prep_items[lab] = k
            pt.listItems.add(lab, k == now)
        pt.tooltip = ('Toolpath template that cuts the dovetail, from your template library or the file set in '
                      'Settings. Its operations are resized to this dovetail. It\'s added when QuickStack first '
                      'fills Prep; operations already there are kept.')
        shift_inputs('prep', 'Prep')
        add_op_stack(i, 'op1', 'OP 1', dd).tooltip = (
            'OP 1 stack. It also sets the machine: its stock sizes, zero and work offset.\n'
            'Build for this job: pick a machine and a fixture instead.')
        build_inputs('op1')
        fusion_pictures.add_input(i, 'pic_op1')
        jaw_inputs('op1', 'OP 1')
        tpl_dd('op1', 'Template')
        o1 = i.addDropDownCommandInput('op1_offset', 'Offset', dd)
        op1_off = qd.op1_offset_start(self.last_rec, self.built, self._machine())
        for on, label in WORK_OFFSETS:
            o1.listItems.add(label, on == op1_off)
        o1.tooltip = ('Work offset for the OP 1 setup (its WCS Offset). A new job starts with the machine\'s.\n'
                      'Set when the setup is made, and again whenever you change it here (until then one you set by '
                      'hand in the setup is kept).')
        # Dovetail jaws can also hold plain flat stock: sitting on the step at the bottom of the jaw's
        # dovetail, gripped by the lip edge (no dovetail cut, no Prep). Remembered per job.
        og = i.addDropDownCommandInput('op1grip', 'Grip', dd)
        og.listItems.add(GRIP_CUT, self._saved_op1_grip() != 'edge')
        og.listItems.add(GRIP_EDGE, self._saved_op1_grip() == 'edge')
        og.tooltip = ('Cut a dovetail: the Prep op cuts it and the jaws hold the dovetail.\n'
                      'Flat stock on the dovetail edge: the stock sits on the step at the bottom of the '
                      'jaws\' dovetail and the lip edge grips its sides. No dovetail, no Prep.')
        # Right under Grip: it's OP 1's dovetail.
        try:
            dv_start = int(self.last_rec.get('dv_pct') or 75)
        except (TypeError, ValueError):
            dv_start = 75
        dv = i.addIntegerSpinnerCommandInput('dvpct', 'DT %', 50, 100, 1, min(100, max(50, dv_start)))
        dv.tooltip = ('Dovetail width as a % of the stock. 5th Axis recommends at least 75%. Flats are kept '
                      'at .250" minimum.')
        shift_inputs('op1', 'OP 1')
        for n in range(2, qo.MAX_OPS + 1):
            k = qo.key(n)
            add_op_stack(i, k, qo.name(n), dd).tooltip = \
                '{} stack (holds the part on the side picked below)'.format(qo.name(n))
            build_inputs(k)
            fusion_pictures.add_input(i, 'pic_' + k)
            jaw_inputs(k, qo.name(n))
            tpl_dd(k, 'Template')
            if n == 2:
                tpl_dd('softjaw', 'Jaw cut').tooltip = (
                    'Toolpath template for cutting the soft jaws themselves, not the part. Used in the '
                    'OP2 Softjaws setup, once Soft Jaws has cut the pocket.\n'
                    'The Template above is for machining the part in OP 2. An existing setup is not changed.')
            start = sjaw.start_gap(self.last_rec, k, self.built)
            jg = i.addValueInput(k + '_gap', 'Jaw gap', units, adsk.core.ValueInput.createByReal(start or 0.0))
            jg.tooltip = ('How far apart the soft jaws sit in {} when the pocket is cut.\n'
                          'QuickStack starts it at about half the part\'s size across the jaws, inside what the '
                          'vise opens to in this jaw position, and it follows the part. Type your own to keep '
                          'it; type 0 to go back.\n'
                          'It must be smaller than the part, so there is jaw left to cut into.'.format(qo.name(n)))
            if start:
                self._manual.add(k + '_gap')
            pd = i.addDropDownCommandInput(k + '_pose', 'Sits on', dd)
            saved_pose = qo.pose(self.last_rec.get(k + '_pose'))
            for pk, label in qo.POSES:
                pd.listItems.add(label, pk == saved_pose)
            pd.tooltip = ('Which side of the part sits down on the jaws in {}, named as the part sits in '
                          'OP 1 (front = toward you).\n'
                          'OP 1 top down is the usual flip. Face I pick: click the flat face it sits on '
                          '(angled faces too).'.format(qo.name(n)))
            fs = i.addSelectionInput(k + '_face', 'Face', 'Pick the flat face of the part that sits on the jaws')
            fs.addSelectionFilter('PlanarFaces')
            fs.setSelectionLimits(0, 1)
            fs.tooltip = ('The flat face of the part that sits down on the jaws in {}.\n'
                          'A face already picked for OP 1 can\'t be picked again here: for that one use '
                          'OP 1 top down or OP 1 bottom down.'.format(qo.name(n)))
            xs = i.addSelectionInput(k + '_xedge', 'X along', 'Pick a straight edge to run along the jaws')
            xs.addSelectionFilter('LinearEdges')
            xs.setSelectionLimits(0, 1)
            xs.tooltip = ('Optional: a straight edge of the part that should run along the jaws (machine X) '
                          'in {}. Leave it empty for the usual way round.\n'
                          'Then use Turn if the part faces the wrong way. An edge already picked for OP 1 '
                          'can\'t be picked again here.'.format(qo.name(n)))
            kx = i.addBoolValueInput(k + '_xkeep', 'Last X along', True, '', True)
            kx.tooltip = ('Uses the X along edge saved with the job. Untick it to go back to the usual way '
                          'round, or pick a new edge above.')
            tn = i.addDropDownCommandInput(k + '_turn', 'Turn', dd)
            saved_turn = qo.quarter_turns(self.last_rec.get(k + '_turn'))
            for q in range(4):
                tn.listItems.add(qo.turn_label(q), q == saved_turn)
            tn.tooltip = ('Spin the part on the jaws (counter-clockwise, seen from the spindle). 90° and 270° '
                          'make the jaws grip its other two sides; 180° turns it end for end.')
            own = self.last_rec if self.built else {}    # sizes on this part: not another job's
            gw = i.addValueInput(k + '_grip', 'Jaws close on', units,
                                 adsk.core.ValueInput.createByReal(own.get(k + '_grip') or 0.0))
            gw.tooltip = ('Width of the part where the jaws touch it in {}. 0 uses the part\'s full width.\n'
                          'Type it in when the jaws hold a narrower section.'.format(qo.name(n)))
            shift_inputs(k, qo.name(n))
            wd = i.addDropDownCommandInput(k + '_wcs', 'WCS', dd)
            saved_wcs = qd.op_start(n, 'wcs', self.last_rec, self.built, self.qs_cfg)
            for wk in WCS_CHOICES:
                wd.listItems.add(WCS_LABELS[wk], wk == saved_wcs)
            wd.tooltip = ('Where the {0} setup puts X0 Y0 Z0.\n'
                          'Zero Point Top Center: the top center of the zero-point plate the {0} stack sits on (its '
                          'FM_WCS).\n'
                          'Table Top Center: where that plate sits on the machine, so its bottom center (its '
                          'FM_PlateMount). Both need a {0} stack; without one Model Top Center is used.\n'
                          'Model Top Center: the center of the part\'s side that faces the spindle in {0} '
                          '(after the usual flip, OP 1\'s bottom).\n'
                          'Model Bottom Center: the center of the part\'s side that sits down in {0} '
                          '(after the usual flip, OP 1\'s top).\n'
                          'It starts at the default set on the machine its stack is on (Machine).\n'
                          'Set when the {0} setup is made, and again whenever you change it here (until then a '
                          'WCS you set by hand in the setup is kept).'.format(qo.name(n)))
            od = i.addDropDownCommandInput(k + '_offset', 'Offset', dd)
            saved_off = qd.later_offset_start(n, self.last_rec, self.built, self.qs_cfg, op1_off)
            for on, label in OP2_OFFSETS:
                od.listItems.add(label, on == saved_off)
            od.tooltip = ('Work offset for the {} setup (its WCS Offset). It starts above OP 1\'s, or above '
                          'the OP 1 offset of the machine this op\'s stack is on.\n'
                          'Set when the setup is made, and again whenever you change it here.'.format(qo.name(n)))
        self._load_stacks()
        self._load_extra_stacks()
        self._own_wcs = {qo.key(n) for n in range(2, qo.MAX_OPS + 1)
                         if qd.wcs_is_the_jobs(n, self.last_rec, self.built)}
        self._follow_wcs()
        self._tpl_visibility()

        i = root_inputs
        gs = i.addGroupCommandInput('g_stock', 'Stock')
        gs.isExpanded = True
        g = gs.children
        sm = g.addDropDownCommandInput('stock_mode', 'Mode', dd)
        start_mode = qd.start_value('stock_mode', None, self.built, self.qs_cfg)  # a job's own: _load_job_stock
        for key, label in om.MODE_LABELS:
            sm.listItems.add(label, key == start_mode)
        ax = g.addDropDownCommandInput('cyl_axis', 'Axis', dd)
        for key in (om.AXIS_Z, om.AXIS_X):
            ax.listItems.add(AXIS_LABELS[key], key == om.AXIS_Z)
        V = lambda key, label: g.addValueInput(key, label, units, adsk.core.ValueInput.createByReal(0.0))
        V('fx', 'Stock X'); V('fy', 'Stock Y'); V('fz', 'Stock Z')
        V('cdia', 'Diameter'); V('clen', 'Length')
        V('xy', 'Per side'); V('radial', 'Radial'); V('ends', 'Each end')
        V('top', 'Top'); V('bottom', 'Bottom'); V('round', 'Round to')
        g.itemById('xy').tooltip = 'Stock added on each side in X and Y'
        g.itemById('radial').tooltip = 'Stock added around a bar'
        g.itemById('round').tooltip = ('Round the stock size up to this step. Fixed size starts at the part\'s '
                                       'size rounded up to this step; type your own sizes over it (0 starts '
                                       'again from the part).')
        sol = g.addSelectionInput('stock_solid', 'Body',
                                  'The stock body (its own component, not inside Part)')
        sol.addSelectionFilter('SolidBodies')
        sol.setSelectionLimits(0, 1)
        # Result at the bottom. Problems also show in a line just above it.
        stl = root_inputs.addTextBoxCommandInput('status', '', '', 2, True)
        stl.isVisible = False
        gr = root_inputs.addGroupCommandInput('g_result', 'Result')
        gr.isExpanded = True
        gr.children.addTextBoxCommandInput('readout', '', '', 6, True)
        try:
            self.cmd.okButtonText = 'Build'
        except Exception:
            pass
        self.cmd.setDialogInitialSize(490, 720)
        trail.step('dialog: loading machine rule and saved stock')
        self._load_rule()
        self._load_job_stock(last)
        self._stock_visibility()
        self._dv_visibility()
        if self.adjust:
            if self.saved_o is None:
                i.addTextBoxCommandInput('err2', '', 'This part hasn\'t been oriented yet. Use Build Job first.',
                                         2, True)
                self.cmd.isOKButtonVisible = False
            for key in ('face', 'mode', 'xedge', 'op1_turn', 'g_orient'):
                i.itemById(key).isVisible = False
        trail.step('dialog built')
        return True

    # ---------------------------------------------------------- stock mode

    def _mode(self):
        name = self.inputs.itemById('stock_mode').selectedItem.name
        return next(k for k, label in om.MODE_LABELS if label == name)

    def _axis(self):
        name = self.inputs.itemById('cyl_axis').selectedItem.name
        return next(k for k, label in AXIS_LABELS.items() if label == name)

    def _stock_visibility(self):
        i, mode = self.inputs, self._mode()
        cyl = mode in (om.MODE_REL_CYL, om.MODE_FIX_CYL)
        show = {
            'cyl_axis': cyl,
            'fx': mode == om.MODE_FIX_BOX, 'fy': mode == om.MODE_FIX_BOX, 'fz': mode == om.MODE_FIX_BOX,
            'cdia': mode == om.MODE_FIX_CYL, 'clen': mode == om.MODE_FIX_CYL,
            'xy': mode == om.MODE_REL_BOX,
            'radial': mode == om.MODE_REL_CYL,
            'ends': mode == om.MODE_REL_CYL and self._axis() == om.AXIS_X,
            'top': mode in (om.MODE_REL_BOX, om.MODE_FIX_BOX) or (cyl and self._axis() == om.AXIS_Z),
            'bottom': mode == om.MODE_REL_BOX or (mode == om.MODE_REL_CYL and self._axis() == om.AXIS_Z),
            'round': mode != om.MODE_SOLID,
            'stock_solid': mode == om.MODE_SOLID,
        }
        for key, vis in show.items():
            i.itemById(key).isVisible = vis

    def _load_job_stock(self, last):
        """Re-orienting a job: start from the stock mode and sizes it was built with."""
        if not last:
            return
        try:
            spec = json.loads(last.value).get('stock_spec') or {}
        except ValueError:
            return
        i = self.inputs
        label = dict(om.MODE_LABELS).get(spec.get('mode'))
        if label:
            for k in range(i.itemById('stock_mode').listItems.count):
                item = i.itemById('stock_mode').listItems.item(k)
                item.isSelected = item.name == label
        # Every job saves an axis; it was only the user's pick if the stock was a cylinder.
        if spec.get('axis') in AXIS_LABELS and spec.get('mode') in (om.MODE_REL_CYL, om.MODE_FIX_CYL):
            for k in range(i.itemById('cyl_axis').listItems.count):
                item = i.itemById('cyl_axis').listItems.item(k)
                item.isSelected = item.name == AXIS_LABELS[spec['axis']]
        for key, val in (spec.get('values') or {}).items():
            if i.itemById(key) is not None:
                i.itemById(key).value = val
                if val and key in om.FIXED_KEYS.get(spec.get('mode'), ()):
                    self._manual.add(key)       # the sizes the job was built with stay put
        if spec.get('solid_token'):
            try:   # the original body is hidden after the first build, so pick it for the user
                found = self.design.findEntityByToken(spec['solid_token'])
                if found:
                    i.itemById('stock_solid').addSelection(found[0])
            except Exception:
                pass

    def _stock_spec(self):
        i = self.inputs
        keys = ('fx', 'fy', 'fz', 'cdia', 'clen', 'xy', 'radial', 'ends', 'top', 'bottom', 'round')
        spec = {'mode': self._mode(), 'axis': self._axis(),
                'values': {k: i.itemById(k).value for k in keys}}
        solid = self._solid()
        if solid is not None:
            try:
                spec['solid_token'] = solid.entityToken
            except Exception:
                pass
        return spec

    def _solid(self):
        sel = self.inputs.itemById('stock_solid')
        return adsk.fusion.BRepBody.cast(sel.selection(0).entity) if sel.selectionCount else None

    def _jaw_grip(self):
        """Grip dict of the selected stack's jaws (flat if no stack / no jaws)."""
        st = self._stack()
        fx = nm.fixture_grip(self.lib.item(st.get('fixture'))) if st else None
        if fx:
            return fx                                  # a dovetail fixture: no jaws
        jaw = self.lib.item(st['jaws']['urn']) if st and st.get('jaws') else None
        return nm.grip_of(jaw)

    def _edge_grip(self):
        """Dovetail jaws holding flat stock on their dovetail edge (this job's choice)."""
        og = self.inputs.itemById('op1grip') if self.inputs else None
        return og is not None and og.selectedItem is not None and og.selectedItem.name == GRIP_EDGE

    def _grip(self):
        """How OP 1 grips this job. Dovetail jaws on the edge: plain flat stock sits on the step at
        the bottom of the jaws' dovetail pocket (one dovetail depth below the lip edge, where a
        dovetailed block's bottom would be) and the lip edge grips its sides, so the jaws close on
        the full stock width. No dovetail is cut and there is no Prep."""
        g = self._jaw_grip()
        if g['type'] == nm.GRIP_DOVETAIL and self._edge_grip():
            # Measured on the jaw in Register (defaults: the dovetail depth, a sharp lip).
            return {'type': nm.GRIP_FLAT, 'edge_of': 'dovetail',
                    'depth_cm': g.get('edge_floor_cm', g['depth_cm']),
                    'inset_cm': g.get('edge_inset_cm', 0.0)}
        return g

    def _grip_width(self, plan, dv):
        """Distance between the jaws' grip points (FM_Grip). Dovetail: the dovetail width. Flat
        stock on the dovetail edge: the stock width less the lip set-back on each side, so the lip
        tips (not the sharp corner FM_Grip marks) touch the stock. Otherwise the stock width."""
        if dv:
            return dv.width
        return plan.size[1] - 2.0 * self._grip().get('inset_cm', 0.0)

    def _saved_op1_grip(self):
        for name in ('job', 'seed'):
            try:
                return json.loads(self.design.attributes.itemByName(ATTR, name).value).get('op1_grip')
            except Exception:
                continue
        return None

    def _dv_visibility(self):
        og = self.inputs.itemById('op1grip')
        if og is not None:
            og.isVisible = self._jaw_grip()['type'] == nm.GRIP_DOVETAIL
        kind = self._grip()['type']
        self.inputs.itemById('dvpct').isVisible = kind == nm.GRIP_DOVETAIL
        dove = kind in (nm.GRIP_DOVETAIL, nm.GRIP_FIXTURE)
        sp = self.inputs.itemById('stack_prep')
        if sp is not None:
            sp.isVisible = dove
            show_op_line(self.inputs, 'prep', dove)
        tp = self.inputs.itemById('tpl_prep')
        if tp is not None:
            tp.isVisible = kind == nm.GRIP_DOVETAIL    # that template is for dovetail vise jaws
        self._shift_visibility()
        self._pictures()

    def _shift_visibility(self):
        """The jaw rows, and Adjust position, under each op that has a stack; its X, Y and Z while it's ticked. No Z on a
        dovetail fixture in OP 1: the block sits on the fixture's top."""
        i = self.inputs
        later = [k for _, k in self._later()]
        for k in ['prep', 'op1'] + qo.all_later_keys():
            on = k == 'op1' or (i.itemById('stack_prep').isVisible if k == 'prep' else k in later)
            self._build_rows(k, on)
            self._jaw_rows(k, on)
            box = i.itemById(k + '_adj')
            if box is None:
                continue
            if k == 'op1':
                on = self._stack() is not None
            elif k == 'prep':
                on = i.itemById('stack_prep').isVisible and self._extra_stack(k) is not None
            else:
                on = k in later and self._extra_stack(k) is not None
            box.isVisible = on
            for ax in 'xyz':
                i.itemById(k + '_s' + ax).isVisible = on and box.value and not (
                    ax == 'z' and k == 'op1' and self._grip()['type'] == nm.GRIP_FIXTURE)

    def _op_shift(self, key):
        """(x, y, z) in cm from the op's Adjust position, or None."""
        box = self.inputs.itemById(key + '_adj')
        if box is None or not box.isVisible or not box.value:
            return None
        v = tuple(self.inputs.itemById(key + '_s' + ax).value for ax in 'xyz')
        if key == 'op1' and self._grip()['type'] == nm.GRIP_FIXTURE:
            v = (v[0], v[1], 0.0)
        return v if any(abs(x) > 1e-9 for x in v) else None

    def _shift_text(self, shift):
        return ', '.join('{} {}'.format(a, self._fmt(v)) for a, v in zip('XYZ', shift) if abs(v) > 1e-9)

    def _across_note(self, label, res):
        """A line for the message when a shift takes the part off the middle of hard jaws."""
        off = (res or {}).get('across') if isinstance(res, dict) else None
        return '⚠ {}: the shift moves it {} across the jaws, so they no longer meet it on both sides.'.format(
            label, self._fmt(off)) if off and off > 1e-4 else ''

    def _pictures(self):
        """Each stack's picture under its list, while that list is showing and the stack has one
        (Show in 3D or Library > Picture from this view makes it)."""
        i = self.inputs
        for key, list_id in [('prep', 'stack_prep'), ('op1', 'stack')] + \
                [(k, 'stack_' + k) for k in qo.all_later_keys()]:
            dd, img = i.itemById(list_id), i.itemById('pic_' + key)
            if img is None:
                continue
            st = None
            if dd is not None and dd.isVisible:
                try:
                    st = self._stack() if key == 'op1' else self._extra_stack(key)
                except Exception:
                    st = None
            fusion_pictures.show(img, pictures.find(self.lib.path, st) if st else None, pictures.BOX_ORIENT)

    def _op_count(self):
        inp = self.inputs.itemById('op_count')
        item = inp.selectedItem if inp else None
        return qo.clamp_count(item.name if item else None)

    def _later(self):
        """OP 2 .. OP n, as set by Setups: [(n, key)]."""
        return [(n, qo.key(n)) for n in range(2, self._op_count() + 1)]

    def _op_wcs(self, key):
        inp = self.inputs.itemById(key + '_wcs')
        item = inp.selectedItem if inp else None
        return op2_wcs(next((k for k, lab in WCS_LABELS.items() if item is not None and lab == item.name), None))

    def _op1_offset(self):
        item = self.inputs.itemById('op1_offset').selectedItem
        return op1_offset(next((n for n, label in WORK_OFFSETS if item is not None and label == item.name), None))

    def _follow_offsets(self, machine_changed=False, picked=None):
        """New job: OP 1's offset follows the machine, and later ops stay above it (or above the OP 1
        offset of the machine their own stack is on), except where the user picked one or it came with
        the job. Built job: only an op it doesn't have yet, when its stack is picked (picked: its key)."""
        rec = self.last_rec
        if self.built:
            if picked not in qo.all_later_keys() or not qd.op_not_built(qo.number(picked), rec):
                return
            rec = {k: v for k, v in rec.items() if k != picked + '_offset'}

        def put(iid, n):
            if iid in self._manual or rec.get(iid) is not None:
                return
            self._filled[iid] = n
            for item in self.inputs.itemById(iid).listItems:
                if item.name == offset_label(n) and not item.isSelected:
                    item.isSelected = True
        if machine_changed:
            put('op1_offset', qd.op1_offset_start(self.last_rec, self.built, self._machine()))
        for n in ([qo.number(picked)] if self.built else range(2, qo.MAX_OPS + 1)):
            st = self._extra_stack(qo.key(n)) or {}
            base = qd.later_base(self._op1_offset(), self._machine(), self.lib.machines.get(st.get('machine')))
            put(qo.key(n) + '_offset', qd.later_offset_start(n, rec, False, self.qs_cfg, base))

    def _op_offset(self, key):
        inp = self.inputs.itemById(key + '_offset')
        item = inp.selectedItem if inp else None
        return op2_offset(next((n for n, label in OP2_OFFSETS if item is not None and label == item.name),
                               qo.default_offset(qo.number(key))))

    def _op_pose(self, key):
        inp = self.inputs.itemById(key + '_pose')
        item = inp.selectedItem if inp else None
        return qo.pose_from_label(item.name if item else None)

    _OP_PICKS = {'face': ('_face', '_face_n'), 'edge': ('_xedge', '_x_dir')}   # kind: input, saved key

    def _saved_x_dir(self, key):
        """OP n's X along direction saved with the job (not a New From Job seed's: that was another
        part's), or None."""
        if getattr(self, 'seeded', False):
            return None
        saved = (self.last_rec or {}).get(key + '_x_dir')
        return tuple(saved) if saved else None

    def _op_pick(self, key, kind):
        """Part-space direction of OP n's picked face normal (kind 'face', Sits on = Face I pick) or
        X along edge ('edge'), or None. A pick in the box wins; else the one picked earlier in this
        dialog (Fusion can let go of a pick; clearing the box or clicking Last X along forgets it);
        else the one saved with the job: a face always (Face I pick needs one), an X along while its
        Last X along box is ticked. (Saved picks aren't put
        back in their boxes: Fusion copies them into OP 1's empty boxes, see CLAUDE.md.) During
        Build, the picks read when it started: once the part is jointed and stacks are placed,
        reading a pick again gives a wrong direction (OP 2 then sat on a corner of the part)."""
        frozen = getattr(self, '_picks_frozen', None)
        if frozen is not None:
            return frozen.get((key, kind))
        suffix, saved_key = self._OP_PICKS[kind]
        cache = self.__dict__.setdefault('_op_picks', {})
        sel = self.inputs.itemById(key + suffix)
        if sel is not None and sel.selectionCount:
            v = self._pick_vector(sel.selection(0), kind, self._to_part_space())
            if v is not None:
                cache[(key, kind)] = v
                return v
        if (key, kind) in cache:
            return cache[(key, kind)]
        if kind == 'edge':
            keep = self.inputs.itemById(key + '_xkeep')
            return self._saved_x_dir(key) if keep is not None and keep.value else None
        saved = None if getattr(self, 'seeded', False) else (self.last_rec or {}).get(key + saved_key)
        return tuple(saved) if saved else None

    def _op_face_normal(self, key):
        return self._op_pick(key, 'face')

    def _op_x_dir(self, key):
        return self._op_pick(key, 'edge')

    def _op_axes(self, key, o):
        """(down, x, y, z) for OP n in OP 1 stock axes, or ValueError: the side that sits down (its
        outward normal) and the held axes from Sits on, X along and Turn."""
        pose = self._op_pose(key)
        if pose == qo.POSE_FACE:
            n = self._op_face_normal(key)
            if n is None:
                raise ValueError('pick the face the part sits on (Face, under Sits on)')
            down = o.apply(n)
        else:
            down = qo._DOWN[pose]
        xd = self._op_x_dir(key)
        try:
            ax, ay, az = qo.face_axes(down, qo.TURNS[self._op_turn(key)], o.apply(xd) if xd is not None else None)
        except ValueError as ex:
            raise ValueError('{}; pick an edge that lies across'.format(ex))
        return down, ax, ay, az

    def _op_problems(self, o):
        """'OP n: what to fix' for each op whose face or X along can't be used."""
        out = []
        for k in ['op1'] + [k_ for _, k_ in self._later()]:
            own = self._library_stack(k)
            if own is None and self._stack_item(k) == BUILD_ONE:
                out.append('{}: no registered vise, chuck or fixture fits that machine\'s plate.'.format(
                    qo.name(qo.number(k))))
            if self._jaw_change(k, own):               # the library checked the stack's own jaws, not these
                out.extend('{}: {}'.format(qo.name(qo.number(k)), p) for p in self.lib.check_stack(self._extra_stack(k)))
        for n, k in self._later():
            try:
                self._op_axes(k, o)
            except ValueError as ex:
                out.append('{}: {}.'.format(qo.name(n), ex))
        return out

    def _op_value(self, key, suffix):
        inp = self.inputs.itemById(key + suffix)
        return max(0.0, inp.value) if inp is not None and inp.isVisible else 0.0

    def _check_gaps(self, o, lo, hi):
        """Jaw gap of each op on soft jaws: filled in from the part unless the user typed one. Fills
        self.gaps ({key: cm}, read by _place_extra_stacks) and self.gap_warnings; returns what
        stops Build."""
        self.gaps, self.gap_warnings = {}, []
        errors = []
        step = 0.127 if 'in' in self.um.defaultLengthUnits or 'ft' in self.um.defaultLengthUnits else 0.1
        for n, k in self._later():
            st = self._extra_stack(k)
            if not _soft_stack(self.lib, st):
                continue
            pose = self._op_pose(k)
            try:
                if pose == qo.POSE_FACE or self._op_x_dir(k) is not None:
                    width = self._measured_pose(k, o, lo)[4]
                else:
                    width = qo.held_pose(lo, hi, pose, qo.TURNS[self._op_turn(k)])[4]
            except ValueError:
                continue                               # no face picked yet: _op_problems says so
            clamp, unsure = self.lib.clamp_range(st), self.lib.range_note(st) is not None
            inp = self.inputs.itemById(k + '_gap')
            if k + '_gap' not in self._manual or inp.value <= 0:
                gap = sjaw.auto_gap(width, clamp, step, unsure)
                self._filled[k + '_gap'] = gap
                if abs(inp.value - gap) > 1e-9:
                    inp.value = gap
            else:
                gap = inp.value
            self.gaps[k] = gap
            err, warn = sjaw.check_gap(gap, width, clamp, self._fmt, unsure=unsure)
            if err:
                errors.append('{}: {}'.format(qo.name(n), err))
            if warn:
                self.gap_warnings.append('{}: {}'.format(qo.name(n), warn))
        return errors

    def _op_turn(self, key):
        """Turn, as quarter turns (0-3). held_pose and face_axes take degrees: qo.TURNS[...]."""
        inp = self.inputs.itemById(key + '_turn')
        item = inp.selectedItem if inp else None
        return qo.turn_from_label(item.name) if item else 0

    def _tpl_visibility(self):
        """Each op's fields only up to the Setups count. Soft jaw template only when the OP 2 stack has
        soft jaws; an op's template only with a stack for it."""
        i = self.inputs
        if i.itemById('tpl_op2') is None:
            return
        count = self._op_count()
        for n in range(2, qo.MAX_OPS + 1):
            k = qo.key(n)
            on = n <= count
            show_op_line(i, k, on)
            for fid in ('stack_' + k, k + '_pose', k + '_xedge', k + '_turn', k + '_wcs', k + '_offset'):
                i.itemById(fid).isVisible = on
            i.itemById(k + '_face').isVisible = on and self._op_pose(k) == qo.POSE_FACE
            i.itemById(k + '_xkeep').isVisible = on and self._saved_x_dir(k) is not None and \
                not i.itemById(k + '_xedge').selectionCount
            i.itemById('tpl_' + k).isVisible = on and self._extra_stack(k) is not None
            i.itemById(k + '_gap').isVisible = on and _soft_stack(self.lib, self._extra_stack(k))
            st = self._extra_stack(k)
            i.itemById(k + '_grip').isVisible = on and bool((st or {}).get('jaws')) and not _soft_stack(self.lib, st)
        self._shift_visibility()
        i.itemById('tpl_softjaw').isVisible = count >= 2 and _soft_stack(self.lib, self._extra_stack('op2'))
        self._pictures()

    def _tpl_choices(self):
        from . import fusion_templates as ft
        item = self.inputs.itemById('tpl_prep').selectedItem
        out = {'prep': self._prep_items.get(item.name) if item else None}
        for key in ['op1', 'softjaw'] + qo.all_later_keys():
            item = self.inputs.itemById('tpl_' + key).selectedItem
            if item is not None and item.name == PARENT_OPS:
                out[key] = ft.PARENT
                continue
            if item is not None and item.name == KEEP_TPL:
                out[key] = getattr(self, '_tpl_want', {}).get(key, '')
                continue
            out[key] = self.tpls.get(item.name, '') if item else ''
        return out

    def _stack_label(self, st):
        return '{} › {}'.format(self.lib.machines.get(st['machine'], {}).get('name', '?'), st['name'])

    def _load_stacks(self):
        """OP 1's stacks: every machine's, the machine this job starts on first. The one picked sets the machine."""
        m = self._machine()
        mine = sorted((st for st in self.lib.stacks.values() if st['machine'] == m['id']), key=self._stack_label)
        other = sorted((st for st in self.lib.stacks.values() if st['machine'] != m['id']), key=self._stack_label)
        self.stacks = {self._stack_label(st): st for st in mine + other}
        # By id first: a stack renamed in Library must still be the one this job uses.
        pick = self.lib.stack(self.last_stack_id)
        if pick is None and self.last_stack_id is not None:
            # Its stack is gone from the library: one of that machine's with its name, the default, or the first.
            # (None: the job was built without one, so don't add one quietly.)
            pick = next((st for st in mine if st['name'] == self.last_stack), None) or \
                next((st for st in mine if st['id'] == qd.get(self.qs_cfg)['op1_stack']), None) or \
                (mine[0] if mine else None)
        dd = self.inputs.itemById('stack')
        dd.listItems.clear()
        dd.listItems.add(BUILD_ONE, is_job_stack(pick))    # first, so it isn't lost under a long list
        for lab, st in self.stacks.items():
            dd.listItems.add(lab, st is pick)
        dd.listItems.add(NO_STACK, pick is None)
        self._fill_build('op1', pick)
        self._machine_from_stack()
        self._start_jaws('op1')

    def _machine_from_stack(self):
        """The machine is the OP 1 stack's; it's only picked by hand without a stack. True when it changed."""
        st = self._library_stack('op1')
        self.inputs.itemById('machine').isVisible = self._stack_item('op1') == NO_STACK
        name = next((n for n, m in self.machines.items() if st is not None and m['id'] == st['machine']), None)
        if name is None or name == self._machine()['name']:
            return False
        for item in self.inputs.itemById('machine').listItems:
            if item.name == name:
                item.isSelected = True
        return True

    def _machine_changed(self):
        self._load_rule()
        self._follow_wcs()
        self._follow_offsets(machine_changed=True)

    def _load_extra_stacks(self):
        """Prep and OP 2 .. OP 6 stacks: any machine's stack, this machine's first."""
        m = self._machine()
        self.all_stacks = {}
        mine, other = [], []
        for st in self.lib.stacks.values():
            label = self._stack_label(st)
            self.all_stacks[label] = st
            (mine if st['machine'] == m['id'] else other).append(label)
        labels = ['(none)', BUILD_ONE] + sorted(mine) + sorted(other)
        for key in ['prep'] + qo.all_later_keys():
            dd = self.inputs.itemById('stack_' + key)
            own = self.lib.stack(self.saved_extra.get(key))
            want = BUILD_ONE if is_job_stack(own) else \
                next((lab for lab, st in self.all_stacks.items() if st is own), '(none)')
            self._fill_build(key, own)
            dd.listItems.clear()
            for lab in labels:
                dd.listItems.add(lab, lab == want)
            self._start_jaws(key)

    def _follow_wcs(self):
        """Each later op's WCS starts at the default of the machine its stack is on (no stack: the
        OP 1 machine), unless the job or the user has picked one."""
        self._filled_wcs = self.__dict__.get('_filled_wcs', {})
        for key in qo.all_later_keys():
            if key in self._own_wcs:
                continue
            st = self._extra_stack(key)
            want = qd.later_wcs(self.lib.machines.get(st['machine']) if st else self._machine(), self.qs_cfg)
            self._filled_wcs[key] = want
            if self._op_wcs(key) != want:
                items = self.inputs.itemById(key + '_wcs').listItems
                items.clear()
                for k in WCS_CHOICES:
                    items.add(WCS_LABELS[k], k == want)

    def _library_stack(self, key):
        """The op's stack as it is in the library, or the one built for this job."""
        name = self._stack_item(key)
        if name == BUILD_ONE:
            return self._built_stack(key)
        return (self.stacks if key == 'op1' else self.all_stacks).get(name)

    def _stack_item(self, key):
        item = self.inputs.itemById('stack' if key == 'op1' else 'stack_' + key).selectedItem
        return item.name if item else None

    def _built_stack(self, key):
        """The stack for the machine and fixture picked under Build for this job."""
        mc, fx = (self.inputs.itemById(key + s).selectedItem for s in ('_mc', '_fx'))
        m = self.machines.get(mc.name) if mc else None
        urn = dict(self._fits_on(m)).get(fx.name) if m and fx else None
        return self.lib.job_stack(m['id'], urn) if urn else None

    def _fits_on(self, machine):
        """[(label, urn)] of the fixtures for a machine. Kept while the dialog is open: it's asked for often."""
        seen = self.__dict__.setdefault('_fixtures_on', {})
        if machine['id'] not in seen:
            seen[machine['id']] = self.lib.job_fixtures(machine['id'])
        return seen[machine['id']]

    def _fill_build(self, key, st=None):
        """Build for this job starts on the op's stack st: its machine, and its fixture if it's listed."""
        dd = self.inputs.itemById(key + '_mc')
        mid = (st or self._library_stack('op1') or {}).get('machine') or self._machine()['id']
        dd.listItems.clear()
        for n in sorted(self.machines):
            dd.listItems.add(n, self.machines[n]['id'] == mid)
        self._fill_fixtures(key, (st or {}).get('fixture'))

    def _fill_fixtures(self, key, urn=None):
        """The Fixture list for the machine picked: `urn` when it fits there, else the first."""
        dd, mc = self.inputs.itemById(key + '_fx'), self.inputs.itemById(key + '_mc').selectedItem
        fits = self._fits_on(self.machines[mc.name]) if mc else []
        at = next((k for k, (_, u) in enumerate(fits) if u == urn), 0)
        dd.listItems.clear()
        for k, (label, _) in enumerate(fits):
            dd.listItems.add(label, k == at)

    def _build_rows(self, key, on):
        """Machine and Fixture show only under Build for this job."""
        on = on and self._stack_item(key) == BUILD_ONE
        for s in ('_mc', '_fx'):
            self.inputs.itemById(key + s).isVisible = on

    def _stack_picked(self, key):
        """Another stack, or another machine or fixture under Build for this job."""
        st = self._library_stack(key)
        if self._stack_item(key) not in (BUILD_ONE, None) and st is not None:
            self._fill_build(key, st)                  # so Build for this job starts from this one
        self._start_jaws(key)
        if key == 'op1':
            if self._machine_from_stack():
                self._machine_changed()
            self._dv_visibility()
            return
        self._manual.discard(key + '_gap')             # another stack opens differently: pick the gap again
        self._follow_wcs()                             # it may be on another machine
        self._tpl_visibility()
        self._follow_offsets(picked=key)

    def _extra_stack(self, key):
        """The op's stack as this job uses it: with the jaws picked under it."""
        st = self._library_stack(key)
        return jc.with_jaws(st, self._jaw_change(key, st))

    def _stack(self):
        return self._extra_stack('op1')

    def _jaw_change(self, key, st):
        """What this job changes from the stack's jaws (see jaw_choice), or None."""
        sid, now = self.__dict__.setdefault('_jaw_now', {}).get(key, (None, None))
        return jc.changes(self.lib, st, now) if st and now and sid == st.get('id') else None

    def _start_jaws(self, key):
        """Fill the op's jaw rows for its stack: as saved with the job, else as the stack has them."""
        st = self._library_stack(key)
        now = jc.settle(self.lib, st, (jc.with_jaws(st, jc.saved(self.last_rec, key, st)) or {}).get('jaws')) if st else None
        self.__dict__.setdefault('_jaw_now', {})[key] = ((st or {}).get('id'), now)
        self._fill_jaws(key)

    def _fill_jaws(self, key):
        """The rows' lists for what is picked now. A jaw or Reversed changes the steps on offer."""
        i = self.inputs
        if i.itemById(key + '_jw') is None:
            return
        now = self._jaw_now[key][1]
        opts = jc.options(self.lib, self._library_stack(key), now)
        self.__dict__.setdefault('_jaw_opts', {})[key] = opts
        self._filling_jaws = True                      # not the user's own picks
        try:
            for suffix, what in JAW_LISTS:
                items, rows = i.itemById(key + suffix).listItems, opts.get(what, [])
                labels = [label for _, label in rows]
                # Never rebuild a list whose choices are the same: it may be the one the user just
                # picked in, and Fusion's event then holds an item that is gone.
                if self.__dict__.setdefault('_jaw_labels', {}).get(key + suffix) != labels:
                    self._jaw_labels[key + suffix] = labels
                    items.clear()
                    for value, label in rows:
                        items.add(label, value == now[what])
                    continue
                for k, (value, _) in enumerate(rows):
                    if value == now[what] and not items.item(k).isSelected:
                        items.item(k).isSelected = True
            i.itemById(key + '_jr').value = bool(now and now['reversed'])
        finally:
            self._filling_jaws = False

    def _jaws_picked(self, key):
        """The user changed one of the op's jaw rows."""
        if self.__dict__.get('_filling_jaws') or not self._jaw_now.get(key, (None, None))[1]:
            return
        i, (sid, now) = self.inputs, self._jaw_now[key]
        want = dict(now, reversed=bool(i.itemById(key + '_jr').value))
        for suffix, what in JAW_LISTS:
            try:
                item = i.itemById(key + suffix).selectedItem
                name = item.name if item is not None else None
            except RuntimeError:                       # a list that was just rebuilt: keep what it had
                name = None
            got = [v for v, label in self._jaw_opts[key].get(what, []) if label == name]
            if got:
                want[what] = got[0]
        settled = jc.settle(self.lib, self._library_stack(key), want)
        if settled == now:
            return
        self._jaw_now[key] = (sid, settled)
        self._fill_jaws(key)
        self._manual.discard(key + '_gap')             # other jaws open differently: pick the gap again

    def _jaw_rows(self, key, on):
        """Show the op's jaw rows that jaw_choice.shown says to."""
        rows = ()
        if on:
            building = self._stack_item(key) == BUILD_ONE
            changed = not building and jc.saved(self.last_rec, key, self._library_stack(key))
            rows = jc.shown(self.__dict__.get('_jaw_opts', {}).get(key, {}), qd.jaw_rows(self.qs_cfg), building, changed)
        for suffix, what in JAW_LISTS + (('_jr', 'reversed'),):
            inp = self.inputs.itemById(key + suffix)
            if inp is not None:
                inp.isVisible = what in rows

    def _machine(self):
        item = self.inputs.itemById('machine').selectedItem
        return self.machines.get(item.name) if item else None

    def _load_rule(self):
        rule = om.StockRule.from_dict(self._machine().get('stock'))
        for key, val in (('xy', rule.xy), ('top', rule.top), ('bottom', rule.bottom),
                         ('round', rule.round_to)):
            self.inputs.itemById(key).value = val

    def _rule(self):
        g = lambda k: max(0.0, self.inputs.itemById(k).value)
        return om.StockRule(g('xy'), g('top'), g('bottom'), g('round'))

    # ---------------------------------------------------------- geometry

    def _to_part_space(self):
        """Inverse of the Part occurrence's current transform (preview may have moved it)."""
        inv = self.part.transform2.copy()
        inv.invert()
        return inv

    def _picks(self):
        """(orientation, message) from the current selections, in part (as-imported) space."""
        i, inv = self.inputs, self._to_part_space()
        down = up = x_dir = None
        msg = ''
        # The picks are remembered (in part space) so a later step, with the Orientation group
        # hidden, keeps them even if Fusion lets go of a hidden selection.
        fsel = i.itemById('face')
        g_or = i.itemById('g_orient')
        shown = fsel.isVisible and (g_or is None or g_or.isVisible)
        face_n = None
        if fsel.selectionCount:
            face_n = self._pick_vector(fsel.selection(0), 'face', inv)
            if face_n is None:
                msg = 'Couldn\'t tell which face was picked: click the face again.'
            self._face_n = face_n
        elif not shown:
            face_n = getattr(self, '_face_n', None)
        else:
            self._face_n = None
        if face_n is not None:
            if i.itemById('mode').selectedItem.name == MODE_DOWN:
                down = face_n
            else:
                up = face_n
        esel = i.itemById('xedge')
        if esel.selectionCount:
            x_dir = self._x_dir = self._pick_vector(esel.selection(0), 'edge', inv)
            if x_dir is None:
                msg = msg or 'Couldn\'t tell which edge was picked: click the edge again.'
        elif not shown:
            x_dir = getattr(self, '_x_dir', None)
        else:
            self._x_dir = None
        if down is None and up is None:
            base = getattr(self, 'saved_o', None)
            if base is not None:
                # Re-orienting a job: start from how it sits now; an edge pick only changes X.
                o = base.turned(-self.saved_turn)           # Turn is added again below
                if x_dir is not None:
                    try:
                        o = om.from_picks(up=base.z_p, x_dir=x_dir)
                    except om.OrientationError as ex:
                        msg = str(ex)
                if not getattr(self, 'adjust', False):
                    msg = msg or ('Using the parent job\'s orientation. Pick a face to change it.'
                                  if getattr(self, 'seeded', False) else
                                  'Using the job\'s current orientation. Pick a face to change it.')
            else:
                o = om.IDENTITY
                if x_dir is not None:
                    o = om.from_picks(up=(0, 0, 1), x_dir=x_dir)
                msg = msg or 'No face picked: part kept upright as imported.'
        else:
            try:
                o = om.from_picks(down=down, up=up, x_dir=x_dir)
            except om.OrientationError as ex:
                o, msg = om.from_picks(down=down, up=up), str(ex)
        return o.turned(self._op_turn('op1')), msg

    def _pick_vector(self, sel, kind, inv):
        """Part-space normal of a picked face (kind 'face') or direction of a picked edge ('edge').
        A pick Fusion returns as a whole body is resolved from its click point (_body_pick_item)."""
        try:
            ent = sel.entity
            item, native = None, False
            if kind == 'face':
                item = adsk.fusion.BRepFace.cast(ent)
            else:
                item = adsk.fusion.BRepEdge.cast(ent)
            if item is None and adsk.fusion.BRepBody.cast(ent) is not None:
                item, native = self._body_pick_item(sel, kind), True
            if item is None:
                return None
            if kind == 'face':
                ok, n = item.evaluator.getNormalAtPoint(item.pointOnFace)
                n = n.copy()
                if not native:
                    n.transformBy(inv)
                return _vec(n)
            a, b = item.startVertex.geometry.copy(), item.endVertex.geometry.copy()
            if not native:
                a.transformBy(inv)
                b.transformBy(inv)
            return om.sub(_vec(b), _vec(a))
        except Exception:
            trail.step('pick: could not read the {}\n{}'.format(kind, traceback.format_exc()))
            return None

    def _body_pick_item(self, sel, kind):
        """The face (planar) or straight edge, of the Part's own (native) body, under the click point
        of a pick Fusion returned as a whole BRepBody, or None. Fusion does that for a body that was
        moved into Part from the top level of an open design (New Job, work in it). The click point
        is on the part where the preview showed it, so it's mapped back into part space first.
        Worked out once per pick: the next preview moves the part again."""
        body = adsk.fusion.BRepBody.cast(sel.entity)
        if body is None:
            return None
        p = sel.point
        key = (kind, body.entityToken, round(p.x, 6), round(p.y, 6), round(p.z, 6))
        cache = self.__dict__.setdefault('_pick_cache', {})
        if key in cache:
            return cache[key]
        on_screen = getattr(self, '_shown', None) or self.part.transform2
        to_part = on_screen.copy()
        to_part.invert()
        q = p.copy()
        q.transformBy(to_part)
        native = body.nativeObject or body
        best, best_d = None, None
        items = native.faces if kind == 'face' else native.edges
        for k in range(items.count):
            it = items.item(k)
            if kind == 'face' and it.geometry.surfaceType != adsk.core.SurfaceTypes.PlaneSurfaceType:
                continue
            if kind == 'edge' and it.geometry.curveType != adsk.core.Curve3DTypes.Line3DCurveType:
                continue
            ok, prm = it.evaluator.getParameterAtPoint(q)
            if not ok:
                continue
            ok, near = it.evaluator.getPointAtParameter(prm)
            if not ok:
                continue
            d = near.distanceTo(q)
            if best_d is None or d < best_d:
                best, best_d = it, d
        trail.step('pick: {} gave the body; nearest {} {:.4f} cm from the click'.format(
            kind, kind, best_d if best_d is not None else -1))
        out = best if best is not None and best_d < 0.01 else None
        cache[key] = out
        return out

    def _bodies(self):
        out = list(self.part.bRepBodies)
        stack = list(self.part.childOccurrences)
        while stack:
            occ = stack.pop()
            out.extend(occ.bRepBodies)
            stack.extend(occ.childOccurrences)
        return [b for b in out if b.isSolid]

    def _extents(self, o, bodies=None, in_part=True):
        """Tight extents of bodies rotated by o (cm). Part bodies by default; in_part=False for a
        body outside the Part (its world coordinates are already part space)."""
        cur = self.part.transform2 if in_part else adsk.core.Matrix3D.create()
        inv = self._to_part_space() if in_part else adsk.core.Matrix3D.create()
        corners = []
        mm = _app().measureManager
        for body in (bodies if bodies is not None else self._bodies()):
            try:
                lx = adsk.core.Vector3D.create(*o.x_p)
                wy = adsk.core.Vector3D.create(*o.y_p)
                lx.transformBy(cur)   # directions in the body's current world frame
                wy.transformBy(cur)
                obb = mm.getOrientedBoundingBox(body, lx, wy)
                c = obb.centerPoint
                dirs = [(obb.lengthDirection, obb.length), (obb.widthDirection, obb.width),
                        (obb.heightDirection, obb.height)]
                for sx in (-0.5, 0.5):
                    for sy in (-0.5, 0.5):
                        for sz in (-0.5, 0.5):
                            p = c.copy()
                            for (d, size), s in zip(dirs, (sx, sy, sz)):
                                v = d.copy()
                                v.normalize()
                                v.scaleBy(size * s)
                                p.translateBy(v)
                            p.transformBy(inv)
                            corners.append(_vec(p))
            except Exception:
                bb = body.boundingBox
                for cpt in om.box_corners(_vec(bb.minPoint), _vec(bb.maxPoint)):
                    p = adsk.core.Point3D.create(*cpt)
                    p.transformBy(inv)
                    corners.append(_vec(p))
        if not corners:
            raise ValueError('The part has no solid bodies.')
        return om.extents(o.apply(c) for c in corners)

    def _surface_points(self):
        """Points on the part's surface in part space (cm), read once per dialog. [] if Fusion can't."""
        if self.__dict__.get('_surface') is None:
            out = []
            try:
                m = self._to_part_space().asArray()
                for body in self._bodies():
                    calc = body.meshManager.createMeshCalculator()
                    calc.surfaceTolerance = om.ROUND_TOL
                    v = list(calc.calculate().nodeCoordinatesAsDouble)
                    out.extend(tuple(m[r] * x + m[r + 1] * y + m[r + 2] * z + m[r + 3] for r in (0, 4, 8))
                               for x, y, z in zip(v[0::3], v[1::3], v[2::3]))
            except Exception:
                out = []
            self._surface = out
        return self._surface

    def _bar_needed(self, lo, hi):
        """The bar diameter the part needs, or None (not bar stock, or it couldn't be measured)."""
        if self._mode() not in (om.MODE_REL_CYL, om.MODE_FIX_CYL):
            return None
        o, axis = self._last_o, self._axis()
        key = (o.rows, axis, tuple(lo), tuple(hi))
        if self.__dict__.get('_bar_key') != key:
            self._bar_key = key
            self._bar_d = om.bar_needed([o.apply(p) for p in self._surface_points()], lo, hi, axis)
        return self._bar_d

    @staticmethod
    def _under_part(grip):
        """Stock the jaws need below the part: one dovetail depth for a dovetail, or for flat stock
        on the dovetail edge; 0 for flat jaws."""
        if grip['type'] == nm.GRIP_DOVETAIL or grip.get('edge_of') == 'dovetail':
            return grip['depth_cm']
        if grip['type'] == nm.GRIP_FIXTURE:
            return grip['depth_cm'] + grip['facing_cm']
        return 0.0

    def _fill_fixed(self, lo, hi, grip):
        """Fixed size: fields the user hasn't typed in show the part's size rounded up to Round to."""
        mode, i = self._mode(), self.inputs
        start = om.fixed_start(lo, hi, mode, self._axis(), top=max(0.0, i.itemById('top').value),
                               under=self._under_part(grip), round_to=max(0.0, i.itemById('round').value), need_d=self._bar_needed(lo, hi))
        for key, val in start.items():
            inp = i.itemById(key)
            if key in self._manual and inp.value > 0:
                continue
            self._filled[key] = val
            if abs(inp.value - val) > 1e-9:
                inp.value = val

    def _plan(self, lo, hi, grip):
        """Stock plan for the chosen stock mode. Raises ValueError when the part doesn't fit. On a dovetail
        fixture the sizes are the raw block's, and the plan is the stock Prep leaves (faced off)."""
        plan = self._raw_plan(lo, hi, grip)
        if grip['type'] == nm.GRIP_FIXTURE and getattr(plan, 'shape', 'box') == 'box':
            dt.leave_facing(plan, grip['facing_cm'])
        return plan

    def _raw_plan(self, lo, hi, grip):
        mode, i = self._mode(), self.inputs
        val = lambda k: max(0.0, i.itemById(k).value)
        # Dovetail, or flat stock on the dovetail edge: either way the stock reaches one dovetail
        # depth down into the jaws' pocket, below the material under the part.
        dovetail = self._under_part(grip) > 0
        if mode == om.MODE_REL_BOX:
            rule = self._rule()
            if dovetail:   # the dovetail (or the pocket the stock sits in) is below the material under the part
                rule = om.StockRule(rule.xy, rule.top, rule.bottom + self._under_part(grip), rule.round_to)
            return om.plan_stock(lo, hi, rule)
        if mode == om.MODE_FIX_BOX:
            plan = om.plan_fixed_box(lo, hi, (val('fx'), val('fy'), val('fz')), val('top'))
            if dovetail and plan.face_bottom < self._under_part(grip) - 1e-9:
                if grip['type'] == nm.GRIP_FIXTURE:
                    raise ValueError('Not enough stock under the part for the dovetail.')
                raise ValueError('Not enough stock under the part for the .080 dovetail.' if grip['type'] ==
                                 nm.GRIP_DOVETAIL else 'Not enough stock under the part to reach down into '
                                 'the dovetail jaws.')
            return plan
        if mode in (om.MODE_REL_CYL, om.MODE_FIX_CYL):
            fixed = mode == om.MODE_FIX_CYL
            return om.plan_cylinder(lo, hi, self._axis(), radial=val('radial'), ends=val('ends'),
                                    top=val('top'), bottom=val('bottom'), round_to=val('round'),
                                    diameter=val('cdia') if fixed else None,
                                    length=val('clen') if fixed else None, need_d=self._bar_needed(lo, hi))
        body = self._solid()
        if body is None:
            raise ValueError('Pick the stock body.')
        ctx = body.assemblyContext.name if body.assemblyContext is not None else ''
        if ctx.startswith(PART_NAME):
            raise ValueError('Put the stock body in its own component, not inside Part.')
        if ctx.startswith(STOCK_NAME):
            raise ValueError('Pick your original stock body, not QuickStack\'s Stock copy.')
        slo, shi = self._extents(self._last_o, [body], in_part=False)
        return om.plan_solid(lo, hi, slo, shi)

    def compute(self, strict=True):
        """Orientation, stock plan, translation, extents, message, dovetail.

        strict=False never fails on the stack's clamping range: the preview and readout keep
        showing the orientation and stock, and the fit problem is kept in self.fit_error."""
        o, msg = self._picks()
        self._last_o = o
        lo, hi = self._extents(o)
        self._last_extents = (lo, hi)
        grip, dv = self._grip(), None
        self._fill_fixed(lo, hi, grip)
        plan = self._plan(lo, hi, grip)
        st = self._stack()
        clamp = self.lib.clamp_range(st) if st else None
        ratio = self.inputs.itemById('dvpct').value / 100.0
        self.fit_error = None
        try:
            holder = self.lib.item(st['fixture']) if st else None
            if holder is not None and holder['kind'] == nm.CHUCK:
                problem = om.chuck_problem(plan)
                if problem:
                    raise ValueError(problem)
            if grip['type'] == nm.GRIP_FIXTURE and getattr(plan, 'shape', 'box') != 'box':
                raise ValueError('A dovetail fixture needs box stock (Relative or Fixed size box).')
            if (grip['type'] == nm.GRIP_DOVETAIL or grip.get('edge_of')) and getattr(plan, 'shape', 'box') != 'box':
                raise ValueError('Dovetail jaws need box stock (Relative or Fixed size box).')
            if grip['type'] == nm.GRIP_DOVETAIL:
                dv = om.size_dovetail(plan.size[1], grip, ratio, clamp)
            elif grip['type'] == nm.GRIP_FIXTURE:
                dv = dt.FixtureDovetail(plan.size[0], plan.size[1], grip['sizes'], moves.turned_back(
                    self._op_shift('op1'), sum(float((st.get(p) or {}).get(a) or 0.0) for p, a in (
                        ('adapter', 'rotation'), ('plate', 'rotation'), ('offsets', 'rot_deg')))))
            elif st and st.get('jaws'):
                om.check_flat_clamp(self._grip_width(plan, None), clamp)
        except ValueError as ex:
            sj = (st.get('jaws') or {}) if st else {}
            where = ' (jaws reversed)' if sj.get('reversed') or sj.get('position') == 'R' else ''
            hint = '' if grip['type'] == nm.GRIP_FIXTURE else self._fits_hint(plan.size[1], ratio, om.chuck_problem(plan) is None)
            self.fit_error = '{}{} {}'.format(ex, where, hint).strip()
            if strict:
                raise ValueError(self.fit_error)
            if grip['type'] == nm.GRIP_DOVETAIL and getattr(plan, 'shape', 'box') == 'box':
                try:
                    dv = om.size_dovetail(plan.size[1], grip, ratio)   # unclamped, for the preview
                except ValueError:
                    dv = None
        self.op_error = None
        problems = self._op_problems(o) + self._check_gaps(o, lo, hi)
        if problems:
            self.op_error = ' '.join(problems)
            if strict:
                raise ValueError(self.op_error)
        t = om.seat_translation(lo, plan)
        return o, plan, t, (lo, hi), msg, dv

    def _measured_pose(self, key, o, part_lo):
        """held_pose for a picked face or X along: (point, x, y, z, width) in OP 1 stock
        coordinates. The part is measured tightly along the op's own axes, so angled faces and
        edges work too."""
        lo, _ = self._last_extents
        _, ax, ay, az = self._op_axes(key, o)
        # The same axes in part space (o's rows are orthonormal: its inverse is its transpose).
        back = lambda v: tuple(sum(o.rows[r][c] * v[r] for r in range(3)) for c in range(3))
        xp, yp, zp = back(ax), back(ay), back(az)
        olo, ohi = self._extents(om.Orientation(xp, yp, zp))
        p_part, width = qo.held_point(xp, yp, zp, olo, ohi)
        p = o.apply(p_part)
        point = tuple(p[k] - lo[k] + part_lo[k] for k in range(3))   # o's frame -> stock coordinates
        return point, ax, ay, az, width

    def _place_extra_stacks(self, design, plan, dv):
        """Prep stack around the raw block (turned left over right), and a stack for each op from
        OP 2 to the Setups count around the part, turned so the part sits on the side picked for that
        op, where the block / part already sits. A stack that is the same as last time is kept
        (or moved with the block / part) so its bodies, which setups use, are never deleted; a
        replaced one is hidden, and deleted once the setups are on the new one. Returns a line for the message."""
        from . import fusion_move, fusion_stack, fusion_setup
        from . import xform as X
        S = getattr(self, '_op1_stock_frame', None) or X.ident()
        lo, hi = self._last_extents
        dims = [hi[k] - lo[k] for k in range(3)]
        ox, oy, oz = plan.part_offset
        wanted = {}
        if dv is not None and self._extra_stack('prep'):
            # The raw block: full stock box, held on what is the top of the stock in OP 1.
            wanted['prep'] = (self._extra_stack('prep'), plan.size[1],
                              X.flipped_frame(S, (0.0, 0.0, plan.size[2])))
        part_lo = (ox, oy, oz)
        part_hi = (ox + dims[0], oy + dims[1], oz + dims[2])
        self.held_axes = {}
        o = self._last_o
        for n, key in self._later():
            pose = self._op_pose(key)
            if pose == qo.POSE_FACE or self._op_x_dir(key) is not None:
                point, ax, ay, az, width = self._measured_pose(key, o, part_lo)
            else:
                point, ax, ay, az, width = qo.held_pose(part_lo, part_hi, pose, qo.TURNS[self._op_turn(key)])
            width = self._op_value(key, '_grip') or width
            held = X.held_frame(S, point, ax, ay, az)
            if pose != qo.POSE_TOP or self._op_turn(key) or self._op_x_dir(key) is not None:
                # Not the plain flip: a setup without a stack plate takes its WCS axes from this.
                self.held_axes[key] = (X.axis(held, 0), X.axis(held, 2))
            if self._extra_stack(key):
                wanted[key] = (self._extra_stack(key), width, held)
        # Adjust position: this job's own shift. It counts as an edit to the stack, so it's laid out again.
        wanted = {k: (with_shift(st, self._op_shift(k)), width, held) for k, (st, width, held) in wanted.items()}
        self.extra_placed = {}
        self.held_frames = {}
        self.kept = {}
        notes = []
        try:
            old_held = json.loads(design.attributes.itemByName(ATTR, 'held_frames').value)
        except Exception:
            old_held = {}
        try:
            old_ids = json.loads(design.attributes.itemByName(ATTR, 'extra_stacks').value)
        except Exception:
            old_ids = {}
        try:
            old_w = json.loads(design.attributes.itemByName(ATTR, 'extra_widths').value)
        except Exception:
            old_w = {}
        cut_at = (self.last_rec.get('softjaw') or {}).get('opening_cm')
        if self.built and cut_at and 'op2_gap' not in self.last_rec:
            old_w['op2'] = cut_at          # older job: Soft Jaws moved the jaws without saving it here
        try:
            old_sigs = json.loads(design.attributes.itemByName(ATTR, 'extra_sigs').value)
        except Exception:
            old_sigs = {}
        self.widths = {}
        self.sigs = {}
        self.turned = set()                   # kept stacks that now sit turned another way in the job
        setups = fusion_setup.has_setups(_app())

        def problem_with(st, jaw, width):
            """Why this stack can't hold this width, or None."""
            if key == 'prep' and (self.lib.item(st.get('fixture')) or {}).get('kind') == nm.CHUCK:
                return 'is a chuck: it can\'t hold the square block for Prep. Pick a vise stack.'
            if nm.fixture_grip(self.lib.item(st.get('fixture'))):
                return 'is a dovetail fixture: it can only hold OP 1, where Prep cuts the dovetail for it.'
            if nm.grip_of(jaw)['type'] == nm.GRIP_DOVETAIL:
                return 'has dovetail jaws; pick a flat or soft-jaw stack.'
            try:
                # Soft jaws on a range that may not be theirs: _check_gaps has warned about the gap.
                if not (jaw is not None and jaw['kind'] == nm.SOFT_JAW and self.lib.range_note(st)):
                    om.check_flat_clamp(width, self.lib.clamp_range(st))
            except ValueError as ex:
                return str(ex)
            return None

        def label_of(key):
            return 'Prep' if key == 'prep' else qo.name(qo.number(key))

        def take_out(key):
            """The old stack goes: hidden until the setups are on the new one, or deleted now without setups."""
            if setups:
                fusion_stack.retire_stack(design, key)
            else:
                fusion_stack.remove_stack(design, key)

        for key in ['prep'] + qo.all_later_keys():
            label = label_of(key)
            group = fusion_stack._group(design, create=False, key=key)
            if key not in wanted:
                if group is not None:
                    take_out(key)                      # no longer wanted
                continue
            st, width, held = wanted[key]
            if key != 'prep' and (self.lib.item(st.get('fixture')) or {}).get('kind') == nm.CHUCK \
                    and not self._op_value(key, '_grip'):
                notes.append('{}: the chuck closes on {}, the part\'s full width. If it grips a smaller diameter, '
                             'type that in Jaws close on.'.format(label, self._fmt(width)))
            jaw = self.lib.item(st['jaws']['urn']) if st.get('jaws') else None
            if jaw is not None and jaw['kind'] == nm.SOFT_JAW:
                # Soft jaws sit at the job's Jaw gap; the pocket (Soft Jaws button) holds the part.
                width = self.gaps.get(key) or width
            disturbed = False                          # a move failed partway: pieces may be out of place
            same = group is not None and old_ids.get(key) == st.get('id') and old_held.get(key)
            if same and not fusion_stack.pieces_match(design, self.lib, st, key):
                same = False                           # the stack was edited to use other files
            if same and jaw is not None and jaw['kind'] == nm.SOFT_JAW and \
                    not fusion_stack.jaws_are_copies(design, key):
                same = False                           # linked jaws (older job): Soft Jaws can't re-cut them
            sig = stack_signature(st, self.lib.item(st.get('fixture')))
            soft = jaw is not None and jaw['kind'] == nm.SOFT_JAW
            edited = same and old_sigs.get(key) is not None and old_sigs[key] != sig
            # Jaws picked in this job, now or last time (not an edit to the stack in the library).
            own_jaws = jc.saved(self.last_rec, key, st) or \
                st.get('jaws') != (self.lib.stack(st.get('id')) or st).get('jaws')
            if same and old_sigs.get(key) is None:
                # Placed before 0.43.3: no record of how the stack was then. Laying it out again is
                # what OP 1 does every time; cut soft jaws and two-vise stacks would lose their place
                # (or be rebuilt), so those are kept and the user is told.
                if soft or st.get('plate2'):
                    notes.append('{0} stack "{1}": if you changed it in Stack since this job was built, that '
                                 'change isn\'t in this job. To bring it in, Build once with {0} on (none), then '
                                 'pick it again.'.format(label, st['name']))
                else:
                    edited = True
            if edited and problem_with(st, jaw, width) is None:
                # The stack was changed in Stack (position, rotation, jaws reversed, seat ...) or may
                # have been: lay the same pieces out again.
                try:
                    before = _plate_dirs(design, key)
                    res = fusion_stack.reposition_stack(design, self.lib, st, width, 0.0, key=key, held=held)
                    if res:
                        if not soft and self._across_note(label, res):
                            notes.append(self._across_note(label, res))
                        self.extra_placed[key], self.held_frames[key], self.kept[key] = st, held, True
                        self.widths[key], self.sigs[key] = width, sig
                        after = _plate_dirs(design, key)
                        if before and after and any(abs(a - b) > 1e-4 for a, b in zip(before, after)):
                            self.turned.add(key)
                        notes.append('{} stack "{}" {}.{}'.format(
                            label, st['name'], 'moved to the position set here'
                            if only_shifted(old_sigs.get(key), sig) else 'set again with its jaws as they are now'
                            if own_jaws and only_shifted(old_sigs.get(key), sig, 'jaws') else 'set as it is in the library now', ' Run Soft Jaws again: the jaws moved.' if soft else ''))
                        continue
                except Exception as ex:
                    disturbed = True
                    trail.step('{} re-set after an edit failed ({}), rebuilding'.format(key, ex))
            if edited:
                same = False                           # rebuilt below, or left with the reason
            if same and old_w.get(key) is not None and abs(old_w[key] - width) > 1e-4:
                # Same stack, different width (e.g. a wider block): lay the jaws out again in place.
                try:
                    res = fusion_stack.reposition_stack(design, self.lib, st, width, 0.0, key=key, held=held)
                    if res:
                        if not soft and self._across_note(label, res):
                            notes.append(self._across_note(label, res))
                        self.extra_placed[key], self.held_frames[key], self.kept[key] = st, held, True
                        self.widths[key], self.sigs[key] = width, sig
                        if _turned(old_held[key], held):
                            self.turned.add(key)
                        notes.append('{} stack "{}" re-set to the new {}.'.format(
                            label, st['name'], 'jaw gap. If its pocket was already cut, run Soft Jaws again'
                            if soft else 'width'))
                        continue
                except Exception as ex:
                    disturbed = True
                    trail.step('{} re-set failed ({}), rebuilding'.format(key, ex))
                same = False
            if same and X.close(old_held[key], held, 1e-3):
                trail.step('OK: {} stack kept (did not move)'.format(key))
                self.extra_placed[key], self.held_frames[key], self.kept[key] = st, held, True
                self.widths[key], self.sigs[key] = width, sig
                notes.append('{} stack "{}" kept as it was.'.format(label, st['name']))
                continue
            if same:
                try:
                    delta = X.mul(held, X.inv(old_held[key]))
                    moved = fusion_move.hinged(design, key) and fusion_move.shift(
                        design, key, delta, fusion_stack.held_turn(design, self.lib, st, width, key, held), self._op_shift(key))
                    if not moved:
                        fusion_move.release(design, key)
                        moved = fusion_stack.shift_stack(design, key, delta)
                    if moved:
                        self.extra_placed[key], self.held_frames[key], self.kept[key] = st, held, True
                        self.widths[key], self.sigs[key] = width, sig
                        if _turned(old_held[key], held):
                            self.turned.add(key)
                        notes.append('{} stack "{}" moved with the {}.'.format(
                            label, st['name'], 'block' if key == 'prep' else 'part (soft jaws included)'))
                        continue
                except Exception as ex:
                    disturbed = True
                    trail.step('{} move failed ({}), rebuilding'.format(key, ex))
            # Check the new stack BEFORE taking the old one out.
            problem = problem_with(st, jaw, width)
            if not problem:
                missing = fusion_stack.stack_problem(self.lib, st)
                problem = 'can\'t be placed. ' + missing if missing else None
            if problem:
                left = ''
                if group is not None:
                    left = ' The old one was left in place.'
                    if disturbed:
                        # Its saved position isn't kept: the next Orient then places it again, and
                        # Soft Jaws asks for Orient first.
                        left = (' QuickStack tried to move the old one first and it may be out of place: press Undo '
                                '(Ctrl/Cmd+Z), or fix this and run Build Job again.')
                    # Keep its saved position so Soft Jaws and the next Orient still know it.
                    if key in old_held and not disturbed:
                        self.held_frames[key] = old_held[key]
                    if key in old_ids:
                        was = self.lib.stack(old_ids[key])
                        self.extra_placed[key] = jc.with_jaws(was, jc.saved(self.last_rec, key, was)) or {'id': old_ids[key]}
                    if key in old_w and not disturbed:
                        self.widths[key] = old_w[key]
                    if key in old_sigs and not disturbed:
                        self.sigs[key] = old_sigs[key]
                notes.append('{} stack "{}" {}{}'.format(label, st['name'], problem, left))
                continue
            if group is not None or fusion_stack._group(design, create=False, key=key) is not None:
                take_out(key)
            try:
                trail.step('OK: placing {} stack {}'.format(key, st['name']))
                res = fusion_stack.place_stack(design, self.lib, st, width, 0.0, key=key, held=held)
                if not soft and self._across_note(label, res):
                    notes.append(self._across_note(label, res))
                self.extra_placed[key], self.held_frames[key] = st, held
                self.widths[key], self.sigs[key] = width, sig
                notes.append('{} stack "{}" placed.'.format(label, st['name']))
            except Exception as ex:
                notes.append('{} stack "{}" not placed: {}'.format(label, st['name'], ex))
        self.prep_kept = self.kept.get('prep', False)
        # Always rewrite: dropped stacks must not leave stale entries behind.
        design.attributes.add(ATTR, 'held_frames', json.dumps(self.held_frames))
        design.attributes.add(ATTR, 'extra_stacks', json.dumps(
            {k: v.get('id') for k, v in self.extra_placed.items()}))
        design.attributes.add(ATTR, 'extra_widths', json.dumps(self.widths))
        design.attributes.add(ATTR, 'extra_sigs', json.dumps(self.sigs))
        return ('\n' + '\n'.join(notes)) if notes else ''

    def _place_block(self, design, plan, dv):
        """The block (and the part in it) where OP 1's Adjust position puts it on the dovetail fixture. Returns
        a line for the message."""
        from . import fusion_move
        from . import xform as X
        if not has_loose_block(design):
            return '\nOP 1 has no X and Y parameters: this job\'s dovetail block was made by an older QuickStack.'
        try:
            by = fusion_move.place_block(design, self._op_shift('op1'))
        except Exception as ex:
            trail.step('parameters: block not linked ({})'.format(ex))
            return '\n⚠ OP 1 can\'t be shifted on this fixture: {}. The block is in the middle.'.format(ex)
        self._block_linked = self._op1_linked = True
        self._op1_stock_frame = X.mul(self._op1_stock_frame, X.trans(by))    # Prep and later ops hold the block / part
        try:
            dt.FixtureDovetail(plan.size[0], plan.size[1], dv.sizes, by[:2])
        except ValueError as ex:                       # the fixture sits turned some way the dialog couldn't tell
            return '\n⚠ {}'.format(ex)
        return ''

    def _op1_same(self, design, stack, width):
        """OP 1's layout when its stack, stock, jaws and parameters are already as this Build wants them, else
        None."""
        from . import fusion_move, fusion_stack
        from . import xform as X
        try:
            shift = self._op_shift('op1')
            linked = fusion_move.now(design)
            if self._grip()['type'] == nm.GRIP_FIXTURE or 'op1' not in linked or not moves.same(linked['op1'], shift):
                return None
            stack = with_shift(stack, shift)
            res, _, px = fusion_stack._layout_placed(design, self.lib, stack, width,
                                                     self._grip().get('depth_cm', 0.0), 'op1', None)
            px = dict(px, stock=_top_occ(design, STOCK_NAME))
            if not all(X.close(fusion_stack._m4(occ.transform2), res['occ'][r], 1e-4) for r, occ in px.items()):
                return None
            jaws = fusion_stack.jaw_slides(design, self.lib, stack, width, 'op1')
            return res if fusion_move.jaws_right(design, 'op1', jaws) else None
        except Exception as ex:
            trail.step('OP 1 not compared ({})'.format(ex))
            return None

    def _save_so_far(self, design, note, only_moved):
        """Save partway through a Build, unless this job was already built and only pieces it already had were
        moved, or ready-made stack files are on: that's quick to do again, and the save at the end covers it.
        Returns what to tell the user."""
        if (self.built and only_moved and is_saved(design)) or ready.on(self.qs_cfg):
            trail.step('OK: not saving yet, the save at the end covers it')
            return NOT_SAVED_YET
        where = _save(design, note)
        trail.step('OK: save finished')              # so the log shows how long it took
        return where

    def _link_op1(self, design, stack, width):
        """OP 1's stock and jaws on their parameters, before the later stacks that follow the part. Returns lines
        for the message."""
        from . import fusion_move, fusion_stack
        notes = []
        if not getattr(self, '_block_linked', False) and self._grip()['type'] != nm.GRIP_FIXTURE:
            notes = fusion_move.link_op1(design, self._op_shift('op1'))
            self._op1_linked = not notes
        notes += fusion_move.link_jaws(design, fusion_stack.jaw_slides(design, self.lib, stack, width, 'op1'))
        return ('\n' + '\n'.join(notes)) if notes else ''

    def _link_parameters(self, design, op1):
        """Prep and each later op with a stack gets parameters that move it and open its jaws later. op1: OP 1 has
        its own already (_link_op1). Returns lines for the message."""
        from . import fusion_move, fusion_stack
        shifts, bases, jaws, notes = {}, {}, {}, []
        for key, st in self.extra_placed.items():
            if key not in self.widths or not st.get('fixture'):
                continue                               # left out of place, or its stack is gone from the library
            try:
                turn = fusion_stack.held_turn(design, self.lib, st, self.widths[key], key, self.held_frames[key])
            except Exception as ex:
                trail.step('parameters: {} not read ({})'.format(key, ex))
                turn = None
            if turn is None:
                notes.append('{} has no X, Y and Z parameters (two vises, or its files changed): use Adjust '
                             'position.'.format('Prep' if key == 'prep' else qo.name(qo.number(key))))
                continue
            shifts[key], bases[key] = self._op_shift(key), turn
            jaws[key] = fusion_stack.jaw_slides(design, self.lib, st, self.widths[key], key)
        notes += fusion_move.link(design, shifts, bases, op1, jaws)
        self._recut = self.built and moves.recut(self.last_rec.get('softjaw'), self._op_shift('op2'), self.gaps.get('op2'))
        return ('\n' + '\n'.join(notes)) if notes else ''

    def _fits_hint(self, stock_w, ratio, round_=False):
        """Which stacks on this machine could hold a stock this wide."""
        fits = []
        for st in self.lib.stacks_for(self._machine()['id']):
            if not st.get('jaws'):
                fits.append(st['name'])
                continue
            if not round_ and (self.lib.item(st['fixture']) or {}).get('kind') == nm.CHUCK:
                continue
            g = nm.grip_of(self.lib.item(st['jaws']['urn']))
            if g['type'] == nm.GRIP_DOVETAIL and self._edge_grip():
                g = {'type': nm.GRIP_FLAT}
            try:
                if g['type'] == nm.GRIP_DOVETAIL:
                    om.size_dovetail(stock_w, g, ratio, self.lib.clamp_range(st))
                else:
                    om.check_flat_clamp(stock_w, self.lib.clamp_range(st))
                fits.append(st['name'])
            except ValueError:
                pass
        return ('Stacks that fit: ' + ', '.join(fits) + '.') if fits else 'No stack on this machine fits.'

    def _fmt(self, cm):
        txt = self.um.formatInternalValue(cm, self.um.defaultLengthUnits, True)
        try:                                     # 0.602874 in -> 0.6029 in
            num, unit = txt.split(' ', 1)
            return '{} {}'.format(('{:.4f}'.format(float(num))).rstrip('0').rstrip('.'), unit)
        except ValueError:
            return txt

    def _readout(self, res):
        o, plan, t, (lo, hi), msg, dv = res
        sx, sy, sz = plan.size
        shape = getattr(plan, 'shape', 'box')
        if shape == 'cyl':
            first = 'Bar  Ø{} × {} ({})'.format(self._fmt(plan.diameter), self._fmt(plan.length),
                                                'lying along X' if plan.axis == 'x' else 'standing')
        elif shape == 'solid':
            first = 'Stock from solid  {} × {} × {}'.format(self._fmt(sx), self._fmt(sy), self._fmt(sz))
        else:
            first = 'Stock  {} × {} × {}'.format(self._fmt(sx), self._fmt(sy), self._fmt(sz))
        on_fixture = getattr(dv, 'on_fixture', False)
        if on_fixture:
            first = 'Raw block  {} × {} × {}'.format(self._fmt(sx), self._fmt(sy), self._fmt(sz + dv.facing))
        lines = [first,
                 'Part   {} × {} × {}'.format(self._fmt(hi[0] - lo[0]), self._fmt(hi[1] - lo[1]),
                                              self._fmt(hi[2] - lo[2]))]
        if on_fixture:
            lines.append('Top stock {}   Part to fixture top {}'.format(
                self._fmt(plan.face_top), self._fmt(plan.face_bottom - dv.depth)))
            lines.append('Prep faces {}, then cuts a {} wide dovetail, {} tall{}'.format(
                self._fmt(dv.facing), self._fmt(dv.width), self._fmt(dv.depth),
                ', with the pin slot' if dv.pin_x else ''))
            lines.extend('⚠ ' + w for w in dv.warnings)
        elif dv:
            lines.append('Top stock {}   Under part (above flats) {}'.format(
                self._fmt(plan.face_top), self._fmt(plan.face_bottom - dv.depth)))
            lines.append('Dovetail {} wide ({:.0%}), flats {}, {} deep'.format(
                self._fmt(dv.width), dv.width / sy, self._fmt(dv.flat), self._fmt(dv.depth)))
            lines.extend('⚠ ' + w for w in dv.warnings)
        else:
            lines += self._clamp_lines(plan)
        if not self.built:                            # a built job's OP 1 keeps the WCS it has
            lines.append('OP 1 WCS: {} (set in Machine)'.format(
                WCS_LABELS[qd.op1_wcs(self._machine(), self.qs_cfg)]))
        st = self._stack()
        clamp = self.lib.clamp_range(st) if st else None
        if clamp:
            lines.append('Jaws close on {} (these jaws clamp {:.1f}-{:.1f} mm, jaw position {})'.format(
                self._fmt(dv.width if dv else sy), clamp[0] * 10, clamp[1] * 10, st['jaws']['position']))
        for k in ['prep', 'op1'] + [k_ for _, k_ in self._later()]:
            if self._op_shift(k):
                lines.append('{} shifted {}'.format('Prep' if k == 'prep' else qo.name(qo.number(k)),
                                                    self._shift_text(self._op_shift(k))))
        for k in (['prep'] if dv else []) + ['op1'] + [k_ for _, k_ in self._later()]:
            own = self._library_stack(k)
            if self._jaw_change(k, own):
                lines.append('{} jaws for this job: {}'.format('Prep' if k == 'prep' else qo.name(qo.number(k)),
                                                               jc.text(self.lib, own, self._jaw_change(k, own))))
        for k, gap in getattr(self, 'gaps', {}).items():
            lines.append('{} jaw gap {}'.format(qo.name(qo.number(k)), self._fmt(gap)))
        used = [s for s in [st] + [self._extra_stack(k) for _, k in self._later()] if s]
        for note in dict.fromkeys(self.lib.range_note(s) for s in used):
            if note:
                lines.append('⚠ ' + note)
        if msg:
            lines.append('⚠ ' + msg)
        if getattr(self, 'fit_error', None):
            lines.append('✖ ' + self.fit_error)
        if getattr(self, 'op_error', None):
            lines.append('✖ ' + self.op_error)
        lines += ['⚠ ' + w for w in getattr(self, 'gap_warnings', [])]
        if self.built and moves.recut(self.last_rec.get('softjaw'), self._op_shift('op2'), self.gaps.get('op2')):
            lines.append('⚠ OP 2 has moved since its soft jaws were cut: run Soft Jaws again after Build.')
        problems = [ln for ln in lines if ln.startswith('✖') or
                    (ln.startswith('⚠') and not (msg and ln == '⚠ ' + msg))]
        self.inputs.itemById('readout').text = '\n'.join(ln for ln in lines if ln not in problems)
        self._status(problems)

    def _clamp_lines(self, plan):
        """Stock on top and under the part, how much of it flat jaws grip, and a warning when they
        grip more than there is. OP 1 only: later ops' jaws are placed on the part, not on stock."""
        under = 'Top stock {}   Under the part {}'.format(self._fmt(plan.face_top), self._fmt(plan.face_bottom))
        st = self._stack()
        got = self.lib.clamp_stock(with_shift(st, self._op_shift('op1')) if st else st)
        if not got or got[0] <= 0:
            return [under]
        grip, measured = got
        clear = qd.get(self.qs_cfg)['op1_clear_cm']   # Settings > Defaults
        lines = ['{} (jaws grip {}{})'.format(under, self._fmt(grip),
                                              ' + {} clearance'.format(self._fmt(clear)) if clear > 0 else '')]
        if not measured:
            jaw = self.lib.item(st['jaws']['urn'])
            lines.append('{} is this machine\'s Jaws grip number.{}'.format(
                self._fmt(grip), ' To use the jaw\'s own, open {} and click Register again.'.format(jaw['name'])
                if jaw['kind'] == nm.HARD_JAW else ''))
        warn = om.clamp_warning(plan.face_bottom, grip, self._mode(), self._axis(), self._fmt, clear)
        return lines + (['⚠ ' + warn] if warn else [])

    def _status(self, problems):
        """Problems show above the collapsed Result, so nothing important is hidden."""
        stl = self.inputs.itemById('status')
        if stl is not None:
            stl.text = '\n'.join(problems)
            stl.isVisible = bool(problems)
            try:                                      # tall enough to read without scrolling
                stl.numRows = max(1, min(6, sum(1 + len(p) // 55 for p in problems)))
            except Exception:
                pass

    # ---------------------------------------------------------- events

    def changed(self, inp):
        if inp.id in ('stock_mode', 'cyl_axis'):
            self._stock_visibility()
        elif inp.id in ('fx', 'fy', 'fz', 'cdia', 'clen') or inp.id.endswith('_gap'):
            # Typed by the user (not QuickStack's own fill): keep it. 0 goes back to following the part.
            val = adsk.core.ValueCommandInput.cast(inp).value
            if val <= 0:
                self._manual.discard(inp.id)
            elif abs(val - self._filled.get(inp.id, -1.0)) > 1e-9:
                self._manual.add(inp.id)
        elif inp.id == 'machine':
            self._machine_changed()
            self._dv_visibility()
        elif inp.id.endswith('_adj'):
            self._shift_visibility()
        elif inp.id.endswith('_offset'):
            now = self._op1_offset() if inp.id == 'op1_offset' else self._op_offset(inp.id[:-len('_offset')])
            if now != self._filled.get(inp.id):        # picked by the user, not filled in by QuickStack
                self._manual.add(inp.id)
            if inp.id == 'op1_offset':
                self._follow_offsets()
        elif inp.id[-3:] in JAW_IDS:
            self._jaws_picked(inp.id[:-3])
            self._dv_visibility()                      # dovetail jaws: Grip, DT % and Prep
            self._tpl_visibility()                     # soft jaws: Jaw gap and Jaw cut
        elif inp.id == 'op1grip':
            self._dv_visibility()
        elif inp.id.endswith(('_mc', '_fx')):
            key = inp.id[:-3]
            if inp.id.endswith('_mc'):                 # the same fixture on the other machine, if it fits there
                was = self.lib.stack((self._jaw_now.get(key) or (None,))[0])
                self._fill_fixtures(key, (was or {}).get('fixture'))
            self._stack_picked(key)
        elif inp.id == 'stack' or inp.id.startswith('stack_'):
            self._stack_picked('op1' if inp.id == 'stack' else inp.id[len('stack_'):])
        elif inp.id == 'op_count' or inp.id.endswith('_pose'):
            self._tpl_visibility()
        elif (inp.id.endswith('_face') and inp.id != 'face') or (inp.id.endswith('_xedge') and inp.id != 'xedge'):
            key, kind = (inp.id[:-len('_face')], 'face') if inp.id.endswith('_face') else \
                (inp.id[:-len('_xedge')], 'edge')
            try:
                sel = adsk.core.SelectionCommandInput.cast(inp)
                if sel.selectionCount == 0:            # cleared: forget it (back to saved / none)
                    self.__dict__.setdefault('_op_picks', {}).pop((key, kind), None)
                edge = self.inputs.itemById(key + '_xedge')
                if kind == 'face' and sel.selectionCount == 1 and edge is not None and edge.selectionCount == 0:
                    edge.hasFocus = True
                if kind == 'edge':
                    self._tpl_visibility()             # Last X along shows only while the box is empty
            except Exception:
                pass
        elif inp.id.endswith('_wcs'):
            key = inp.id[:-len('_wcs')]                # picked by the user (not QuickStack's own fill): keep it
            if self._op_wcs(key) != self._filled_wcs.get(key):
                self._own_wcs.add(key)
        elif inp.id.endswith('_xkeep'):
            # Ticked or not, the box is empty: forget any edge remembered from earlier in this
            # dialog, so the tick box decides (saved edge or the usual way round).
            self.__dict__.setdefault('_op_picks', {}).pop((inp.id[:-len('_xkeep')], 'edge'), None)
        elif inp.id == 'face':
            # Like Fusion's own commands: once the face is picked, go straight to X along.
            try:
                face = adsk.core.SelectionCommandInput.cast(inp)
                edge = self.inputs.itemById('xedge')
                if face.selectionCount == 1 and edge.selectionCount == 0:
                    edge.hasFocus = True
            except Exception:
                pass
        self.refresh()

    def refresh(self):
        """Update the Result readout for the current inputs."""
        if self._building:
            return
        try:
            self._readout(self.compute(strict=False))
        except Exception as ex:
            self.inputs.itemById('readout').text = '✖ {}'.format(ex)
            self._status(['✖ {}'.format(ex)])

    def _clear_cg(self):
        if self.cg is not None:
            try:
                self.cg.deleteMe()
            except Exception:
                pass
            self.cg = None

    def preview(self, args):
        trail.step('preview: compute')
        o, plan, t, _, _, _ = self.compute(strict=False)
        m = adsk.core.Matrix3D.create()
        m.setWithArray(o.matrix16(t))
        # Show it where the job's stock is now (in the vise), not at the job origin, where the part
        # ended up buried in the plate and looked like it had disappeared.
        base = _stock_place(self.design)
        shown = _mat(_mul4(_rows(base), _rows(m)))   # base x m, worked out here (not transformBy)
        trail.step('preview: moving part')
        _unground(self.part)
        self.part.transform2 = shown
        self._shown = shown.copy()        # where the part is on screen: picks are made against this
        self._clear_cg()
        try:
            trail.step('preview: stock graphics ({})'.format(getattr(plan, 'shape', 'box')))
            body = _temp_stock(plan, self._solid(), m)
            adsk.fusion.TemporaryBRepManager.get().transform(body, base)
            self.cg = self.design.rootComponent.customGraphicsGroups.add()
            cgb = self.cg.addBRepBody(body)
            try:
                cgb.color = adsk.fusion.CustomGraphicsSolidColorEffect.create(
                    adsk.core.Color.create(201, 162, 39, 255))
                cgb.setOpacity(0.25, True)
            except Exception:
                pass
        except Exception:
            pass

    def destroy(self):
        self._clear_cg()

    def execute(self):
        self._picks_frozen = None
        try:
            res = self.compute()
        except ValueError as ex:
            if getattr(self, 'fit_error', None):
                self._clear_cg()
                _ui().messageBox('Nothing was built: the selected stack can\'t hold this stock.\n\n{}\n\n'
                                 'Run Build Job again and pick a stack that fits.'.format(ex), 'QuickStack')
                return
            if getattr(self, 'op_error', None):
                self._clear_cg()
                _ui().messageBox('Nothing was built.\n\n{}'.format(ex), 'QuickStack')
                return
            raise
        # Fusion can ask for the inputs to be checked again while this runs. By then the part has moved and
        # let go of the picked face, so measuring it again would give OP 2 and later the wrong size.
        self._building = True
        measured = (self._last_o, self._last_extents)
        # Read the picked faces and edges now, before anything moves (see _op_pick).
        self._picks_frozen = {(k, kind): self._op_pick(k, kind) for k in qo.all_later_keys()
                              for kind in self._OP_PICKS}
        o, plan, t, _, _, dv = res
        design, root = self.design, self.design.rootComponent
        self._clear_cg()

        from . import fusion_stack, fusion_setup
        setups = fusion_setup.has_setups(_app())
        stock_occ = _top_occ(design, STOCK_NAME)
        shape = getattr(plan, 'shape', 'box')
        keep_solid = False
        if setups and stock_occ is not None and shape == 'solid':
            names = {sk.name for sk in stock_occ.component.sketches}
            was_solid = not names & {'Stock outline', 'Stock section (dovetail)', FIXTURE_SKETCH, BLOCK_SKETCH,
                                     'Stock bar'}
            same_o = self.saved_o is not None and all(
                abs(a - b) < 1e-6 for r1, r2 in zip(self.saved_o.rows, o.rows) for a, b in zip(r1, r2))
            if not (was_solid and same_o):
                _ui().messageBox('Nothing was changed.\n\nA stock from a solid can only be kept as it is on a '
                                 'job with setups (same solid, same orientation): changing it would replace the '
                                 'stock body the setups use. Start a new job for that.', 'QuickStack')
                return
            keep_solid = True
        # Check BEFORE changing anything: a stock body that setups use must never be deleted
        # (a setup left pointing at deleted bodies takes Fusion down).
        # A dovetail block from before 0.53.4 can't move on its fixture: kept as it is while setups use it.
        old_block = getattr(dv, 'on_fixture', False) and stock_occ is not None and \
            any(sk.name == FIXTURE_SKETCH for sk in stock_occ.component.sketches)
        if setups and old_block and self._op_shift('op1'):
            _ui().messageBox('Nothing was changed.\n\nThis job\'s dovetail block was made by an older QuickStack and '
                             'can\'t be shifted in OP 1 without replacing the stock body your setups use. Untick '
                             'Adjust position in OP 1, or start a new job.', 'QuickStack')
            return
        if setups and stock_occ is not None and shape != 'solid' and not _can_resize(design, plan, dv):
            _ui().messageBox('Nothing was changed.\n\nThis would replace the stock body your setups use '
                             '(the stock shape or dovetail changed). Keep the same stock shape here, or start '
                             'a new job for a different shape.', 'QuickStack')
            return
        # Same OP 1 stack as last time: keep its pieces and move them (jaws to the new stock), so
        # OP 1's fixtures keep pointing at bodies that exist.
        try:
            old_stack_id = json.loads(design.attributes.itemByName(ATTR, 'job').value).get('stack')
        except Exception:
            old_stack_id = None
        cur_stack = self._stack()
        self.op1_kept = bool(cur_stack and old_stack_id == cur_stack.get('id')
                             and fusion_stack._group(design, create=False, key='op1') is not None)
        # A stack that has to be built needs all its fixtures: check BEFORE the old one is taken out.
        if cur_stack and not (self.op1_kept and fusion_stack.placed_pieces(design, self.lib, cur_stack, 'op1')):
            problem = fusion_stack.stack_problem(self.lib, cur_stack)
            if problem:
                _ui().messageBox('Nothing was changed: the OP 1 stack "{}" can\'t be placed.\n\n{}\n\nThen run '
                                 'Build Job again, or pick another stack.'.format(cur_stack['name'], problem),
                                 'QuickStack')
                return
        from . import fusion_move
        fusion_move.unlink(design, keep=True)    # the stacks stay where the parameters put them
        m_part = adsk.core.Matrix3D.create()
        m_part.setWithArray(o.matrix16(t))
        # Only what changed is done again: each of these steps makes Fusion work the whole job out.
        same_stock = self.built and dv is None and _stock_same(design, self.part, plan, m_part)
        same_op1 = self._op1_same(design, cur_stack, self._grip_width(plan, dv)) if same_stock and self.op1_kept else None
        if not self.op1_kept:
            # Different stack (or none): the old one is only hidden for now, as setups still use it.
            if setups:
                fusion_stack.retire_stack(design, 'op1')
            else:
                fusion_stack.remove_stack(design, 'op1')
        if same_op1:
            trail.step('OK: OP 1 left as it is, nothing about it changed')
        else:
            trail.step('OK: freeing the stock from the OP 1 stack')
            fusion_stack.unjoint_stock(design)   # same stock body, back at the origin to resize
            # The part goes along on its joint. If it didn't, do it all.
            same_stock = same_stock and _matrix_close(self.part.transform2, m_part)
        resized = same_stock
        if same_stock:
            trail.step('OK: stock and part left as they are')
        else:
            trail.step('OK: removing old part seat')
            _remove_seat(design, self.part)     # old joint goes before the stock it points at
        if same_stock:
            pass
        elif stock_occ is not None and shape != 'solid' and (setups or not old_block):
            trail.step('OK: resizing stock in place ({})'.format(shape))
            try:
                resized = _resize_stock(design, plan, dv)
            except Exception as ex:
                trail.step('stock resize failed ({})'.format(ex))
                resized = False
        if keep_solid:
            trail.step('OK: stock from solid kept (setups use it)')
        elif not resized:
            if setups and stock_occ is not None:
                _ui().messageBox('The stock could not be resized in place, and it was not replaced (your '
                                 'setups use it). Some steps had already run: press Undo (Ctrl/Cmd+Z) to get the '
                                 'job back as it was, then check the stock size and try again.\n\n'
                                 'Log: {}'.format(trail.PATH), 'QuickStack')
                return
            trail.step('OK: building stock ({})'.format(shape))
            _build_stock(design, plan, dv, self._solid(), m_part)
        self._block_linked = self._op1_linked = False
        self._stock_how = ('' if same_stock else '\nStock resized in place: toolpath picks on it are kept.' if resized else
                           '\nStock from solid kept as it is.' if keep_solid else '')

        # Place the part with a rigid joint (timeline feature) instead of moving the occurrence:
        # an occurrence move only sticks if Fusion captures it, and here it didn't.
        m, err, moved = m_part, None, True
        if not same_stock:
            trail.step('OK: seating part in stock')
            err = _seat_part(design, self.part, o, t, m)
            _recompute(design)
            moved = err is None and _matrix_close(self.part.transform2, m)

        machine = self._machine()
        rule = self._rule()
        stack = self._stack()
        job = {'machine': machine['id'], 'machine_name': machine['name'], 'stock_rule': rule.to_dict(),
               'orientation': [list(r) for r in o.rows], 'stock_cm': list(plan.size),
               'face_top_cm': plan.face_top, 'face_bottom_cm': plan.face_bottom,
               'stack': stack['id'] if stack else None, 'stack_name': stack['name'] if stack else None,
               'stack_prep': (self._extra_stack('prep') or {}).get('id'),
               'dovetail': {'width_cm': dv.width, 'depth_cm': dv.depth, 'flat_cm': dv.flat} if dv else None,
               'stock_spec': self._stock_spec(),
               'op1_grip': 'edge' if self._grip().get('edge_of') == 'dovetail' else 'dovetail',
               'dv_pct': self.inputs.itemById('dvpct').value,
               'op1_offset': self._op1_offset(), 'op1_turn': qo.TURNS[self._op_turn('op1')],
               'op_count': self._op_count()}
        # Every op's fields, also past the count: lowering Setups and raising it again brings them back.
        for k in qo.all_later_keys():
            job.update({'stack_' + k: (self._extra_stack(k) or {}).get('id'),
                        # An op this job doesn't have yet: its machine's default, unless picked.
                        k + '_wcs': self._op_wcs(k) if qo.number(k) <= self._op_count() or k in self._own_wcs
                        else None,
                        k + '_offset': self._op_offset(k), k + '_pose': self._op_pose(k),
                        k + '_turn': qo.TURNS[self._op_turn(k)],
                        k + '_grip': self._op_value(k, '_grip'),
                        k + '_face_n': list(self._op_face_normal(k) or []) or None,
                        k + '_x_dir': list(self._op_x_dir(k) or []) or None})
            if qo.number(k) <= self._op_count():       # past the count: the saved gap stays (kept below)
                job.update({k + '_gap': self.gaps.get(k),
                            k + '_gap_set': k in self.gaps and k + '_gap' in self._manual})
        for k in ['prep', 'op1'] + qo.all_later_keys():
            job[k + '_shift'] = list(self._op_shift(k) or []) or None
            job[k + '_jaws'] = self._jaw_change(k, self._library_stack(k))
        # Keep what other commands saved on the job (Soft Jaws' depth, tool and gap).
        try:
            prev = json.loads(design.attributes.itemByName(ATTR, 'job').value)
        except Exception:
            prev = {}
        for key, val in prev.items():
            if key not in job and not key.endswith('_raise'):     # now part of the op's _shift
                job[key] = val
        if 'softjaw' not in job:                  # New From Job: the parent's Soft Jaws settings
            try:
                sj = newfrom.soft_jaw_settings(json.loads(design.attributes.itemByName(ATTR, 'seed').value))
                if sj:
                    job['softjaw'] = sj
            except Exception:
                pass
        design.attributes.add(ATTR, 'job', json.dumps(job))
        try:
            from . import fusion_templates as ft
            from .fusion_register import load_config, save_config
            choices = self._tpl_choices()
            ft.save_job_choices(design, choices)
            cfg = load_config()
            cfg['templates'] = qd.last_templates(choices, cfg)
            save_config(cfg)
        except Exception as ex:
            trail.step('templates: choices not saved ({})'.format(ex))

        stack_note, stack_err = '', None
        if stack and moved:
            if not getattr(dv, 'on_fixture', False):       # there the block moves, not where it's held
                stack = with_shift(stack, self._op_shift('op1'))
            try:
                trail.step('OK: placing stack {}'.format(stack['name']))
                res = same_op1
                if self.op1_kept and not same_op1:
                    try:
                        res = fusion_stack.reposition_stack(design, self.lib, stack,
                                                            self._grip_width(plan, dv),
                                                            dv.depth if dv else self._grip().get('depth_cm', 0.0), key='op1')
                    except Exception as ex:
                        trail.step('op1 move failed ({}), rebuilding'.format(ex))
                        res = None
                    if res is None:
                        problem = fusion_stack.stack_problem(self.lib, stack)
                        if problem:                    # moving it failed, and it can't be built again
                            raise RuntimeError(problem + '\nThe old stack was not taken out, but it may not be '
                                                         'in the right place. Press Undo (Ctrl/Cmd+Z) to get the '
                                                         'job back as it was.')
                        self.op1_kept = False
                        if setups:
                            fusion_stack.retire_stack(design, 'op1')
                        else:
                            fusion_stack.remove_stack(design, 'op1')
                if res is None:
                    res = fusion_stack.place_stack(design, self.lib, stack,
                                                   self._grip_width(plan, dv),
                                                   dv.depth if dv else self._grip().get('depth_cm', 0.0))
                stack_note = '\nStack "{}": jaws {} {}.'.format(
                    stack['name'], 'opened' if res['slide'] < 0 else 'closed', self._fmt(abs(res['slide'])))
                if res.get('span'):
                    stack_note += ' Two vises {} apart{}.'.format(
                        self._fmt(res['span']),
                        '; stock only {} long, check it reaches both'.format(self._fmt(plan.size[0]))
                        if plan.size[0] < res['span'] else '')
                if self._across_note('OP 1', res):
                    stack_note += '\n' + self._across_note('OP 1', res)
                self._op1_stock_frame = res['occ']['stock']
                if getattr(dv, 'on_fixture', False):
                    stack_note += self._place_block(design, plan, dv)
                if same_op1:
                    self._op1_linked = True
                else:
                    stack_note += self._link_op1(design, stack, self._grip_width(plan, dv))
            except Exception as ex:
                from . import __version__
                stack_err = '{}\n\nQuickStack {}, last step: {}'.format(ex, __version__, trail.LAST[0])
        sx, sy, sz = plan.size
        if not moved:
            _ui().messageBox(
                'The stock was built, but the part did not end up where the preview put it.\n'
                'Details (for the log):\n\n{}\nwanted  {}\nactual  {}'.format(
                    err or '', _fmt_matrix(m), _fmt_matrix(self.part.transform2)) + '\n' + NOT_SAVED_YET,
                'QuickStack')
            return
        if stack_err:
            _ui().messageBox('Part and stock are placed, but the stack failed:\n\n'
                             + stack_err + '\n' + NOT_SAVED_YET, 'QuickStack')
            return

        self._last_o, self._last_extents = measured
        extra_note = self._place_extra_stacks(design, plan, dv) if moved and not stack_err else ''
        extra_note += self._link_parameters(design, self._op1_linked)
        # One save for the stock and every stack, before the setups: making those has crashed Fusion.
        trail.step('OK: saving before the setups')
        saved_where = self._save_so_far(design, 'QuickStack: stock and stacks', self.op1_kept and
                                        all(self.kept.get(k) for k in self.extra_placed))
        # Read the dialog now: finish() may run after it has closed.
        op_count, op1_off = self._op_count(), self._op1_offset()
        op_choices = [(n, k, self._op_wcs(k), self._op_offset(k),
                       qo.pose_signature(self._op_pose(k), self._op_turn(k), self._op_face_normal(k),
                                         self._op_x_dir(k)))
                      for n, k in self._later()]

        prep_choice = self._tpl_choices()['prep']
        new_stacks = [k for k in self.extra_placed if not self.kept.get(k)]
        if stack and not self.op1_kept:
            new_stacks.append('op1')

        def finish():
            setup_note, where = '', saved_where
            try:
                from . import fusion_setup
                fixtures = fusion_stack.workholding_occurrences(design)
                placed = getattr(self, 'extra_placed', {})
                mach_url = lambda st: (self.lib.machines.get(st['machine'], {}) or {}).get('fusion_machine', '')
                trail.step('OK: building setups')
                last_rec = getattr(self, 'last_rec', None) or {}
                kept = getattr(self, 'kept', {})
                later = []
                for n, k, wcs, offset, sig in op_choices:
                    saved_off = last_rec.get(k + '_offset')
                    was = op2_offset(saved_off) if saved_off is not None else qo.default_offset(n)
                    saved_wcs = last_rec.get(k + '_wcs')   # unknown (older job): leave the WCS alone
                    later.append(fusion_setup.later_op(
                        n, fixtures=fusion_stack.workholding_occurrences(design, k),
                        machine_url=mach_url(placed[k]) if k in placed else None,
                        soft=_soft_stack(self.lib, placed.get(k)), kept=kept.get(k, False),
                        wcs=wcs, offset=offset, offset_changed=offset != was,
                        # A new WCS choice, or the part sitting another way (Sits on, Turn, face,
                        # X along): WCS axes from the job don't follow a re-posed stack.
                        wcs_changed=(saved_wcs is not None and op2_wcs(saved_wcs) != wcs) or
                        (self.built and qo.saved_signature(last_rec, k) != sig),
                        axes=getattr(self, 'held_axes', {}).get(k),
                        turned=k in getattr(self, 'turned', ())))
                res = fusion_setup.build_setups(_app(), self.part, _top_occ(design, STOCK_NAME), fixtures,
                                                dovetail=dv is not None,
                                                prep_facing=getattr(dv, 'facing', 0.0),
                                                prep_zero=qd.prep_zero(
                                                    machine, self.lib.machines.get((placed.get('prep') or {}).get(
                                                        'machine')), op1_off, self.qs_cfg),
                                                machine_url=machine.get('fusion_machine', ''),
                                                prep_fixtures=fusion_stack.workholding_occurrences(design, 'prep'),
                                                prep_machine_url=mach_url(placed['prep']) if 'prep' in placed else None,
                                                op1_kept=getattr(self, 'op1_kept', False),
                                                prep_kept=getattr(self, 'prep_kept', False),
                                                op1_wcs=qd.op1_wcs(machine, self.qs_cfg),
                                                op1_offset=op1_off,
                                                op1_offset_changed=op1_off != op1_offset(last_rec.get('op1_offset')),
                                                later=later, op_count=op_count)
                if getattr(dv, 'on_fixture', False) and 'prep' not in placed:
                    res['Prep'] = res.get('Prep', []) + ['Pick a Prep stack to hold the raw block.']
                if dv is not None and not getattr(dv, 'on_fixture', False) and 'Prep' in res:
                    try:
                        from . import fusion_prep
                        from .fusion_register import load_config
                        cfg = load_config()
                        cam = fusion_setup._cam(_app())
                        prep = fusion_setup.find_setup(cam, fusion_setup.PREP_NAME)
                        if prep is not None:
                            trail.step('OK: filling prep template')
                            path, url = qd.prep_source(prep_choice, cfg)
                            res['Prep'] = res['Prep'] + fusion_prep.fill_prep(
                                cam, prep, _top_occ(design, STOCK_NAME), dv,
                                path, qd.generate(cfg), stock_kept=resized, template_url=url,
                                no_template=qd.PREP_NONE == (qd.get(cfg)['prep_from'] if prep_choice == qd.TPL_PARENT
                                                              else prep_choice))
                    except Exception as ex:
                        res['Prep'] = res['Prep'] + ['Prep toolpaths not filled: {}'.format(ex)]
                zero_line = None
                try:
                    from . import fusion_softjaw
                    soft = _soft_stack(self.lib, placed.get('op2'))
                    zero = fusion_softjaw.cutting_zero(design, self.lib, placed['op2']) if soft else None
                    unchecked = fusion_setup.zero_unchecked(zero)
                    made = fusion_setup.softjaw_setup_after_build(design, soft, zero)
                    if made is not None:
                        res[fusion_setup.SOFTJAW_SETUP_NAME] = made + ['Run Soft Jaws to cut the pocket.']
                    elif soft and not unchecked:
                        moved_zero = fusion_softjaw.follow_op2(design, self.lib, placed['op2'])
                        if moved_zero:
                            res[fusion_setup.SOFTJAW_SETUP_NAME] = moved_zero
                    if soft:
                        if unchecked:
                            told = fusion_softjaw.zero_later(design, self.lib, placed['op2'], always=False)
                        else:
                            told, zero_line = fusion_softjaw.touch_off(design, zero, always=False)
                        if told:
                            res.setdefault(fusion_setup.SOFTJAW_SETUP_NAME, []).extend(told)
                except Exception as ex:
                    fusion_setup.clear_api_error()
                    res[fusion_setup.SOFTJAW_SETUP_NAME] = ['Not made: {}. Soft Jaws will make it.'.format(ex)]
                setup_note = '\nSetups: ' + ', '.join(res)
                todo = [n for v in res.values() for n in v if n.startswith(('Run Soft Jaws', 'Prep toolpaths updated',
                                                                         'Template toolpaths added',
                                                                         'Toolpaths in '))]
                res = {k: [n for n in v if n not in todo] for k, v in res.items()}
                if todo:
                    setup_note += '\n\nNext:\n' + '\n'.join(todo)
                bad = {k: v for k, v in res.items() if v}
                if bad:
                    setup_note += '\n\nSetups need a look:\n' + '\n'.join(
                        '{}: {}'.format(k, n) for k, v in bad.items() for n in v)
                try:
                    trail.step('OK: program numbers and comments')
                    named = fusion_setup.name_programs(design)
                except Exception as ex:
                    named = ['Program numbers not filled in: {}'.format(ex)]
                try:
                    held = {k: placed.get(k) for k in ['prep'] + qo.all_later_keys()}
                    held['op1'] = stack
                    held['softjaw'] = held['op2'] if _soft_stack(self.lib, held['op2']) else None
                    named += fusion_setup.write_workholding(design, self.lib, held, zero_line=zero_line)
                except Exception as ex:
                    named.append('⚠ Workholding not written in the setup notes: {}'.format(ex))
                if named:
                    setup_note += '\n\n' + '\n'.join(named)
                trail.step('OK: hiding rigging')
                _hide_rigging(design)
                trail.step('OK: showing the first op')
                if qd.show_first_op(self.qs_cfg):
                    first = fusion_stack.show_first(design, new_stacks)
                    if first:
                        fusion_setup.activate_op(first)
                trail.step('OK: centering the view')
                _center_view(design)                   # before the save: the redraw after one is slow
                trail.step('OK: saving')
                where = _save(design, 'QuickStack: setups')
                trail.step('OK: save finished')
                trail.step(trail.BUILT)
            except Exception as ex:
                try:
                    from . import fusion_setup
                    fusion_setup.clear_api_error()
                except Exception:
                    pass
                if where == NOT_SAVED_YET:
                    try:
                        where = _save(design, 'QuickStack: stacks')
                    except Exception as ex2:
                        where = '\n⚠ NOT SAVED ({}). Save the job yourself.'.format(ex2)
                setup_note = ('\n\nSetups were not created: {}\nThe stock and stack are saved. In Manufacture, '
                              'try Setup > New Setup. If Fusion makes one, delete it and run Build Job '
                              'again (click OK) to add the setups.'.format(ex))
            _ui().messageBox('Stock {} × {} × {} on {}.{}{}{}'.format(
                self._fmt(sx), self._fmt(sy), self._fmt(sz + getattr(dv, 'facing', 0.0)), machine['name'],
                getattr(self, '_stock_how', '') + stack_note + extra_note, setup_note,
                where), 'QuickStack')
            if getattr(self, '_recut', False):         # on its own, so it isn't missed at the end of the list
                _warn_recut('Run Soft Jaws again before you cut the jaws or post OP 2.')

        from . import fusion_setup as _fs
        if _fs.has_setups(_app()):
            # Existing setups (with toolpaths): changing them inside this command has crashed
            # Fusion, so they're updated right after it closes.
            trail.step('OK: setups will be updated after the dialog closes')
            _fs.queue_call(finish)
        else:
            finish()


def _turned(old, new, tol=1e-4):
    """Do two frames (4x4) differ in direction, not just place?"""
    return any(abs(old[r][c] - new[r][c]) > tol for r in range(3) for c in range(3))


def _plate_dirs(design, key):
    """The X and Z directions, in the job, of the plate a placed stack sits on (None: no plate)."""
    from . import fusion_setup, fusion_stack
    try:
        jo = fusion_setup.stack_base_origin(fusion_stack.workholding_occurrences(design, key))
        a = jo.transform.asArray() if jo is not None else None
        return [a[0], a[4], a[8], a[2], a[6], a[10]] if a else None
    except Exception:
        return None


def _rows(mx):
    return [[mx.getCell(r, c) for c in range(4)] for r in range(4)]


def _mul4(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def _mat(rows):
    m = adsk.core.Matrix3D.create()
    m.setWithArray([v for row in rows for v in row])
    return m


def _stock_place(design):
    """Where the job's stock sits now (identity when there is none yet)."""
    occ = _top_occ(design, STOCK_NAME)
    try:
        if occ is not None and has_loose_block(design):       # it may sit off the middle of its fixture
            b = occ.component.bRepBodies.item(0).boundingBox
            by = adsk.core.Matrix3D.create()
            by.translation = adsk.core.Vector3D.create((b.minPoint.x + b.maxPoint.x) / 2.0,
                                                       (b.minPoint.y + b.maxPoint.y) / 2.0, 0)
            return _mat(_mul4(_rows(occ.transform2), _rows(by)))
        return occ.transform2.copy() if occ is not None else adsk.core.Matrix3D.create()
    except Exception:
        return adsk.core.Matrix3D.create()


def _soft_stack(lib, stack):
    try:
        return (lib.item(stack['jaws']['urn']) or {}).get('kind') == nm.SOFT_JAW
    except Exception:
        return False


SEAT_JO = 'FM_PartSeat'
SEAT_JOINT = 'QS Part to Stock'
SEAT_SKETCH = 'QS part seat'


def _remove_seat(design, part):
    root = design.rootComponent
    for j in list(root.joints):
        if j.name.startswith(SEAT_JOINT):
            j.deleteMe()
    comp = part.component
    for jo in list(comp.jointOrigins):
        if jo.name == SEAT_JO:
            jo.deleteMe()
    for sk in list(comp.sketches):
        if sk.name == SEAT_SKETCH:
            sk.deleteMe()


def _jo_axes(jo):
    """(x, z) of a joint origin after flip/angle, or None."""
    try:
        tr = jo.transform
        return ((tr.getCell(0, 0), tr.getCell(1, 0), tr.getCell(2, 0)),
                (tr.getCell(0, 2), tr.getCell(1, 2), tr.getCell(2, 2)))
    except Exception:
        return None


def _seat_origin(comp, p0, x_dir, z_dir, sketch_name=SEAT_SKETCH, jo_name=SEAT_JO):
    """Joint origin in `comp` at p0 (component cm) with the given X and Z, verified."""
    import math
    sk = comp.sketches.add(comp.xYConstructionPlane)
    sk.name = sketch_name
    lines = sk.sketchCurves.sketchLines
    P = lambda v: adsk.core.Point3D.create(*v)
    zl = lines.addByTwoPoints(P(p0), P(om.sub(p0, om.neg(z_dir))))
    xl = lines.addByTwoPoints(zl.startSketchPoint, P(om.sub(p0, om.neg(x_dir))))
    zl.isConstruction = xl.isConstruction = True
    sk.isVisible = False

    def add(flip, ang):
        inp = comp.jointOrigins.createInput(adsk.fusion.JointGeometry.createByPoint(zl.startSketchPoint))
        inp.zAxisEntity = zl
        inp.xAxisEntity = xl
        inp.isFlipped = flip
        inp.angle = adsk.core.ValueInput.createByString('{} deg'.format(ang))
        return comp.jointOrigins.add(inp)

    ok = lambda ax: ax and om.dot(ax[1], z_dir) > 0.999 and om.dot(ax[0], x_dir) > 0.999
    probe = add(False, 0)
    ax = _jo_axes(probe)
    if ax is None or ok(ax):
        probe.name = jo_name
        return probe, None
    bx, bz = ax
    probe.deleteMe()
    flip = om.dot(bz, z_dir) < 0
    by = om.cross(bz, bx)
    if flip:
        by = om.neg(by)
    ang = round(math.degrees(math.atan2(om.dot(x_dir, by), om.dot(x_dir, bx)))) % 360
    seen = []
    for a in (ang, (-ang) % 360):
        jo = add(flip, a)
        ax = _jo_axes(jo)
        if ok(ax):
            jo.name = jo_name
            return jo, None
        seen.append('flip={} angle={} gave {}'.format(flip, a, ax))
        jo.deleteMe()
    return None, 'Seat origin: base X={} Z={}; '.format(bx, bz) + '; '.join(seen)


def _seat_part(design, part, o, t, want):
    """Joint the part to FM_Stock so that its transform becomes `want`. Returns error or None."""
    root = design.rootComponent
    _remove_seat(design, part)
    stock = _top_occ(design, STOCK_NAME)
    stock_jo = next((j for j in stock.component.jointOrigins if j.name == nm.STOCK), None)
    # The part-space point and axes that must land on FM_Stock (world origin, X+, Z+):
    # p0 = R^T(-t); X and Z are the part directions that map to world X and Z.
    p0 = tuple(-(t[0] * o.x_p[k] + t[1] * o.y_p[k] + t[2] * o.z_p[k]) for k in range(3))
    seat, err = _seat_origin(part.component, p0, o.x_p, o.z_p)
    if seat is None:
        return err
    _unground(part)
    _recompute(design)
    one = seat.createForAssemblyContext(part)
    two = stock_jo.createForAssemblyContext(stock)

    def add(flip, ang):
        ji = root.joints.createInput(one, two)
        ji.setAsRigidJointMotion()
        ji.isFlipped = flip
        ji.angle = adsk.core.ValueInput.createByString('{} deg'.format(ang))
        joint = root.joints.add(ji)
        _recompute(design)
        return joint

    tried = []
    for flip in (False, True):
        for ang in (0, 180, 90, 270):
            try:
                joint = add(flip, ang)
            except Exception as ex:
                tried.append('flip={} angle={} failed: {}'.format(flip, ang, ex))
                continue
            got = part.transform2
            if _matrix_close(got, want):
                joint.name = SEAT_JOINT
                return None
            tried.append('flip={} angle={} [{}] gave {}'.format(flip, ang, _health(joint), _fmt_matrix(got)))
            joint.deleteMe()          # one joint at a time, or Fusion refuses the next
            _recompute(design)
            if 'conflict' in tried[-1].lower():
                break                 # same conflict every time; no point trying the rest
        else:
            continue
        break
    # Nothing matched: leave one joint so the result can be seen on screen.
    try:
        add(False, 0).name = SEAT_JOINT + ' (check)'
    except Exception:
        pass
    return 'No joint setting matched. {}\n'.format(_ground_state(part)) + '\n'.join(tried[:8])


def _unground(occ):
    for attr in ('isGrounded', 'isGroundToParent'):
        try:
            if getattr(occ, attr):
                setattr(occ, attr, False)
        except Exception:
            pass


def _ground_state(occ):
    out = []
    for attr in ('isGrounded', 'isGroundToParent'):
        try:
            out.append('{}={}'.format(attr, getattr(occ, attr)))
        except Exception as ex:
            out.append('{}=? ({})'.format(attr, ex))
    return 'Part: ' + ', '.join(out)


def _recompute(design):
    try:
        design.computeAll()
    except Exception:
        pass
    try:
        adsk.doEvents()
    except Exception:
        pass


def _health(joint):
    try:
        state = {0: 'healthy', 1: 'warning', 2: 'error'}.get(joint.healthState, str(joint.healthState))
        msg = joint.errorOrWarningMessage
        return state + (': ' + msg if msg else '')
    except Exception:
        return '?'


def _matrix_close(a, b, tol=1e-4):
    return all(abs(a.getCell(r, c) - b.getCell(r, c)) < tol for r in range(3) for c in range(4))


def _fmt_matrix(mx):
    return ' | '.join(' '.join('{:.4f}'.format(mx.getCell(r, c)) for c in range(4)) for r in range(3))


def _center_view(design):
    """Center the stack, stock and part in the window (not the whole machine), seen from above the active
    setup."""
    try:
        if _app().activeDocument == design.parentDocument:
            adsk.doEvents()                            # hidden stacks are gone from the view first
            from . import fusion_pictures, fusion_setup
            fusion_pictures.center_on_job(design, fusion_setup.active_axes())
    except Exception as ex:
        trail.step('view not centered ({})'.format(ex))


def _hide_rigging(design):
    """Turn off the lightbulb on every joint origin in the job (root, Part, Stock and inside each
    inserted fixture) and on QuickStack's joints. Returns how many were hidden."""
    root = design.rootComponent
    hidden = 0

    def off(entity):
        nonlocal hidden
        try:
            if entity.isLightBulbOn:
                entity.isLightBulbOn = False
                hidden += 1
        except Exception:
            pass

    for jo in root.jointOrigins:
        off(jo)
    for occ in root.allOccurrences:
        for jo in occ.component.jointOrigins:
            try:
                off(jo.createForAssemblyContext(occ))
            except Exception:
                off(jo)
    for j in root.joints:
        if j.name.startswith('QS '):
            off(j)
    return hidden


def _jobs_folder(app):
    """The jobs folder chosen in Settings, or None."""
    from .fusion_register import load_config
    fid = load_config().get('jobs_folder_id')
    if not fid:
        return None
    try:
        return app.data.findFolderById(fid)
    except Exception:
        return None


def _chosen_folder(app, design):
    """(folder, warning) for the folder another add-in chose for this job (new_job's folder_id):
    (None, '') when it chose none, (None, what to tell the user) when that folder can't be found."""
    chosen = design.attributes.itemByName(ATTR, FOLDER_ATTR)
    if chosen is None or not chosen.value:
        return None, ''
    try:
        folder = app.data.findFolderById(chosen.value)
    except Exception as ex:
        trail.step('Save: looking for the chosen folder failed ({})'.format(ex))
        from .fusion_setup import clear_api_error
        clear_api_error()                        # or the next call, finding the jobs folder, fails too
        folder = None
    if folder is None:
        trail.step('Save: chosen folder {!r} not found'.format(chosen.value))
        return None, ('\n⚠ The Fusion folder chosen for this job could not be found, so it was saved here '
                      'instead. Move it in the Data Panel if it belongs somewhere else.')
    return folder, ''


def local_jobs():
    """Local folder for jobs when 'Keep jobs local' is on in Settings, else None. None does NOT mean
    the cloud is fine: ask where_to_save for that."""
    from .fusion_register import load_config
    cfg = load_config()
    return cfg.get('local_folder') if cfg.get('local_jobs') and cfg.get('local_folder') else None


LOCAL_ATTR = 'local_only'        # job made with 'On this computer (never the cloud)' on


def where_to_save(design):
    """config_file.where_jobs_go for this job: (LOCAL, folder), (CLOUD, None) or (BLOCKED, why)."""
    from . import config_file
    from .fusion_register import load_config
    is_local = any(design.attributes.itemByName(ATTR, n) is not None for n in (LOCAL_ATTR, 'export_name'))
    try:
        in_cloud = design.parentDocument.dataFile is not None
    except Exception:
        in_cloud = False                             # never saved: no data file to ask about
    return config_file.where_jobs_go(load_config(), is_local, in_cloud)


def stays_local(design):
    """Fixtures go into this job as copies, not cloud links (also when it isn't clear where it goes)."""
    from . import config_file
    return where_to_save(design)[0] != config_file.CLOUD


UNSURE_ATTR = 'local_unsure'     # job made while the settings couldn't say where jobs go


def _may_stay_local():
    """(jobs are set to stay on this computer, the settings can't say). Both False: the cloud is fine."""
    from . import config_file
    from .fusion_register import load_config
    try:
        cfg = load_config()
        if cfg.get('local_jobs'):                    # also with no folder chosen yet
            return True, False
        return False, config_file.where_jobs_go(cfg)[0] != config_file.CLOUD
    except Exception:
        trail.step('Settings could not be read\n' + traceback.format_exc())
        return False, True


def _mark_local(design):
    """A new job remembers that it was made to stay on this computer, or that nobody could tell. With
    UNSURE_ATTR, each save asks the settings again and only goes to the cloud once they say so."""
    local, unsure = _may_stay_local()
    if local or unsure:
        design.attributes.add(ATTR, LOCAL_ATTR if local else UNSURE_ATTR, '1')


def _unmark_local(design):
    """Take a new job's mark off again: the design didn't become a job."""
    for n in (LOCAL_ATTR, UNSURE_ATTR):
        a = design.attributes.itemByName(ATTR, n)
        if a is not None:
            a.deleteMe()


def _save_block_missing():
    """Why a new job can't be started: it may have to stay on this computer, and Fusion's own Save isn't
    being checked. None when it's fine."""
    if not any(_may_stay_local()):
        return None
    try:
        from . import fusion_saveguard
        if fusion_saveguard.is_on():
            return None
    except Exception:
        trail.step('Save block could not be checked\n' + traceback.format_exc())
    return ('This job was not started. Jobs may have to stay on this computer, but QuickStack\'s cloud save block '
            'is not on, so Fusion\'s own Save could upload the job.\n\nStop and Run QuickStack (Utilities > '
            'Add-Ins), then try again.')


def _job_name(design):
    named = design.attributes.itemByName(ATTR, 'source_name')
    src = design.attributes.itemByName(ATTR, 'source_step')
    if named:
        return named.value
    return os.path.splitext(os.path.basename(src.value))[0] if src else 'QuickStack Job'


def _work_order_folder(design, jobs_folder=None):
    """Make (or find) this job's work order folder: its path, or None when it has no work order or
    Settings doesn't keep a folder for each one. ValueError when it can't be made."""
    from . import workorder
    from .fusion_register import load_config
    wo = design.attributes.itemByName(ATTR, 'work_order')
    top = workorder.root(load_config())
    if not (top and wo and wo.value):
        return None
    return workorder.make(jobs_folder or top, wo.value)


NOT_SAVED_YET = '\nThis Build was not saved. Press Undo (Ctrl/Cmd+Z) to get the job back as it was.'


def is_saved(design):
    """Has this job been saved before, so there's a version to go back to?"""
    try:
        return design.parentDocument.dataFile is not None or \
            design.attributes.itemByName(ATTR, 'export_name') is not None
    except Exception:
        return False


def _save(design, note):
    app = _app()
    try:
        doc = design.parentDocument                  # this job, even if another one is showing
    except Exception:
        doc = app.activeDocument
    from . import config_file
    if design.attributes.itemByName(ATTR, UNSURE_ATTR) is not None and _may_stay_local()[0]:
        design.attributes.add(ATTR, LOCAL_ATTR, '1')     # now the settings say so: for good
    where, folder = where_to_save(design)
    if where == config_file.BLOCKED:
        trail.step('Save: NOT saved: ' + folder)
        return '\n⚠ NOT SAVED. {}\nThe job is built and still open.'.format(folder)
    if where == config_file.LOCAL:
        # Never saved to the cloud: export the whole job as .f3d to the local folder, under a
        # name this job keeps, so two jobs with the same part name don't overwrite each other.
        from .names import safe_file_name
        folder = os.path.normpath(os.path.expanduser(folder))
        try:
            folder = _work_order_folder(design, folder) or folder
        except ValueError as ex:
            trail.step('Save: NOT saved: {}'.format(ex))
            return '\n⚠ NOT SAVED. {}\nThe job is built and still open.'.format(ex)
        a = design.attributes.itemByName(ATTR, 'export_name')
        if a and a.value and safe_file_name(a.value) == a.value:
            name = a.value
        else:
            base = safe_file_name(_job_name(design))
            name, n = base, 2
            # Jobs from before 0.30 already export under the plain name: keep using it.
            fresh = design.attributes.itemByName(ATTR, 'export_fresh') is not None
            while fresh and os.path.exists(os.path.join(folder, name + '.f3d')):
                name = '{} ({})'.format(base, n)
                n += 1
            design.attributes.add(ATTR, 'export_name', name)
        try:
            os.makedirs(folder, exist_ok=True)
        except Exception:
            return '\n⚠ The local jobs folder {} could not be made. Save the job yourself.'.format(folder)
        path = os.path.join(folder, name + '.f3d')
        trail.step('Save: exporting to {!r}'.format(path))
        em = design.exportManager
        try:
            ok = em.execute(em.createFusionArchiveExportOptions(path))
        except Exception:                        # the job is built: warn, don't fail Orient
            trail.step('Save: export refused\n' + traceback.format_exc())
            ok = False
            # Retry once under a plain-letters name (Fusion is pickier than Windows about names).
            plain = safe_file_name(''.join(c if (c.isascii() and (c.isalnum() or c in ' -_()')) else '_'
                                           for c in name))
            if plain != name:
                try:
                    path = os.path.join(folder, plain + '.f3d')
                    trail.step('Save: retrying as {!r}'.format(path))
                    ok = em.execute(em.createFusionArchiveExportOptions(path))
                    if ok is not False and os.path.exists(path):
                        design.attributes.add(ATTR, 'export_name', plain)
                except Exception:
                    trail.step('Save: retry refused\n' + traceback.format_exc())
                    ok = False
        if ok is False or not os.path.exists(path):
            return ('\n⚠ Fusion refused to export the job to {}. The job is built; save it yourself '
                    '(File > Export, .f3d).'.format(path))
        warning = config_file.synced_warning(folder)
        return '\nExported to {} ({}).{}'.format(path, 'not saved to Fusion\'s cloud' if warning else
                                                 'not saved to the cloud', '\n' + warning if warning else '')
    made = ''
    try:
        _work_order_folder(design)                   # the job is in the cloud, its posted files go here
    except ValueError as ex:
        made = '\n⚠ Work order folder not made. {}'.format(ex)
    if doc.dataFile is None:
        name = _job_name(design)
        folder, warning = _chosen_folder(app, design)
        folder = folder or _jobs_folder(app) or app.data.activeFolder or app.data.activeProject.rootFolder
        if doc.saveAs(name, folder, 'QuickStack job', '') is False:
            trail.step('Save: saveAs refused')
            return '\n⚠ NOT SAVED: Fusion refused to save "{}" in {}. Save it yourself.'.format(name, folder.name)
        return '\nSaved as "{}" in {}.'.format(name, folder.name) + warning + made
    if doc.save(note) is False:
        trail.step('Save: save refused')
        return '\n⚠ NOT SAVED: Fusion refused to save the job. Save it yourself.'
    return '\nSaved.' + made


def _set_param(design, name, cm, comment):
    params = design.userParameters
    p = params.itemByName(name)
    if p is None:
        p = params.add(name, adsk.core.ValueInput.createByReal(cm), design.unitsManager.defaultLengthUnits,
                       comment)
        p.isFavorite = name.startswith('Stock')        # starred: at the top of Change Parameters
    else:
        p.value = cm


def _temp_stock(plan, solid, m_part):
    """A temporary body of the planned stock in job coordinates (for the preview)."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    P = adsk.core.Point3D.create
    sx, sy, sz = plan.size
    shape = getattr(plan, 'shape', 'box')
    if shape == 'cyl':
        r = plan.diameter / 2.0
        if plan.axis == 'x':
            return tbm.createCylinderOrCone(P(-sx / 2, 0, r), r, P(sx / 2, 0, r), r)
        return tbm.createCylinderOrCone(P(0, 0, 0), r, P(0, 0, sz), r)
    if shape == 'solid' and solid is not None:
        body = tbm.copy(solid)
        tbm.transform(body, m_part)          # the solid is rigid with the part
        return body
    box = adsk.core.OrientedBoundingBox3D.create(P(0, 0, sz / 2.0), adsk.core.Vector3D.create(1, 0, 0),
                                                 adsk.core.Vector3D.create(0, 1, 0), sx, sy, sz)
    return tbm.createBox(box)


def _stock_same(design, part, plan, m_part):
    """Is the stock already this size, with the part sitting in it like this (m_part)? Plain bars and blocks."""
    from . import fusion_stack
    from . import xform as X
    try:
        stock = _top_occ(design, STOCK_NAME)
        if stock is None or not _can_resize(design, plan, None):
            return False
        want = dict(zip(('StockX', 'StockY', 'StockZ'), plan.size))
        if getattr(plan, 'shape', 'box') == 'cyl':
            want['StockDiameter'] = plan.diameter
        for name, cm in want.items():
            if abs(design.userParameters.itemByName(name).value - cm) > 1e-5:
                return False
        bb = stock.component.bRepBodies.item(0).boundingBox
        got = [getattr(bb.maxPoint, a) - getattr(bb.minPoint, a) for a in 'xyz']
        if any(abs(g - w) > 1e-3 for g, w in zip(got, plan.size)):
            return False
        if not any(j.name == SEAT_JOINT and j.healthState == 0 for j in design.rootComponent.joints):
            return False
        now = X.mul(X.inv(fusion_stack._m4(stock.transform2)), fusion_stack._m4(part.transform2))
        return X.close(now, _rows(m_part), 1e-4)
    except Exception as ex:
        trail.step('stock not compared ({})'.format(ex))
        return False


def _can_resize(design, plan, dv):
    """Would _resize_stock be able to keep the same stock body for this plan? (Same checks, no
    changes.) A stock that setups use must never be deleted, so Orient asks this first."""
    occ = _top_occ(design, STOCK_NAME)
    if occ is None:
        return False
    sketches = {sk.name: sk for sk in occ.component.sketches}
    shape = getattr(plan, 'shape', 'box')
    if shape == 'box':
        if getattr(dv, 'on_fixture', False):
            return bool({FIXTURE_SKETCH, BLOCK_SKETCH} & set(sketches)) and dv.same_dovetail(_saved_signature(occ.component))
        sk = sketches.get('Stock section (dovetail)' if dv is not None else 'Stock outline')
        if sk is None or FIXTURE_SKETCH in sketches or ('Stock section (dovetail)' in sketches) != (dv is not None):
            return False
        if dv is not None:
            return sk.sketchCurves.sketchLines.count == len(dv.profile(plan.size[2]))
        return True
    if shape == 'cyl':
        sk = sketches.get('Stock bar')
        return sk is not None and (abs(sk.transform.getCell(0, 2)) > 0.9) == (plan.axis == 'x')
    return False


def _square_outline(sk):
    """Hold the box stock outline square: its sides horizontal / vertical. The API's rectangle comes
    without those constraints, so a big size change (part re-oriented) let Fusion twist it. Also adds
    them to jobs made before this, even with the outline already twisted: which sides are horizontal
    is read from the StockX dimension, not from how they lie. True when the outline is fully held."""
    if sk.isFullyConstrained:
        return True
    sides = [l for l in sk.sketchCurves.sketchLines if not l.isConstruction]
    horiz = adsk.fusion.DimensionOrientations.HorizontalDimensionOrientation
    ends = next(({d.entityOne.entityToken, d.entityTwo.entityToken} for d in sk.sketchDimensions
                 if getattr(d, 'orientation', None) == horiz), None)
    first = next((k for k, l in enumerate(sides)
                  if {l.startSketchPoint.entityToken, l.endSketchPoint.entityToken} == ends), None)
    if len(sides) != 4 or first is None:
        return False
    cons = sk.geometricConstraints
    held = {c.line.entityToken for c in cons
            if isinstance(c, (adsk.fusion.HorizontalConstraint, adsk.fusion.VerticalConstraint))}
    for k, l in enumerate(sides):                               # the sides run round the rectangle
        if sk.isFullyConstrained:
            break
        if l.entityToken not in held:
            (cons.addHorizontal if (k - first) % 2 == 0 else cons.addVertical)(l)
    return sk.isFullyConstrained


def _resize_stock(design, plan, dv):
    """Resize the existing Stock body in place: same body, so setups and toolpath picks on the
    stock survive. Returns False (caller rebuilds) when the shape changed, the stock isn't
    sitting at the origin, or the new size didn't take."""
    occ = _top_occ(design, STOCK_NAME)
    if occ is None or not _matrix_close(occ.transform2, adsk.core.Matrix3D.create()):
        trail.step('stock resize: the stock is not at the origin')
        return False
    comp = occ.component
    sketches = {sk.name: sk for sk in comp.sketches}
    shape = getattr(plan, 'shape', 'box')
    sx, sy, sz = plan.size
    fixture = getattr(dv, 'on_fixture', False)
    if fixture:
        sk = sketches.get(FIXTURE_SKETCH) or sketches.get(BLOCK_SKETCH)
        if shape != 'box' or sk is None or not dv.same_dovetail(_saved_signature(comp)):
            return False
    elif shape == 'box':
        sk = sketches.get('Stock section (dovetail)' if dv is not None else 'Stock outline')
        if sk is None or FIXTURE_SKETCH in sketches or ('Stock section (dovetail)' in sketches) != (dv is not None):
            return False
    elif shape == 'cyl':
        sk = sketches.get('Stock bar')
        if sk is None:
            return False
        normal_x = abs(sk.transform.getCell(0, 2)) > 0.9       # bar sketch on YZ = lying along X
        if normal_x != (plan.axis == 'x'):
            return False
    else:
        return False                                            # solids are always re-copied
    if shape == 'box' and dv is None and not _square_outline(sk):
        trail.step('stock resize: could not add the horizontal / vertical constraints to the stock outline')
    design.isComputeDeferred = True
    try:
        _set_param(design, 'StockX', sx, 'QuickStack stock length (machine X)')
        _set_param(design, 'StockY', sy, 'QuickStack stock width (across the jaws)')
        _set_param(design, 'StockZ', sz, 'QuickStack stock height')
        if fixture and BLOCK_SKETCH in sketches:
            for tag, dim in block_dims(comp):                   # back to the middle; place_block moves it
                dim.expression = moves.block_formula(tag, None, saved_prep_sizes(comp)['line_past_cm'])
        elif fixture:
            if bool(_saved_signature(comp)[-1]) != dv.stepped:
                trail.step('stock: {} the step beside the fixture'.format('adding' if dv.stepped else 'removing'))
                _restep_fixture_section(sk, dv)
            _resize_fixture_section(sk, dv, sz)
        elif shape == 'box' and dv is not None:
            _set_param(design, 'DovetailWidth', dv.width, 'QuickStack dovetail width at the shoulders')
            _set_param(design, 'DovetailDepth', dv.depth, 'QuickStack dovetail depth')
            lines = sk.sketchCurves.sketchLines
            pts = dv.profile(sz)
            if lines.count != len(pts):
                trail.step('stock resize: the dovetail section has {} lines, not {}'.format(lines.count, len(pts)))
                return False
            for k in range(lines.count):                        # line k starts at profile vertex k
                spt = lines.item(k).startSketchPoint
                tgt = sk.modelToSketchSpace(adsk.core.Point3D.create(0, pts[k][0], pts[k][1]))
                cur = spt.geometry
                spt.move(adsk.core.Vector3D.create(tgt.x - cur.x, tgt.y - cur.y, 0))
        elif shape == 'cyl':
            _set_param(design, 'StockDiameter', plan.diameter, 'QuickStack bar diameter')
            circle = sk.sketchCurves.sketchCircles.item(0)
            r = plan.diameter / 2.0
            circle.radius = r
            if plan.axis == 'x':
                tgt = sk.modelToSketchSpace(adsk.core.Point3D.create(0, 0, r))
                cur = circle.centerSketchPoint.geometry
                circle.centerSketchPoint.move(adsk.core.Vector3D.create(tgt.x - cur.x, tgt.y - cur.y, 0))
    except Exception:
        trail.step('stock resize: changing the sketch failed\n' + traceback.format_exc())
        return False
    finally:
        design.isComputeDeferred = False
    _recompute(design)
    try:
        bb = comp.bRepBodies.item(0).boundingBox
        got = (bb.maxPoint.x - bb.minPoint.x, bb.maxPoint.y - bb.minPoint.y, bb.maxPoint.z - bb.minPoint.z)
    except Exception:
        trail.step('stock resize: no stock body to measure\n' + traceback.format_exc())
        return False
    if any(abs(g - w) > 1e-3 for g, w in zip(got, (sx, sy, sz))):
        trail.step('stock resize: came out {} cm, wanted {} cm'.format(
            ' x '.join('{:.4f}'.format(v) for v in got), ' x '.join('{:.4f}'.format(v) for v in (sx, sy, sz))))
        return False
    if fixture:
        comp.attributes.add(ATTR, SIGNATURE, json.dumps(dv.signature()))
        if FIXTURE_SKETCH in sketches:
            _pick_lines(comp, dv, sx)                           # also adds them to a job that has none
    occ.isGrounded = True
    return True


def _build_stock(design, plan, dv=None, solid=None, m_part=None):
    """(Re)build the Stock for any stock mode: box (with the dovetail when there is one),
    cylinder, or a copy of a picked solid. FM_Stock sits at the bottom centre either way."""
    shape = getattr(plan, 'shape', 'box')
    if shape == 'box':
        return _build_box_stock(design, plan.size, dv)
    root = design.rootComponent
    sx, sy, sz = plan.size
    _set_param(design, 'StockX', sx, 'QuickStack stock length (machine X)')
    _set_param(design, 'StockY', sy, 'QuickStack stock width (across the jaws)')
    _set_param(design, 'StockZ', sz, 'QuickStack stock height')
    old = _top_occ(design, STOCK_NAME)
    if old is not None:
        old.deleteMe()
    occ = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    comp = occ.component
    comp.name = STOCK_NAME
    if shape == 'cyl':
        _set_param(design, 'StockDiameter', plan.diameter, 'QuickStack bar diameter')
        r = plan.diameter / 2.0
        if plan.axis == 'x':
            sk = comp.sketches.add(comp.yZConstructionPlane)
            centre = sk.modelToSketchSpace(adsk.core.Point3D.create(0, 0, r))
            sk.sketchCurves.sketchCircles.addByCenterRadius(centre, r)
            ext_in = comp.features.extrudeFeatures.createInput(
                sk.profiles.item(0), adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
            ext_in.setSymmetricExtent(adsk.core.ValueInput.createByString('StockX'), True)
            body = comp.features.extrudeFeatures.add(ext_in).bodies.item(0)
        else:
            sk = comp.sketches.add(comp.xYConstructionPlane)
            sk.sketchCurves.sketchCircles.addByCenterRadius(adsk.core.Point3D.create(0, 0, 0), r)
            body = comp.features.extrudeFeatures.addSimple(
                sk.profiles.item(0), adsk.core.ValueInput.createByString('StockZ'),
                adsk.fusion.FeatureOperations.NewBodyFeatureOperation).bodies.item(0)
        sk.name = 'Stock bar'
    else:
        tbm = adsk.fusion.TemporaryBRepManager.get()
        tb = tbm.copy(solid)
        tbm.transform(tb, m_part)
        bf = comp.features.baseFeatures.add()
        bf.startEdit()
        body = comp.bRepBodies.add(tb, bf)
        bf.finishEdit()
        body = comp.bRepBodies.item(comp.bRepBodies.count - 1)
        try:
            solid.isLightBulbOn = False      # the original stays, hidden; Stock is the copy
        except Exception:
            pass
    _finish_stock(comp, occ, body)
    return occ


def _build_box_stock(design, size, dv=None):
    """(Re)build the Stock component: box centred on the origin, bottom at Z 0, FM_Stock at
    its bottom centre. With a dovetail (dv), the cross-section includes the dovetail cut and
    is extruded along X; Z 0 is then the bottom of the dovetail."""
    root = design.rootComponent
    sx, sy, sz = size
    _set_param(design, 'StockX', sx, 'QuickStack stock length (machine X)')
    _set_param(design, 'StockY', sy, 'QuickStack stock width (across the jaws)')
    _set_param(design, 'StockZ', sz, 'QuickStack stock height')

    old = _top_occ(design, STOCK_NAME)
    if old is not None:
        old.deleteMe()
    occ = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    comp = occ.component
    comp.name = STOCK_NAME

    if getattr(dv, 'on_fixture', False):
        _finish_stock(comp, occ, _build_fixture_stock(comp, dv, sz, sx))
        return occ

    if dv is not None:
        _set_param(design, 'DovetailWidth', dv.width, 'QuickStack dovetail width at the shoulders')
        _set_param(design, 'DovetailDepth', dv.depth, 'QuickStack dovetail depth')
        body = _extrude_profile(comp, dv.profile(sz))
        _finish_stock(comp, occ, body)
        return occ

    sk = comp.sketches.add(comp.xYConstructionPlane)
    sk.name = 'Stock outline'
    lines = sk.sketchCurves.sketchLines
    rect = lines.addTwoPointRectangle(adsk.core.Point3D.create(-sx / 2, -sy / 2, 0),
                                      adsk.core.Point3D.create(sx / 2, sy / 2, 0))
    rect = [rect.item(k) for k in range(rect.count)]
    horiz = next(l for l in rect if abs(l.startSketchPoint.geometry.y - l.endSketchPoint.geometry.y) < 1e-9)
    vert = next(l for l in rect if abs(l.startSketchPoint.geometry.x - l.endSketchPoint.geometry.x) < 1e-9)
    dims = sk.sketchDimensions
    dx = dims.addDistanceDimension(horiz.startSketchPoint, horiz.endSketchPoint,
                                   adsk.fusion.DimensionOrientations.HorizontalDimensionOrientation,
                                   adsk.core.Point3D.create(0, -sy / 2 - 1, 0))
    dx.parameter.expression = 'StockX'
    dy = dims.addDistanceDimension(vert.startSketchPoint, vert.endSketchPoint,
                                   adsk.fusion.DimensionOrientations.VerticalDimensionOrientation,
                                   adsk.core.Point3D.create(sx / 2 + 1, 0, 0))
    dy.parameter.expression = 'StockY'
    pts = {}
    for l in rect:
        for sp in (l.startSketchPoint, l.endSketchPoint):
            pts[(round(sp.geometry.x, 6), round(sp.geometry.y, 6))] = sp
    lo = pts[min(pts)]
    hi = pts[max(pts)]
    diag = lines.addByTwoPoints(lo, hi)
    diag.isConstruction = True
    sk.geometricConstraints.addMidPoint(sk.originPoint, diag)
    _square_outline(sk)

    ext = comp.features.extrudeFeatures.addSimple(
        sk.profiles.item(0), adsk.core.ValueInput.createByString('StockZ'),
        adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
    _finish_stock(comp, occ, ext.bodies.item(0))
    return occ


def _extrude_profile(comp, pts):
    """Closed (y, z) cross-section on the YZ plane, extruded symmetrically by StockX along X."""
    sk = comp.sketches.add(comp.yZConstructionPlane)
    sk.name = 'Stock section (dovetail)'
    lines = sk.sketchCurves.sketchLines
    sp = [sk.modelToSketchSpace(adsk.core.Point3D.create(0, y, z)) for y, z in pts]
    first = prev = None
    for k in range(len(sp)):
        a = prev.endSketchPoint if prev else sp[k]
        b = first.startSketchPoint if (k == len(sp) - 1 and first) else sp[(k + 1) % len(sp)]
        prev = lines.addByTwoPoints(a, b)
        if first is None:
            first = prev
    ext_in = comp.features.extrudeFeatures.createInput(
        sk.profiles.item(0), adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
    ext_in.setSymmetricExtent(adsk.core.ValueInput.createByString('StockX'), True)
    return comp.features.extrudeFeatures.add(ext_in).bodies.item(0)


FIXTURE_SKETCH = 'Stock section (dovetail fixture)'      # blocks from before 0.53.4: they can't move on the fixture
BLOCK_SKETCH = 'Stock outline (dovetail fixture)'
BLOCK_DIM = 'QuickStack: '                              # comment of the dimensions that place the block
CORNER_SKETCH = 'Dovetail corner lines'
SLOT_PATH_SKETCH = 'Pin slot cutter path'
SIGNATURE = 'fixture_dovetail'
PREP_SIZES = 'prep_sizes'


def saved_prep_sizes(comp):
    """The guide line and pin slot sizes this stock was drawn with (dovetail.PREP_SIZES), so a later change in
    Settings leaves a job that's already built alone. A stock from before they were saved has the built-in ones."""
    try:
        return dt.prep_sizes(json.loads(comp.attributes.itemByName(ATTR, PREP_SIZES).value))
    except Exception:
        return dt.prep_sizes(None)


def _saved_signature(comp):
    """FixtureDovetail.signature() of the stock as it was built, or None."""
    try:
        return json.loads(comp.attributes.itemByName(ATTR, SIGNATURE).value)
    except Exception:
        return None


def has_loose_block(design):
    """Is the stock a block that can move on its dovetail fixture?"""
    occ = _top_occ(design, STOCK_NAME)
    return occ is not None and any(sk.name == BLOCK_SKETCH for sk in occ.component.sketches)


def block_dims(comp):
    """[(moves.BLOCK_DIMS name, its parameter)] of the dimensions that place the block and its lines."""
    out = []
    for sk in comp.sketches:
        if sk.name in (BLOCK_SKETCH, CORNER_SKETCH):
            for d in sk.sketchDimensions:
                tag = (d.parameter.comment or '')[len(BLOCK_DIM):]
                if tag in moves.BLOCK_DIMS:
                    out.append((tag, d.parameter))
    return out


def _place_dim(sk, sp, tag, upright=False, past=dt.LINE_PAST):
    """Hold a sketch point at its distance from the middle of the fixture, along X (or Y: upright)."""
    way = adsk.fusion.DimensionOrientations
    g = sp.geometry
    d = sk.sketchDimensions.addDistanceDimension(
        sk.originPoint, sp, way.VerticalDimensionOrientation if upright else way.HorizontalDimensionOrientation,
        adsk.core.Point3D.create(g.x / 2.0 + (1.0 if upright else 0.0), g.y / 2.0 + (0.0 if upright else 1.0), 0))
    if tag:
        d.parameter.expression = moves.block_formula(tag, None, past)
        d.parameter.comment = BLOCK_DIM + tag
    return d


def _block_outline(comp, dv, stock_x):
    """The raw block's outline, placed from the middle of the fixture."""
    sk = comp.sketches.add(comp.xYConstructionPlane)
    sk.name = BLOCK_SKETCH
    a, b = stock_x / 2.0, dv.stock_w / 2.0
    P = adsk.core.Point3D.create
    rect = sk.sketchCurves.sketchLines.addTwoPointRectangle(P(-a, -b, 0), P(a, b, 0))
    rect = [rect.item(k) for k in range(rect.count)]
    flat = lambda l: abs(l.startSketchPoint.geometry.y - l.endSketchPoint.geometry.y) < 1e-9
    held = {c.line.entityToken for c in sk.geometricConstraints
            if isinstance(c, (adsk.fusion.HorizontalConstraint, adsk.fusion.VerticalConstraint))}
    for l in rect:
        if l.entityToken not in held:
            (sk.geometricConstraints.addHorizontal if flat(l) else sk.geometricConstraints.addVertical)(l)
    way = adsk.fusion.DimensionOrientations
    for l, name, orient, at in ((next(l for l in rect if flat(l)), 'StockX', way.HorizontalDimensionOrientation, P(0, -b - 1, 0)),
                                (next(l for l in rect if not flat(l)), 'StockY', way.VerticalDimensionOrientation, P(-a - 1, 0, 0))):
        sk.sketchDimensions.addDistanceDimension(l.startSketchPoint, l.endSketchPoint, orient,
                                                 at).parameter.expression = name
    corner = next(p for l in rect for p in (l.startSketchPoint, l.endSketchPoint)
                  if p.geometry.x > 0 and p.geometry.y > 0)
    _place_dim(sk, corner, 'x+')
    _place_dim(sk, corner, 'y+', upright=True)
    if sk.profiles.count != 1:
        raise RuntimeError('The block outline did not close ({} profiles).'.format(sk.profiles.count))
    return sk


def _draw_block_lines(comp, dv, stock_x):
    """The same lines as _draw_corner_lines, on dimensions, so they always run past both ends of the block."""
    past = saved_prep_sizes(comp)['line_past_cm']
    ends = dv.corner_lines(stock_x, past)
    inp = comp.constructionPlanes.createInput()
    inp.setByOffset(comp.xYConstructionPlane, adsk.core.ValueInput.createByReal(dv.depth))
    plane = comp.constructionPlanes.add(inp)
    plane.isLightBulbOn = False
    sk = comp.sketches.add(plane)
    sk.name = CORNER_SKETCH
    pt = lambda p: sk.modelToSketchSpace(adsk.core.Point3D.create(*p))
    held = {}                                        # side of the block: end of the first line there
    for a, b in ends:
        line = sk.sketchCurves.sketchLines.addByTwoPoints(pt(a), pt(b))
        sk.geometricConstraints.addHorizontal(line)
        _place_dim(sk, line.startSketchPoint, None, upright=True)
        for sp, p in ((line.startSketchPoint, a), (line.endSketchPoint, b)):
            side = 'line x+' if p[0] > 0 else 'line x-'
            if side in held:                         # its own dimension would over-constrain the sketch
                sk.geometricConstraints.addVerticalPoints(held[side], sp)
            else:
                held[side] = sp
                _place_dim(sk, sp, side, past=past)
    sk.areDimensionsShown = False
    sk.isVisible = True


def _draw(sk, segments, to3d):
    """Draw a closed ring of dovetail.py segments (line, or arc through a middle point) as one chain."""
    pt = lambda p: sk.modelToSketchSpace(adsk.core.Point3D.create(*to3d(p)))
    near = lambda c, p: min((c.startSketchPoint, c.endSketchPoint), key=lambda s: s.geometry.distanceTo(p))
    first = last = None                              # sketch points where the ring starts, and has got to
    for k, (p, q, mid) in enumerate(segments):
        end = pt(q)
        if mid is None:
            c = sk.sketchCurves.sketchLines.addByTwoPoints(last or pt(p), first if k == len(segments) - 1 else end)
        else:
            c = sk.sketchCurves.sketchArcs.addByThreePoints(last or pt(p), pt(mid), end)
            if last is not None and near(c, last.geometry) != last:
                last.merge(near(c, last.geometry))
        if first is None:
            first = near(c, pt(p))
        last = near(c, end)
        if mid is not None and k == len(segments) - 1 and last != first:
            first.merge(last)


def _build_fixture_stock(comp, dv, height, stock_x):
    """The stock as Prep leaves it for a dovetail fixture: the block, then the cuts beside the dovetail and
    the pin slot. The cuts stay in the middle of the fixture; the block can move (fusion_move.place_block)."""
    from .fusion_register import load_config
    comp.attributes.add(ATTR, PREP_SIZES, json.dumps(dt.prep_sizes(qd.get(load_config()))))
    ops = adsk.fusion.FeatureOperations
    extrudes = comp.features.extrudeFeatures
    outline = _block_outline(comp, dv, stock_x)
    body = extrudes.addSimple(outline.profiles.item(0), adsk.core.ValueInput.createByString('StockZ'),
                              ops.NewBodyFeatureOperation).bodies.item(0)
    outline.isVisible = False
    sk = comp.sketches.add(comp.yZConstructionPlane)
    sk.name = 'Dovetail cut'
    for ring in dv.cut_rings():
        _draw(sk, ring, lambda p: (0, p[0], p[1]))
    if sk.profiles.count != 2:
        raise RuntimeError('The dovetail outline did not close ({} profiles).'.format(sk.profiles.count))
    both = adsk.core.ObjectCollection.create()
    for k in range(2):
        both.add(sk.profiles.item(k))
    inp = extrudes.createInput(both, ops.CutFeatureOperation)
    through = adsk.fusion.ThroughAllExtentDefinition.create
    inp.setTwoSidesExtent(through(), through())
    inp.participantBodies = [body]
    extrudes.add(inp)
    sk.isVisible = False
    body = comp.bRepBodies.item(0)
    slot = dv.slot()
    if slot:
        s2 = comp.sketches.add(comp.xYConstructionPlane)
        s2.name = 'Dovetail pin slot'
        _draw(s2, slot, lambda p: (p[0], p[1], 0))
        if s2.profiles.count != 1:
            raise RuntimeError('The pin slot outline did not close ({} profiles).'.format(s2.profiles.count))
        cut = extrudes.createInput(s2.profiles.item(0), ops.CutFeatureOperation)
        cut.setDistanceExtent(False, adsk.core.ValueInput.createByReal(dv.depth))
        cut.participantBodies = [body]
        extrudes.add(cut)
        s2.isVisible = False
        body = comp.bRepBodies.item(0)
        edges = adsk.core.ObjectCollection.create()
        for x, y in dv.slot_corners():
            for e in body.edges:
                line = adsk.core.Line3D.cast(e.geometry)
                if line is None:
                    continue
                a, b = line.startPoint, line.endPoint
                if max(abs(a.x - x), abs(b.x - x), abs(a.y - y), abs(b.y - y)) < 1e-4:
                    edges.add(e)
                    break
        fi = comp.features.filletFeatures.createInput()
        fi.addConstantRadiusEdgeSet(edges, adsk.core.ValueInput.createByReal(dt.SLOT_R), False)
        comp.features.filletFeatures.add(fi)
        body = comp.bRepBodies.item(0)
    comp.attributes.add(ATTR, SIGNATURE, json.dumps(dv.signature()))
    _pick_lines(comp, dv, stock_x, _draw_block_lines)
    return body


def _pick_lines(comp, dv, stock_x, corner=None):
    """The sketches to pick for Prep's toolpaths. Only an aid: a failure here must not make the caller
    replace the stock body."""
    for draw in (corner or _draw_corner_lines, _draw_slot_path):
        try:
            draw(comp, dv, stock_x)
        except Exception:
            trail.step('stock: {} failed: {}'.format(draw.__name__, traceback.format_exc()))


def _draw_slot_path(comp, dv, stock_x):
    """The end mill's path through the pin slot: outline and centre line, at the slot's floor. It doesn't
    depend on the stock's size, so a resize leaves it alone."""
    sizes = saved_prep_sizes(comp)
    path = dv.slot_path(sizes['slot_cutter_cm'], sizes['plunge_clear_cm'])
    if path is None or any(s.name == SLOT_PATH_SKETCH for s in comp.sketches):
        return
    outline, centre = path
    sk = comp.sketches.add(comp.xYConstructionPlane)
    sk.name = SLOT_PATH_SKETCH
    at = lambda p: (p[0], p[1], dv.depth)
    _draw(sk, outline, at)
    pt = lambda p: sk.modelToSketchSpace(adsk.core.Point3D.create(*at(p)))
    sk.sketchCurves.sketchLines.addByTwoPoints(pt(centre[0]), pt(centre[1]))
    sk.isVisible = True


def _draw_corner_lines(comp, dv, stock_x):
    """A visible line along each corner of the dovetail, a little longer than the stock, to pick for
    toolpaths. On a resize the same lines are stretched, so picks on them survive."""
    ends = dv.corner_lines(stock_x, saved_prep_sizes(comp)['line_past_cm'])
    sk = next((s for s in comp.sketches if s.name == CORNER_SKETCH), None)
    if sk is not None:
        reach = abs(ends[0][0][0])
        for sp in sk.sketchPoints:
            m = sk.sketchToModelSpace(sp.geometry)
            if abs(m.x) < 1e-6:                      # the sketch's own origin point
                continue
            tgt = sk.modelToSketchSpace(adsk.core.Point3D.create(math.copysign(reach, m.x), m.y, m.z))
            move = sp.geometry.vectorTo(tgt)
            if move.length > 1e-7:
                sp.move(move)
        return
    sk = comp.sketches.add(comp.xYConstructionPlane)
    sk.name = CORNER_SKETCH
    pt = lambda p: sk.modelToSketchSpace(adsk.core.Point3D.create(*p))
    for a, b in ends:
        sk.sketchCurves.sketchLines.addByTwoPoints(pt(a), pt(b))
    sk.isVisible = True


def _section_points(sk):
    """{(y, z): sketch point} of the stock's cross-section, in the stock's own coordinates."""
    where = {}
    for sp in sk.sketchPoints:
        m = sk.sketchToModelSpace(sp.geometry)
        where[(round(m.y, 6), round(m.z, 6))] = sp
    return where


def _restep_fixture_section(sk, dv):
    """Add or take away the step beside the fixture's land, in the outline as it is. The rest of the outline
    is left alone, so the same stock body comes out. _resize_fixture_section then sets the size."""
    lines = sk.sketchCurves.sketchLines
    pt = lambda y, z: sk.modelToSketchSpace(adsk.core.Point3D.create(0, y, z))

    def between(a, b):
        for ln in lines:
            if {ln.startSketchPoint.entityToken, ln.endSketchPoint.entityToken} == {a.entityToken, b.entityToken}:
                return ln
        raise RuntimeError('The stock outline is not as QuickStack drew it.')

    where = _section_points(sk)
    wide, high = max(y for y, _ in where), max(z for _, z in where)
    low = lambda v: round(v, 6)
    for s in (1, -1):
        if dv.stepped:                      # was flat out to the side: end the land early and step up
            corner, top = where[(low(s * wide), low(dv.depth))], where[(low(s * wide), low(high))]
            between(corner, top).deleteMe()
            tgt = pt(s * dv.land / 2.0, dv.depth)
            corner.move(corner.geometry.vectorTo(tgt))
            up = lines.addByTwoPoints(corner, pt(s * dv.land / 2.0, dv.step_top))
            out = lines.addByTwoPoints(up.endSketchPoint, pt(s * dv.stock_w / 2.0, dv.step_top))
            top.move(top.geometry.vectorTo(pt(s * dv.stock_w / 2.0, high)))
            lines.addByTwoPoints(out.endSketchPoint, top)
        else:                               # was stepped: run the land straight out to the side
            land = where[(low(s * dv.land / 2.0), low(dv.depth))]
            up = where[(low(s * dv.land / 2.0), low(dv.step_top))]
            side = where[(low(s * wide), low(dv.step_top))]
            between(land, up).deleteMe()
            between(up, side).deleteMe()
            for sp in (land, side):
                sp.move(sp.geometry.vectorTo(pt(s * wide, dv.depth)))
            land.merge(side)
    if sk.profiles.count != 1:
        raise RuntimeError('The dovetail outline did not close ({} profiles).'.format(sk.profiles.count))


def _resize_fixture_section(sk, dv, height):
    """Move the outline's four outer corners to the new stock size. The dovetail itself stays put, so picks
    on it survive."""
    where = _section_points(sk)
    ys = [y for y, _ in where]
    zs = [z for _, z in where]
    for y0, sign in ((max(ys), 1), (min(ys), -1)):
        for z0 in {max(zs), min(z for y, z in where if y == y0)}:
            sp = where[(y0, z0)]
            z = height if z0 == max(zs) else z0
            tgt = sk.modelToSketchSpace(adsk.core.Point3D.create(0, sign * dv.stock_w / 2.0, z))
            sp.move(adsk.core.Vector3D.create(tgt.x - sp.geometry.x, tgt.y - sp.geometry.y, 0))


def _finish_stock(comp, occ, body):
    body.name = 'Stock'
    try:
        body.opacity = 0.35
    except Exception:
        pass
    jg = adsk.fusion.JointGeometry.createByPoint(comp.originConstructionPoint)
    jo = comp.jointOrigins.add(comp.jointOrigins.createInput(jg))
    jo.name = nm.STOCK
    occ.isGrounded = True


# ================================================================== wiring

def _warn_recut(what_next):
    _ui().messageBox('OP 2 or its jaws have moved since the soft jaws were cut, so the pocket no longer matches the part.\n\n' +
                     what_next, 'QuickStack: soft jaws', adsk.core.MessageBoxButtonTypes.OKButtonType,
                     adsk.core.MessageBoxIconTypes.WarningIconType)


def _moved_since_cut(design):
    """Was OP 2 moved with its parameters (or Adjust position) after its soft jaws were cut?"""
    from . import fusion_move
    try:
        last = design.attributes.itemByName(ATTR, 'job')
        job = fusion_move.records(design)[0] if last else {}
        return moves.recut(job.get('softjaw'), saved_shift(job, 'op2'), job.get('op2_gap'))
    except Exception as ex:
        trail.step('soft jaw position not checked ({})'.format(ex))
        return False


class _OrientCreated(adsk.core.CommandCreatedEventHandler):
    adjust = False

    def notify(self, args):
        try:
            if _moved_since_cut(_design()):       # before the dialog is made
                _warn_recut('Check Adjust position here. After Build, run Soft Jaws again.')
            cmd = args.command
            ctl = OrientController(cmd, adjust=self.adjust)
            if not ctl.build():
                return

            class Changed(adsk.core.InputChangedEventHandler):
                def notify(self, a):
                    try:
                        ctl.changed(a.input)
                    except Exception:
                        _ui().messageBox(traceback.format_exc())

            class Preview(adsk.core.CommandEventHandler):
                def notify(self, a):
                    try:
                        ctl.preview(a)
                    except Exception:
                        pass

            class Execute(adsk.core.CommandEventHandler):
                def notify(self, a):
                    from . import fusion_setup
                    try:
                        with fusion_setup.executing():
                            ctl.execute()
                    except Exception:
                        _ui().messageBox('Build Job failed:\n' + traceback.format_exc(), 'QuickStack')

            class Destroy(adsk.core.CommandEventHandler):
                def notify(self, a):
                    ctl.destroy()

            class Validate(adsk.core.ValidateInputsEventHandler):
                def notify(self, a):
                    # Invalid inputs make Fusion stop and undo the preview (the part snaps back
                    # to its imported orientation), so a stack that can't hold the stock does NOT
                    # invalidate here: the readout shows it and OK refuses to build.
                    if ctl._building:
                        a.areInputsValid = True
                        return
                    try:
                        ctl.compute(strict=False)
                        a.areInputsValid = True
                    except Exception:
                        a.areInputsValid = False

            hs = [Changed(), Preview(), Execute(), Destroy(), Validate()]
            cmd.validateInputs.add(hs[4])
            cmd.inputChanged.add(hs[0])
            cmd.executePreview.add(hs[1])
            cmd.execute.add(hs[2])
            cmd.destroy.add(hs[3])
            _handlers.extend(hs)
            ctl.refresh()
        except Exception:
            _ui().messageBox(traceback.format_exc(), 'QuickStack')


class _AdjustCreated(_OrientCreated):
    adjust = True


ADJUST_CMD = 'QuickStack_AdjustStock'

class _NewFromCreated(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        from . import fusion_newfrom
        fusion_newfrom.created(args)


_DEFS = [
    (NEWJOB_CMD, 'New Job', 'Start a job from a file, the open design or a Data Panel design (a copy), or work in the open design itself.', 'newjob',
     _NewJobCreated),
    (NEWFROM_CMD, 'New From Job', 'Start a new part from a job that is already programmed: same machine, '
                                  'stacks, stock settings and operations.', 'newfrom', _NewFromCreated),
    (ORIENT_CMD, 'Build Job', 'Orient the part on the machine and size the stock.', 'orient',
     _OrientCreated),
    (ADJUST_CMD, 'Adjust Stock', 'Change the stock size or stack of an oriented job, keeping its orientation '
                                 'and toolpaths.', 'adjuststock', _AdjustCreated),
]


def start(panel, resources):
    ui = _ui()
    for cmd_id, name, tip, folder, created_cls in _DEFS:
        from .fusion_ui import clear_command
        clear_command(ui, cmd_id)
        cd = ui.commandDefinitions.itemById(cmd_id)
        if cd is None:
            cd = ui.commandDefinitions.addButtonDefinition(cmd_id, name, tip,
                                                           os.path.join(resources, folder))
        h = created_cls()
        cd.commandCreated.add(h)
        _handlers.append(h)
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
