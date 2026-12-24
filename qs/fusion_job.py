"""New Job and Orient Part commands.

Stage 1: pick a STEP -> new Z-up design with the part in a `Part` component -> orient it on the
Orient screen -> stock sized by the machine's rule (StockX/Y/Z, FM_Stock) -> job saved.
"""

import json
import re
import os
import traceback

import adsk.core
import adsk.fusion

from . import orient as om
from . import names as nm
from .library import Library, op2_wcs, OP2_WCS, WCS_LABELS, OP2_OFFSETS, op2_offset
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
KEEP_TPL = 'Keep the saved template (not found on this computer)'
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
            files = _panel_designs()
            pick = i.addDropDownCommandInput('panel_file', 'Design', dd)
            for k, (lab, _) in enumerate(files):
                pick.listItems.add(lab, k == 0)
            if not files:
                pick.listItems.add('(no designs in the open Data Panel folder)', True)
            pick.isVisible = start == SRC_PANEL
            i.addTextBoxCommandInput('note', '', NOTE_HERE if start == SRC_HERE else NOTE_COPY,
                                     6 if start == SRC_HERE else 4, True)
            cmd.setDialogInitialSize(350, 280)
            state = {'files': dict(files)}

            class Changed(adsk.core.InputChangedEventHandler):
                def notify(self, a):
                    if a.input.id == 'source':
                        mode = a.input.selectedItem.name
                        a.inputs.itemById('panel_file').isVisible = mode == SRC_PANEL
                        note = a.inputs.itemById('note')
                        note.text = NOTE_HERE if mode == SRC_HERE else NOTE_COPY
                        note.numRows = 6 if mode == SRC_HERE else 4

            class Execute(adsk.core.CommandEventHandler):
                def notify(self, a):
                    inp = a.command.commandInputs
                    sel = inp.itemById('panel_file').selectedItem
                    _new_job(inp.itemById('source').selectedItem.name,
                             state['files'].get(sel.name) if sel else None)

            hs = [Changed(), Execute()]
            cmd.inputChanged.add(hs[0])
            cmd.execute.add(hs[1])
            _handlers.extend(hs)
        except Exception:
            _ui().messageBox(traceback.format_exc(), 'QuickStack')


def _panel_designs():
    """[(label, DataFile)] for the Fusion designs in the folder open in the Data Panel."""
    out = []
    try:
        folder = _app().data.activeFolder
        for k in range(folder.dataFiles.count):
            df = folder.dataFiles.item(k)
            if (df.fileExtension or '').lower() == 'f3d':
                out.append((df.name, df))
    except Exception:
        pass
    out.sort(key=lambda x: x[0].lower())
    return out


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


def _new_job(source, panel_file, templates=None, seed=None, job_name=None, part_path=None, attributes=()):
    """seed / job_name / part_path: from New From Job (the parent's settings, the name the user typed,
    and the part file already picked in its dialog) or another add-in (fusion_api). attributes:
    (group, name, text) another add-in keeps on the job; they're there before the job is first saved.
    True when the job was made and Orient Part opened; otherwise the user has been told why not."""
    app, ui = _app(), _ui()
    try:
        lib = open_library()
        if not lib.machines:
            ui.messageBox('Set up a machine first (Machine button).', 'QuickStack')
            return
        trail.start('New Job: ' + source)
        if source == SRC_HERE:
            _job_in_place(app)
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
            name = job_name or os.path.splitext(os.path.basename(path))[0]
        elif source == SRC_OPEN:
            design = adsk.fusion.Design.cast(app.activeDocument.products.itemByProductType('DesignProductType'))
            if design is None:
                ui.messageBox('Open the design to program first.', 'QuickStack')
                return
            if design.attributes.itemByName(ATTR, 'job'):
                ui.messageBox('That is already a QuickStack job. Use Orient Part on it instead.', 'QuickStack')
                return
            bodies = _source_bodies(design)
            name = job_name or re.sub(r' v\d+$', '', app.activeDocument.name)   # drop Fusion's version suffix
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
            name = panel_file.name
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
        if seed:
            # New From Job: Orient takes its defaults from the parent; setups get its operations.
            design.attributes.add(ATTR, 'seed', json.dumps(seed))
        if templates:
            from . import fusion_templates
            fusion_templates.save_job_choices(design, templates)
        for group, attr_name, text in attributes:
            design.attributes.add(group, attr_name, text)
        app.activeViewport.fit()
        ui.commandDefinitions.itemById(ORIENT_CMD).execute()
        return True
    except Exception:
        ui.messageBox('New Job failed:\n' + traceback.format_exc(), 'QuickStack')


def _job_in_place(app):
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
        ui.messageBox('That is already a QuickStack job. Use Orient Part on it instead.', 'QuickStack')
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
        ui.messageBox('Fusion would not move anything into the Part component, so nothing was '
                      'changed. Use "The open design (a copy)" instead.', 'QuickStack')
        return
    free = _lock_to_part(design, part)
    name = re.sub(r' v\d+$', '', doc.name)                    # drop Fusion's version suffix
    design.attributes.add(ATTR, 'source_name', name or 'QuickStack Job')
    design.attributes.add(ATTR, 'export_fresh', '1')
    design.attributes.add(ATTR, 'in_place', '1')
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
    def __init__(self, cmd, adjust=False):
        self.adjust = adjust                 # Adjust Stock: same command without the orientation picks
        self.cmd = cmd
        self.inputs = cmd.commandInputs
        self.design = _design()
        self.part = _top_occ(self.design, PART_NAME) if self.design else None
        self.lib = open_library()
        self.machines = {m['name']: m for m in self.lib.machine_list()}
        self.turns = 0
        self.flipped = False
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

        res = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'resources')
        # Plain buttons (not check boxes) fire inputChanged on every click.
        i.addBoolValueInput('turn_l', 'Turn ↺', False, os.path.join(res, 'turn_l'), False).tooltip = 'Turn 90° left'
        i.addBoolValueInput('turn_r', 'Turn ↻', False, os.path.join(res, 'turn_r'), False).tooltip = 'Turn 90° right'
        i.addBoolValueInput('flip', 'Flip', False, os.path.join(res, 'flip'), False).tooltip = 'Flip the part over'

        i = root_inputs.addGroupCommandInput('g_hold', 'Machine, stacks and templates').children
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
        if last_machine not in names:                          # a new job: the default OP 1 stack's machine
            last_machine = qd.start_machine({m['id']: n for n, m in self.machines.items()}, self.lib.stacks,
                                            self.qs_cfg) or names[0]
        md = i.addDropDownCommandInput('machine', 'Machine', dd)
        for n in names:
            md.listItems.add(n, n == last_machine)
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

        i.addDropDownCommandInput('stack_prep', 'Prep', dd).tooltip = 'Prep stack (holds the raw block)'
        fusion_pictures.add_input(i, 'pic_prep')
        prep_ops = self.seeded and (self.last_rec.get('ops') or {}).get('prep')
        i.addTextBoxCommandInput('tpl_prep', 'Template', PARENT_OPS + ' (resized to this dovetail)' if prep_ops
                                 else os.path.basename(prep_file) if prep_file
                                 else 'Not set (Settings > Dovetail prep template)', 1, True)
        i.addDropDownCommandInput('stack', 'OP 1', dd).tooltip = 'OP 1 stack'
        fusion_pictures.add_input(i, 'pic_op1')
        tpl_dd('op1', 'Template')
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
        for n in range(2, qo.MAX_OPS + 1):
            k = qo.key(n)
            i.addDropDownCommandInput('stack_' + k, qo.name(n), dd).tooltip = \
                '{} stack (holds the part on the side picked below)'.format(qo.name(n))
            fusion_pictures.add_input(i, 'pic_' + k)
            tpl_dd(k, 'Template')
            if n == 2:
                tpl_dd('softjaw', 'Jaw cut').tooltip = (
                    'Toolpath template for cutting the soft jaws themselves, not the part. Used in the '
                    'OP2 Softjaws setup that the Soft Jaws command makes.\n'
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
            wd = i.addDropDownCommandInput(k + '_wcs', 'WCS', dd)
            saved_wcs = qd.op_start(n, 'wcs', self.last_rec, self.built, self.qs_cfg)
            for wk in OP2_WCS:
                wd.listItems.add(WCS_LABELS[wk], wk == saved_wcs)
            wd.tooltip = ('Where the {0} setup puts X0 Y0 Z0.\n'
                          'Pallet Top Center: the FM_PlateMount of the plate the {0} stack sits on, with its '
                          'X, Y and Z (needs a {0} stack; without one Model Bottom Center is used).\n'
                          'Model Top Center: the center of the part\'s side that faces the spindle in {0} '
                          '(after the usual flip, OP 1\'s bottom).\n'
                          'Model Bottom Center: the center of the part\'s side that sits down on the jaws.\n'
                          'Set when the {0} setup is made, and again whenever you change it here (until then a '
                          'WCS you set by hand in the setup is kept).'.format(qo.name(n)))
            od = i.addDropDownCommandInput(k + '_offset', 'Offset', dd)
            saved_off = qd.op_start(n, 'offset', self.last_rec, self.built, self.qs_cfg)
            for on, label in OP2_OFFSETS:
                od.listItems.add(label, on == saved_off)
            od.tooltip = ('Work offset for the {} setup (its WCS Offset). OP 1 is always G54.\n'
                          'Set when the setup is made, and again whenever you change it here.'.format(qo.name(n)))
        self._load_stacks()
        self._load_extra_stacks()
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
        ax.listItems.add(AXIS_LABELS[om.AXIS_X], True)
        ax.listItems.add(AXIS_LABELS[om.AXIS_Z], False)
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
        self.cmd.setDialogInitialSize(440, 720)
        trail.step('dialog: loading machine rule and saved stock')
        self._load_rule()
        self._load_job_stock(last)
        self._stock_visibility()
        self._dv_visibility()
        if self.adjust:
            if self.saved_o is None:
                i.addTextBoxCommandInput('err2', '', 'This part hasn\'t been oriented yet. Use Orient Part first.',
                                         2, True)
                self.cmd.isOKButtonVisible = False
            for key in ('face', 'mode', 'xedge', 'turn_l', 'turn_r', 'flip', 'g_orient'):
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
        if spec.get('axis') in AXIS_LABELS:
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
        dove = self._grip()['type'] == nm.GRIP_DOVETAIL
        self.inputs.itemById('dvpct').isVisible = dove
        sp = self.inputs.itemById('stack_prep')
        if sp is not None:
            sp.isVisible = dove
        tp = self.inputs.itemById('tpl_prep')
        if tp is not None:
            tp.isVisible = dove
        self._pictures()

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
        return op2_wcs(next((k for k in OP2_WCS if item is not None and WCS_LABELS[k] == item.name), None))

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
            ax, ay, az = qo.face_axes(down, self._op_turn(key), o.apply(xd) if xd is not None else None)
        except ValueError as ex:
            raise ValueError('{}; pick an edge that lies across'.format(ex))
        return down, ax, ay, az

    def _op_problems(self, o):
        """'OP n: what to fix' for each op whose face or X along can't be used."""
        out = []
        for n, k in self._later():
            try:
                self._op_axes(k, o)
            except ValueError as ex:
                out.append('{}: {}.'.format(qo.name(n), ex))
        return out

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
                    width = qo.held_pose(lo, hi, pose, self._op_turn(k))[4]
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
        """Turn, as quarter turns (0-3)."""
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
            for fid in ('stack_' + k, k + '_pose', k + '_xedge', k + '_turn', k + '_wcs', k + '_offset'):
                i.itemById(fid).isVisible = on
            i.itemById(k + '_face').isVisible = on and self._op_pose(k) == qo.POSE_FACE
            i.itemById(k + '_xkeep').isVisible = on and self._saved_x_dir(k) is not None and \
                not i.itemById(k + '_xedge').selectionCount
            i.itemById('tpl_' + k).isVisible = on and self._extra_stack(k) is not None
            i.itemById(k + '_gap').isVisible = on and _soft_stack(self.lib, self._extra_stack(k))
        i.itemById('tpl_softjaw').isVisible = count >= 2 and _soft_stack(self.lib, self._extra_stack('op2'))
        self._pictures()

    def _tpl_choices(self):
        from . import fusion_templates as ft
        out = {}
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

    def _load_stacks(self):
        m = self._machine()
        self.stacks = {st['name']: st for st in self.lib.stacks_for(m['id'])}
        dd = self.inputs.itemById('stack')
        dd.listItems.clear()
        labels = sorted(self.stacks) + ['(no stack)']
        # By id first: a stack renamed in Library must still be the one this job uses.
        by_id = next((n for n, st in self.stacks.items() if st.get('id') == getattr(self, 'last_stack_id', None)),
                     None)
        if by_id is None and getattr(self, 'last_stack_id', '') is None:
            by_id = '(no stack)'                       # built without one: don't add one quietly
        # Another machine than the job's: its default stack from Settings, else the first.
        default = next((n for n, st in self.stacks.items() if st['id'] == qd.get(self.qs_cfg)['op1_stack']), None)
        pick = by_id or (self.last_stack if self.last_stack in self.stacks else default or labels[0])
        for lab in labels:
            dd.listItems.add(lab, lab == pick)

    def _load_extra_stacks(self):
        """Prep and OP 2 .. OP 6 stacks: any machine's stack, this machine's first."""
        m = self._machine()
        self.all_stacks = {}
        mine, other = [], []
        for st in self.lib.stacks.values():
            mach = self.lib.machines.get(st['machine'], {})
            label = '{} › {}'.format(mach.get('name', '?'), st['name'])
            self.all_stacks[label] = st
            (mine if st['machine'] == m['id'] else other).append(label)
        labels = ['(none)'] + sorted(mine) + sorted(other)
        for key in ['prep'] + qo.all_later_keys():
            dd = self.inputs.itemById('stack_' + key)
            want = next((lab for lab, st in self.all_stacks.items()
                         if st['id'] == self.saved_extra.get(key)), '(none)')
            dd.listItems.clear()
            for lab in labels:
                dd.listItems.add(lab, lab == want)

    def _extra_stack(self, key):
        item = self.inputs.itemById('stack_' + key).selectedItem
        return self.all_stacks.get(item.name) if item else None

    def _stack(self):
        item = self.inputs.itemById('stack').selectedItem
        return self.stacks.get(item.name) if item else None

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
                o = base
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
        o = o.turned(self.turns)
        if self.flipped:
            o = o.flipped()
        return o, msg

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

    @staticmethod
    def _under_part(grip):
        """Stock the jaws need below the part: one dovetail depth for a dovetail, or for flat stock
        on the dovetail edge; 0 for flat jaws."""
        if grip['type'] == nm.GRIP_DOVETAIL or grip.get('edge_of') == 'dovetail':
            return grip['depth_cm']
        return 0.0

    def _fill_fixed(self, lo, hi, grip):
        """Fixed size: fields the user hasn't typed in show the part's size rounded up to Round to."""
        mode, i = self._mode(), self.inputs
        start = om.fixed_start(lo, hi, mode, self._axis(), top=max(0.0, i.itemById('top').value),
                               under=self._under_part(grip), round_to=max(0.0, i.itemById('round').value))
        for key, val in start.items():
            inp = i.itemById(key)
            if key in self._manual and inp.value > 0:
                continue
            self._filled[key] = val
            if abs(inp.value - val) > 1e-9:
                inp.value = val

    def _plan(self, lo, hi, grip):
        """Stock plan for the chosen stock mode. Raises ValueError when the part doesn't fit."""
        mode, i = self._mode(), self.inputs
        val = lambda k: max(0.0, i.itemById(k).value)
        # Dovetail, or flat stock on the dovetail edge: either way the stock reaches one dovetail
        # depth down into the jaws' pocket, below the material under the part.
        dovetail = self._under_part(grip) > 0
        if mode == om.MODE_REL_BOX:
            rule = self._rule()
            if dovetail:   # the dovetail (or the pocket the stock sits in) is below the material under the part
                rule = om.StockRule(rule.xy, rule.top, rule.bottom + grip['depth_cm'], rule.round_to)
            return om.plan_stock(lo, hi, rule)
        if mode == om.MODE_FIX_BOX:
            plan = om.plan_fixed_box(lo, hi, (val('fx'), val('fy'), val('fz')), val('top'))
            if dovetail and plan.face_bottom < grip['depth_cm'] - 1e-9:
                raise ValueError('Not enough stock under the part for the .080 dovetail.' if grip['type'] ==
                                 nm.GRIP_DOVETAIL else 'Not enough stock under the part to reach down into '
                                 'the dovetail jaws.')
            return plan
        if mode in (om.MODE_REL_CYL, om.MODE_FIX_CYL):
            fixed = mode == om.MODE_FIX_CYL
            return om.plan_cylinder(lo, hi, self._axis(), radial=val('radial'), ends=val('ends'),
                                    top=val('top'), bottom=val('bottom'), round_to=val('round'),
                                    diameter=val('cdia') if fixed else None,
                                    length=val('clen') if fixed else None)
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
                raise ValueError('Chuck stacks can\'t be built yet (chuck support isn\'t finished).')
            if (grip['type'] == nm.GRIP_DOVETAIL or grip.get('edge_of')) and getattr(plan, 'shape', 'box') != 'box':
                raise ValueError('Dovetail jaws need box stock (Relative or Fixed size box).')
            if grip['type'] == nm.GRIP_DOVETAIL:
                dv = om.size_dovetail(plan.size[1], grip, ratio, clamp)
            elif st and st.get('jaws'):
                om.check_flat_clamp(self._grip_width(plan, None), clamp)
        except ValueError as ex:
            sj = (st.get('jaws') or {}) if st else {}
            where = ' (jaws reversed)' if sj.get('reversed') or sj.get('position') == 'R' else ''
            self.fit_error = '{}{} {}'.format(ex, where, self._fits_hint(plan.size[1], ratio))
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
        replaced one is hidden as '(old)', not deleted. Returns a line for the message."""
        from . import fusion_stack, fusion_setup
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
                point, ax, ay, az, width = qo.held_pose(part_lo, part_hi, pose, self._op_turn(key))
            held = X.held_frame(S, point, ax, ay, az)
            if pose != qo.POSE_TOP or self._op_turn(key) or self._op_x_dir(key) is not None:
                # Not the plain flip: a setup without a stack plate takes its WCS axes from this.
                self.held_axes[key] = (X.axis(held, 0), X.axis(held, 2))
            if self._extra_stack(key):
                wanted[key] = (self._extra_stack(key), width, held)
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
        self.widths = {}
        setups = fusion_setup.has_setups(_app())

        def label_of(key):
            return 'Prep' if key == 'prep' else qo.name(qo.number(key))

        def take_out(key):
            """The old stack goes: hidden if setups might use it, deleted otherwise."""
            if setups:
                if fusion_stack.retire_stack(design, key):
                    self.retired.append(label_of(key))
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
            if same and old_w.get(key) is not None and abs(old_w[key] - width) > 1e-4:
                # Same stack, different width (e.g. a wider block): lay the jaws out again in place.
                try:
                    if fusion_stack.reposition_stack(design, self.lib, st, width, 0.0, key=key, held=held):
                        self.extra_placed[key], self.held_frames[key], self.kept[key] = st, held, True
                        self.widths[key] = width
                        notes.append('{} stack "{}" re-set to the new {}.'.format(
                            label, st['name'], 'jaw gap. If its pocket was already cut, run Soft Jaws again'
                            if jaw is not None and jaw['kind'] == nm.SOFT_JAW else 'width'))
                        continue
                except Exception as ex:
                    disturbed = True
                    trail.step('{} re-set failed ({}), rebuilding'.format(key, ex))
                same = False
            if same and X.close(old_held[key], held, 1e-3):
                trail.step('OK: {} stack kept (did not move)'.format(key))
                self.extra_placed[key], self.held_frames[key], self.kept[key] = st, held, True
                self.widths[key] = width
                notes.append('{} stack "{}" kept as it was.'.format(label, st['name']))
                continue
            if same:
                try:
                    delta = X.mul(held, X.inv(old_held[key]))
                    if fusion_stack.shift_stack(design, key, delta):
                        self.extra_placed[key], self.held_frames[key], self.kept[key] = st, held, True
                        self.widths[key] = width
                        notes.append('{} stack "{}" moved with the {}.'.format(
                            label, st['name'], 'block' if key == 'prep' else 'part (soft jaws included)'))
                        continue
                except Exception as ex:
                    disturbed = True
                    trail.step('{} move failed ({}), rebuilding'.format(key, ex))
            # Check the new stack BEFORE taking the old one out.
            problem = None
            if (self.lib.item(st.get('fixture')) or {}).get('kind') == nm.CHUCK:
                problem = 'is a chuck stack; chuck support isn\'t finished yet.'
            elif nm.grip_of(jaw)['type'] == nm.GRIP_DOVETAIL:
                problem = 'has dovetail jaws; pick a flat or soft-jaw stack.'
            else:
                try:
                    # Soft jaws on a range that may not be theirs: _check_gaps has warned about the gap.
                    if not (jaw is not None and jaw['kind'] == nm.SOFT_JAW and self.lib.range_note(st)):
                        om.check_flat_clamp(width, self.lib.clamp_range(st))
                except ValueError as ex:
                    problem = str(ex)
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
                                '(Ctrl/Cmd+Z), or fix this and run Orient Part again.')
                    # Keep its saved position so Soft Jaws and the next Orient still know it.
                    if key in old_held and not disturbed:
                        self.held_frames[key] = old_held[key]
                    if key in old_ids:
                        self.extra_placed[key] = self.lib.stacks.get(old_ids[key]) or {'id': old_ids[key]}
                    if key in old_w and not disturbed:
                        self.widths[key] = old_w[key]
                notes.append('{} stack "{}" {}{}'.format(label, st['name'], problem, left))
                continue
            if group is not None or fusion_stack._group(design, create=False, key=key) is not None:
                take_out(key)
            try:
                trail.step('OK: placing {} stack {}'.format(key, st['name']))
                fusion_stack.place_stack(design, self.lib, st, width, 0.0, key=key, held=held)
                self.extra_placed[key], self.held_frames[key] = st, held
                self.widths[key] = width
                notes.append('{} stack "{}" placed.'.format(label, st['name']))
            except Exception as ex:
                notes.append('{} stack "{}" not placed: {}'.format(label, st['name'], ex))
        self.prep_kept = self.kept.get('prep', False)
        # Always rewrite: dropped stacks must not leave stale entries behind.
        design.attributes.add(ATTR, 'held_frames', json.dumps(self.held_frames))
        design.attributes.add(ATTR, 'extra_stacks', json.dumps(
            {k: v.get('id') for k, v in self.extra_placed.items()}))
        design.attributes.add(ATTR, 'extra_widths', json.dumps(self.widths))
        _save(design, 'QuickStack: Prep / OP 2+ stacks')
        return ('\n' + '\n'.join(notes)) if notes else ''

    def _fits_hint(self, stock_w, ratio):
        """Which stacks on this machine could hold a stock this wide."""
        fits = []
        for st in self.lib.stacks_for(self._machine()['id']):
            if not st.get('jaws'):
                fits.append(st['name'])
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
        lines = [first,
                 'Part   {} × {} × {}'.format(self._fmt(hi[0] - lo[0]), self._fmt(hi[1] - lo[1]),
                                              self._fmt(hi[2] - lo[2]))]
        if dv:
            lines.append('Top stock {}   Under part (above flats) {}'.format(
                self._fmt(plan.face_top), self._fmt(plan.face_bottom - dv.depth)))
            lines.append('Dovetail {} wide ({:.0%}), flats {}, {} deep'.format(
                self._fmt(dv.width), dv.width / sy, self._fmt(dv.flat), self._fmt(dv.depth)))
            lines.extend('⚠ ' + w for w in dv.warnings)
        else:
            lines.append('Top stock {}   Bottom stock {}'.format(self._fmt(plan.face_top),
                                                                self._fmt(plan.face_bottom)))
        if not self.built:                            # a built job's OP 1 keeps the WCS it has
            lines.append('OP 1 WCS: {} ({})'.format(
                WCS_LABELS[qd.op1_wcs(self._machine(), self.qs_cfg)],
                'from Settings' if qd.get(self.qs_cfg)['op1_wcs'] else 'set on this machine'))
        st = self._stack()
        clamp = self.lib.clamp_range(st) if st else None
        if clamp:
            lines.append('Jaws close on {} (these jaws clamp {:.1f}-{:.1f} mm, jaw position {})'.format(
                self._fmt(dv.width if dv else sy), clamp[0] * 10, clamp[1] * 10, st['jaws']['position']))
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
        problems = [ln for ln in lines if ln.startswith('✖') or
                    (ln.startswith('⚠') and not (msg and ln == '⚠ ' + msg))]
        self.inputs.itemById('readout').text = '\n'.join(ln for ln in lines if ln not in problems)
        self._status(problems)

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
        if inp.id == 'turn_l':
            self.turns += 1
        elif inp.id == 'turn_r':
            self.turns -= 1
        elif inp.id == 'flip':
            self.flipped = not self.flipped
        elif inp.id in ('stock_mode', 'cyl_axis'):
            self._stock_visibility()
        elif inp.id in ('fx', 'fy', 'fz', 'cdia', 'clen') or inp.id.endswith('_gap'):
            # Typed by the user (not QuickStack's own fill): keep it. 0 goes back to following the part.
            val = adsk.core.ValueCommandInput.cast(inp).value
            if val <= 0:
                self._manual.discard(inp.id)
            elif abs(val - self._filled.get(inp.id, -1.0)) > 1e-9:
                self._manual.add(inp.id)
        elif inp.id == 'machine':
            self._load_rule()
            self._load_stacks()
            self._dv_visibility()
        elif inp.id in ('stack', 'op1grip'):
            self._dv_visibility()
        elif inp.id == 'op_count' or inp.id.endswith('_pose') or (inp.id.startswith('stack_') and inp.id != 'stack'):
            if inp.id.startswith('stack_'):            # another stack opens differently: pick the gap again
                self._manual.discard(inp.id[len('stack_'):] + '_gap')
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
        elif inp.id.endswith('_xkeep'):
            # Ticked or not, the box is empty: forget any edge remembered from earlier in this
            # dialog, so the tick box decides (saved edge or the usual way round).
            self.__dict__.setdefault('_op_picks', {}).pop((inp.id[:-len('_xkeep')], 'edge'), None)
        elif inp.id in ('face', 'xedge', 'mode'):
            self.turns, self.flipped = 0, False   # new picks start a fresh orientation
            if inp.id == 'face':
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
                                 'Run Orient Part again and pick a stack that fits.'.format(ex), 'QuickStack')
                return
            if getattr(self, 'op_error', None):
                self._clear_cg()
                _ui().messageBox('Nothing was built.\n\n{}'.format(ex), 'QuickStack')
                return
            raise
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
            was_solid = not names & {'Stock outline', 'Stock section (dovetail)', 'Stock bar'}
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
        self.retired = []
        # A stack that has to be built needs all its fixtures: check BEFORE the old one is taken out.
        if cur_stack and not (self.op1_kept and fusion_stack.placed_pieces(design, self.lib, cur_stack, 'op1')):
            problem = fusion_stack.stack_problem(self.lib, cur_stack)
            if problem:
                _ui().messageBox('Nothing was changed: the OP 1 stack "{}" can\'t be placed.\n\n{}\n\nThen run '
                                 'Orient Part again, or pick another stack.'.format(cur_stack['name'], problem),
                                 'QuickStack')
                return
        trail.step('OK: freeing the stock from the OP 1 stack')
        if not self.op1_kept:
            # Different stack (or none): the old one is hidden, not deleted, while setups use it.
            if setups:
                if fusion_stack.retire_stack(design, 'op1'):
                    self.retired.append('OP 1')
            else:
                fusion_stack.remove_stack(design, 'op1')
        fusion_stack.unjoint_stock(design)       # same stock body, back at the origin to resize
        trail.step('OK: removing old part seat')
        _remove_seat(design, self.part)     # old joint goes before the stock it points at
        m_part = adsk.core.Matrix3D.create()
        m_part.setWithArray(o.matrix16(t))
        resized = False
        if stock_occ is not None and shape != 'solid':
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
        self._stock_how = ('\nStock resized in place: toolpath picks on it are kept.' if resized else
                           '\nStock from solid kept as it is.' if keep_solid else '')

        # Place the part with a rigid joint (timeline feature) instead of moving the occurrence:
        # an occurrence move only sticks if Fusion captures it, and here it didn't.
        m = adsk.core.Matrix3D.create()
        m.setWithArray(o.matrix16(t))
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
               'op_count': self._op_count()}
        # Every op's fields, also past the count: lowering Setups and raising it again brings them back.
        for k in qo.all_later_keys():
            job.update({'stack_' + k: (self._extra_stack(k) or {}).get('id'), k + '_wcs': self._op_wcs(k),
                        k + '_offset': self._op_offset(k), k + '_pose': self._op_pose(k),
                        k + '_turn': qo.TURNS[self._op_turn(k)],
                        k + '_face_n': list(self._op_face_normal(k) or []) or None,
                        k + '_x_dir': list(self._op_x_dir(k) or []) or None})
            if qo.number(k) <= self._op_count():       # past the count: the saved gap stays (kept below)
                job.update({k + '_gap': self.gaps.get(k),
                            k + '_gap_set': k in self.gaps and k + '_gap' in self._manual})
        # Keep what other commands saved on the job (Soft Jaws' depth, tool and gap).
        try:
            prev = json.loads(design.attributes.itemByName(ATTR, 'job').value)
        except Exception:
            prev = {}
        for key, val in prev.items():
            if key not in job:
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

        trail.step('OK: saving')
        saved_where = _save(design, 'QuickStack: oriented')
        stack_note, stack_err = '', None
        if stack and moved:
            try:
                trail.step('OK: placing stack {}'.format(stack['name']))
                res = None
                if self.op1_kept:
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
                            if fusion_stack.retire_stack(design, 'op1'):
                                self.retired.append('OP 1')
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
                self._op1_stock_frame = res['occ']['stock']
                trail.step('OK: saving after the stack')
                _save(design, 'QuickStack: stack placed')
            except Exception as ex:
                from . import __version__
                stack_err = '{}\n\nQuickStack {}, last step: {}'.format(ex, __version__, trail.LAST[0])
        sx, sy, sz = plan.size
        if not moved:
            _ui().messageBox(_retired_note(getattr(self, 'retired', [])).strip() + '\n\n' +
                'The stock was built, but the part did not end up where the preview put it.\n'
                'Details (for the log):\n\n{}\nwanted  {}\nactual  {}'.format(
                    err or '', _fmt_matrix(m), _fmt_matrix(self.part.transform2)),
                'QuickStack')
            return
        if stack_err:
            _ui().messageBox('Part and stock are placed and saved, but the stack failed:\n\n'
                             + stack_err + _retired_note(getattr(self, 'retired', [])), 'QuickStack')
            return

        extra_note = self._place_extra_stacks(design, plan, dv) if moved and not stack_err else ''
        extra_note += _retired_note(getattr(self, 'retired', []))
        # Read the dialog now: finish() may run after it has closed.
        op_count = self._op_count()
        op_choices = [(n, k, self._op_wcs(k), self._op_offset(k),
                       qo.pose_signature(self._op_pose(k), self._op_turn(k), self._op_face_normal(k),
                                         self._op_x_dir(k)))
                      for n, k in self._later()]

        def finish():
            setup_note = ''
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
                        axes=getattr(self, 'held_axes', {}).get(k)))
                res = fusion_setup.build_setups(_app(), self.part, _top_occ(design, STOCK_NAME), fixtures,
                                                dovetail=dv is not None,
                                                machine_url=machine.get('fusion_machine', ''),
                                                prep_fixtures=fusion_stack.workholding_occurrences(design, 'prep'),
                                                prep_machine_url=mach_url(placed['prep']) if 'prep' in placed else None,
                                                op1_kept=getattr(self, 'op1_kept', False),
                                                prep_kept=getattr(self, 'prep_kept', False),
                                                op1_wcs=qd.op1_wcs(machine, self.qs_cfg),
                                                later=later, op_count=op_count)
                if dv is not None and 'Prep' in res:
                    try:
                        from . import fusion_prep
                        from .fusion_register import load_config
                        cfg = load_config()
                        cam = fusion_setup._cam(_app())
                        prep = fusion_setup.find_setup(cam, fusion_setup.PREP_NAME)
                        if prep is not None:
                            trail.step('OK: filling prep template')
                            res['Prep'] = res['Prep'] + fusion_prep.fill_prep(
                                cam, prep, _top_occ(design, STOCK_NAME), dv,
                                cfg.get('prep_template'), qd.generate(cfg),
                                stock_kept=resized,
                                template_url=None)
                    except Exception as ex:
                        res['Prep'] = res['Prep'] + ['Prep toolpaths not filled: {}'.format(ex)]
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
                trail.step('OK: hiding rigging, saving')
                _hide_rigging(design)
                _save(design, 'QuickStack: setups')
                trail.step('OK: done')
            except Exception as ex:
                try:
                    from . import fusion_setup
                    fusion_setup.clear_api_error()
                except Exception:
                    pass
                setup_note = ('\n\nSetups were not created: {}\nThe stock and stack are saved. In Manufacture, '
                              'try Setup > New Setup. If Fusion makes one, delete it and run Orient Part '
                              'again (click OK) to add the setups.'.format(ex))
            _ui().messageBox('Stock {} × {} × {} on {}.{}{}{}'.format(
                self._fmt(sx), self._fmt(sy), self._fmt(sz), machine['name'],
                getattr(self, '_stock_how', '') + stack_note + extra_note, setup_note,
                saved_where), 'QuickStack')

        from . import fusion_setup as _fs
        if _fs.has_setups(_app()):
            # Existing setups (with toolpaths): changing them inside this command has crashed
            # Fusion, so they're updated right after it closes.
            trail.step('OK: setups will be updated after the dialog closes')
            _fs.queue_call(finish)
        else:
            finish()


def _retired_note(retired):
    if not retired:
        return ''
    return ('\nOld {} stack(s) were hidden, not deleted: look for "Workholding ... (old N)" in the browser. '
            'Setups may still use them as fixtures. Only delete one once no setup lists its pieces as fixtures '
            '(check each setup\'s Fixture tab).'.format(', '.join(retired)))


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


def local_jobs():
    """Local folder for jobs when 'Keep jobs local' is on in Settings, else None."""
    from .fusion_register import load_config
    cfg = load_config()
    return cfg.get('local_folder') if cfg.get('local_jobs') and cfg.get('local_folder') else None


def _job_name(design):
    named = design.attributes.itemByName(ATTR, 'source_name')
    src = design.attributes.itemByName(ATTR, 'source_step')
    if named:
        return named.value
    return os.path.splitext(os.path.basename(src.value))[0] if src else 'QuickStack Job'


def _save(design, note):
    app = _app()
    try:
        doc = design.parentDocument                  # this job, even if another one is showing
    except Exception:
        doc = app.activeDocument
    folder = local_jobs()
    if folder:
        # Never saved to the cloud: export the whole job as .f3d to the local folder, under a
        # name this job keeps, so two jobs with the same part name don't overwrite each other.
        from .names import safe_file_name
        folder = os.path.normpath(os.path.expanduser(folder))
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
        return '\nExported to {} (not saved to the cloud).'.format(path)
    if doc.dataFile is None:
        name = _job_name(design)
        folder = _jobs_folder(app) or app.data.activeFolder or app.data.activeProject.rootFolder
        doc.saveAs(name, folder, 'QuickStack job', '')
        return '\nSaved as "{}" in {}.'.format(name, folder.name)
    doc.save(note)
    return '\nSaved.'


def _set_param(design, name, cm, comment):
    params = design.userParameters
    p = params.itemByName(name)
    if p is None:
        params.add(name, adsk.core.ValueInput.createByReal(cm), design.unitsManager.defaultLengthUnits,
                   comment)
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


def _can_resize(design, plan, dv):
    """Would _resize_stock be able to keep the same stock body for this plan? (Same checks, no
    changes.) A stock that setups use must never be deleted, so Orient asks this first."""
    occ = _top_occ(design, STOCK_NAME)
    if occ is None:
        return False
    sketches = {sk.name: sk for sk in occ.component.sketches}
    shape = getattr(plan, 'shape', 'box')
    if shape == 'box':
        sk = sketches.get('Stock section (dovetail)' if dv is not None else 'Stock outline')
        if sk is None or ('Stock section (dovetail)' in sketches) != (dv is not None):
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
    if shape == 'box':
        sk = sketches.get('Stock section (dovetail)' if dv is not None else 'Stock outline')
        if sk is None or ('Stock section (dovetail)' in sketches) != (dv is not None):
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
        if shape == 'box' and dv is not None:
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

class _OrientCreated(adsk.core.CommandCreatedEventHandler):
    adjust = False

    def notify(self, args):
        try:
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
                        _ui().messageBox('Orient failed:\n' + traceback.format_exc(), 'QuickStack')

            class Destroy(adsk.core.CommandEventHandler):
                def notify(self, a):
                    ctl.destroy()

            class Validate(adsk.core.ValidateInputsEventHandler):
                def notify(self, a):
                    # Invalid inputs make Fusion stop and undo the preview (the part snaps back
                    # to its imported orientation), so a stack that can't hold the stock does NOT
                    # invalidate here: the readout shows it and OK refuses to build.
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
    (ORIENT_CMD, 'Orient Part', 'Orient the part on the machine and size the stock.', 'orient',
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
