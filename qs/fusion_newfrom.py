"""New From Job: program a new part the way an existing job is programmed.

One page: parent job, new job name, orientation (keep the parent's, or re-pick for mirrored parts).
Build captures the parent's real operations per setup, then runs the normal New Job -> Orient Part
-> Build path with the parent's machine, stacks and stock settings as Orient's defaults. The new
setups get the parent's operations (never generated) and a list of what to re-pick.

The parent job is only read: it is never changed, saved or closed."""

import json
import os
import traceback

import adsk.core
import adsk.cam
import adsk.fusion

from . import trail
from . import newfrom as NF

ATTR = 'QuickStack'
BROWSE = 'Pick a job file on this computer (.f3d)...'
PART_FILE = 'A file on this computer (pick below)'
_handlers = []


def _app():
    return adsk.core.Application.get()


def _ui():
    return _app().userInterface


def _design_of(doc):
    try:
        d = adsk.fusion.Design.cast(doc.products.itemByProductType('DesignProductType'))
        if d is not None:
            return d
    except Exception:
        pass
    try:                                   # the active document, whichever workspace is showing
        if doc == _app().activeDocument:
            from .fusion_register import active_design
            return active_design()
    except Exception:
        pass
    return None


def _job_of(doc):
    """The QuickStack job record of an open document, or None."""
    try:
        design = _design_of(doc)
        a = design.attributes.itemByName(ATTR, 'job') if design else None
        return json.loads(a.value) if a else None
    except Exception:
        return None


def _open_jobs():
    """[(label, document)] of open QuickStack jobs, the active one first. Every open document and
    why it was or wasn't listed goes to the log."""
    app = _app()
    out = []
    try:
        active_name = app.activeDocument.name
    except Exception:
        active_name = None
    for k in range(app.documents.count):
        doc = app.documents.item(k)
        try:
            name = doc.name
        except Exception:
            name = '?'
        design = _design_of(doc)
        if design is None:
            why = 'no design could be read'
        elif _job_of(doc) is not None:
            why = 'QuickStack job'
            out.append((name, doc))
        elif _op_count(doc) > 0:
            why = 'programmed, not a QuickStack job (machine and stacks picked in Orient)'
            out.append((name + '  (programmed, not QuickStack)', doc))
        elif design.attributes.itemByName(ATTR, 'source_name') is not None:
            why = 'QuickStack job never oriented or programmed'
        else:
            why = 'no operations, not a QuickStack job'
        trail.step('New From Job: open document {!r}: {}'.format(name, why))
    out.sort(key=lambda x: (x[0] != active_name, x[0].lower()))
    return out


def _op_count(doc):
    cam = _cam_of(doc)
    try:
        return cam.allOperations.count if cam is not None else 0
    except Exception:
        return 0


def _saved_jobs():
    """[(label, path)] of jobs exported to the local jobs folder (Keep jobs local), newest first."""
    try:
        from .fusion_job import local_jobs
        folder = local_jobs()
        if not folder or not os.path.isdir(folder):
            return []
        files = [os.path.join(folder, f) for f in os.listdir(folder) if f.lower().endswith('.f3d')]
        files.sort(key=os.path.getmtime, reverse=True)
        return [('Saved: ' + os.path.splitext(os.path.basename(f))[0], f) for f in files[:40]]
    except Exception:
        return []


def _open_designs():
    """[(label, document)] of open designs that aren't QuickStack jobs: a part opened with File > Open
    (any format Fusion reads, SolidWorks and Parasolid included)."""
    app = _app()
    out = []
    for k in range(app.documents.count):
        doc = app.documents.item(k)
        try:
            design = adsk.fusion.Design.cast(doc.products.itemByProductType('DesignProductType'))
        except Exception:
            design = None
        if design is not None and _job_of(doc) is None and _op_count(doc) == 0:
            out.append(('Open: ' + doc.name, doc))
    return out


def _part_errors(part_doc, part_path):
    """Why the picked part can't be used (checked before anything is made)."""
    from .fusion_job import LOCAL_CAD
    if part_doc is not None:
        return [] if part_doc.isValid else ['The picked part design was closed. Pick it again.']
    if not part_path:
        return ['Pick the new part: Choose part file, or a design you have open.']
    if not os.path.exists(part_path):
        return ['The new part file was not found: {}'.format(part_path)]
    ext = os.path.splitext(part_path)[1].lower()
    if ext not in LOCAL_CAD:
        return ['{} is a {} file. Fusion only opens that through its cloud translator, which an add-in '
                'can\'t do from a file on disk. Open it with File > Open (or upload it to the Data Panel and '
                'open it), then run New From Job and pick it under Part.\n(Opened straight from disk: STEP, '
                'IGES, SAT, SMT, F3D.)'.format(os.path.basename(part_path), ext)]
    return []


def _cam_of(doc):
    try:
        return adsk.cam.CAM.cast(doc.products.itemByProductType('CAMProductType'))
    except Exception:
        return None


def _picked(op):
    """Titles of the geometry selections this operation has (contours, faces, edges, points...).
    Template-made operations come over without them, so these are what to re-pick."""
    out = []
    try:
        params = op.parameters
        for k in range(params.count):
            p = params.item(k)
            try:
                v = p.value
                kind = getattr(v, 'objectType', '') or ''
                if 'CadObjectParameterValue' in kind:
                    if len(v.value) > 0:
                        out.append(p.title)
                elif 'CadContours2dParameterValue' in kind:
                    if v.getCurveSelections().count > 0:
                        out.append(p.title)
            except Exception:
                continue
    except Exception:
        pass
    return out


def created(args):
    try:
        cmd = args.command
        i = cmd.commandInputs
        dd = adsk.core.DropDownStyles.TextListDropDownStyle
        trail.start('New From Job: dialog')
        jobs = _open_jobs()
        saved = _saved_jobs()
        pj = i.addDropDownCommandInput('parent', 'Parent', dd)
        for k, (lab, _) in enumerate(jobs):
            pj.listItems.add(lab, k == 0)
        for k, (lab, _) in enumerate(saved):
            pj.listItems.add(lab, not jobs and k == 0)
        pj.listItems.add(BROWSE, not jobs and not saved)
        pj.tooltip = ('The job to copy: an open QuickStack job (it must have been through Orient Part), a '
                      'job in your local jobs folder, or any job .f3d on this computer. Saved files open '
                      'as a copy; the file is not changed.')
        parts = _open_designs()
        pd = i.addDropDownCommandInput('part', 'Part', dd)
        pd.listItems.add(PART_FILE, True)
        for lab, _ in parts:
            pd.listItems.add(lab, False)
        pd.tooltip = ('The new part: a STEP, IGES, SAT, SMT or F3D file, or any design you have open. For '
                      'SolidWorks, Parasolid, Inventor and other formats, open the file with File > Open first.')
        i.addTextBoxCommandInput('part_file', 'File', 'No file chosen', 1, True)
        i.addBoolValueInput('part_browse', 'Choose part file…', False, '', False)
        nm_in = i.addStringValueInput('job_name', 'Name', '')
        nm_in.tooltip = 'Name of the new job. Leave blank to use the new part\'s file name.'
        od = i.addDropDownCommandInput('orient', 'Orient', dd)
        od.listItems.add(NF.KEEP_ORIENTATION, True)
        od.listItems.add(NF.REPICK_ORIENTATION, False)
        od.tooltip = ('Keep the parent\'s: the new part sits the same way (it must be modelled the same '
                      'way round). Re-pick: Orient Part opens for new face and X picks (mirrored parts).')
        i.addTextBoxCommandInput('note', '', 'Build opens Orient Part for the new part with '
                                 'the parent\'s machine, stacks and stock settings. The parent job is not '
                                 'changed.', 3, True)
        state = {'jobs': dict(jobs), 'saved': dict(saved), 'parts': dict(parts), 'path': None}
        try:
            cmd.okButtonText = 'Build'
        except Exception:
            pass

        class Changed(adsk.core.InputChangedEventHandler):
            def notify(self, a):
                try:
                    inp = a.input
                    if inp.id != 'part_browse':
                        return
                    from .fusion_job import ANY_CAD_FILTER
                    dlg = _ui().createFileDialog()
                    dlg.title = 'QuickStack: new part'
                    dlg.filter = ANY_CAD_FILTER
                    if dlg.showOpen() == adsk.core.DialogResults.DialogOK:
                        state['path'] = dlg.filename
                        ins = a.inputs
                        ins.itemById('part_file').text = os.path.basename(dlg.filename)
                        part = ins.itemById('part')
                        for k in range(part.listItems.count):
                            it = part.listItems.item(k)
                            it.isSelected = it.name == PART_FILE
                        errs = _part_errors(None, dlg.filename)
                        if errs:                      # say so now, not at Build
                            _ui().messageBox('\n'.join(errs), 'QuickStack')
                except Exception:
                    _ui().messageBox(traceback.format_exc(), 'QuickStack')

        class Validate(adsk.core.ValidateInputsEventHandler):
            def notify(self, a):
                try:
                    ins = a.inputs
                    file_mode = ins.itemById('part').selectedItem.name == PART_FILE
                    ins.itemById('part_file').isVisible = file_mode
                    ins.itemById('part_browse').isVisible = file_mode
                    if file_mode and not state['path']:
                        a.areInputsValid = False      # Build waits for a part
                except Exception:
                    pass

        hc, hv = Changed(), Validate()
        cmd.inputChanged.add(hc)
        cmd.validateInputs.add(hv)
        _handlers.extend([hc, hv])

        class Execute(adsk.core.CommandEventHandler):
            def notify(self, a):
                inp = a.command.commandInputs
                psel = inp.itemById('part').selectedItem
                part_doc = state['parts'].get(psel.name) if psel and psel.name != PART_FILE else None
                part_path = None if part_doc is not None else state['path']
                errs = _part_errors(part_doc, part_path)
                if errs:                              # before the parent file is opened or anything made
                    _ui().messageBox('\n'.join(errs), 'QuickStack')
                    return
                sel = inp.itemById('parent').selectedItem
                if sel and sel.name in state['saved']:
                    doc = _open_job_file(state['saved'][sel.name])
                    if doc is None:
                        return
                elif sel and sel.name == BROWSE:
                    doc = _open_job_file()
                    if doc is None:
                        return
                else:
                    doc = state['jobs'].get(sel.name) if sel else None
                _build(doc,
                       inp.itemById('job_name').value.strip(),
                       inp.itemById('orient').selectedItem.name == NF.KEEP_ORIENTATION,
                       part_doc, part_path)

        h = Execute()
        cmd.execute.add(h)
        _handlers.append(h)
    except Exception:
        _ui().messageBox(traceback.format_exc(), 'QuickStack')


def _open_job_file(path=None):
    """Open a job saved on this computer (asking for it when no path is given) as a new, unsaved
    copy; the file itself is only read. Returns the document, or None if cancelled or not opened."""
    app, ui = _app(), _ui()
    if path is None:
        dlg = ui.createFileDialog()
        dlg.title = 'QuickStack: the PARENT job to copy (.f3d), not the new part'
        dlg.filter = 'Fusion archive (*.f3d)'
        if dlg.showOpen() != adsk.core.DialogResults.DialogOK:
            return None
        path = dlg.filename
    trail.step('New From Job: opening {}'.format(path))
    try:
        im = app.importManager
        doc = im.importToNewDocument(im.createFusionArchiveImportOptions(path))
    except Exception:
        trail.step('New From Job: open failed\n' + traceback.format_exc())
        doc = None
    if doc is None:
        ui.messageBox('Could not open {}.\n\nOpen it with File > Open instead, then run New From Job '
                      'and pick it from the Parent list.'.format(os.path.basename(path)), 'QuickStack')
        return None
    if _job_of(doc) is None and _op_count(doc) == 0:
        ui.messageBox('{} has no QuickStack settings and no operations to copy. It was opened as an '
                      'unsaved copy; close it without saving.'.format(os.path.basename(path)), 'QuickStack')
        return None
    return doc


def _build(parent_doc, job_name, keep_orientation, part_doc=None, part_path=None):
    ui = _ui()
    try:
        trail.step('New From Job: Build')
        job = _job_of(parent_doc) if parent_doc is not None else None
        plain = parent_doc is not None and job is None     # programmed without QuickStack
        cam = _cam_of(parent_doc) if parent_doc is not None else None
        setups, slot_of = {}, {}
        if cam is not None:
            all_setups = [cam.setups.item(k) for k in range(cam.setups.count)]
            slot_of = NF.slots_for([s.name for s in all_setups])
            setups = {s.name: s for s in all_setups if s.name in slot_of}
            trail.step('New From Job: parent setups -> {}'.format(slot_of))
        counts = {n: s.allOperations.count for n, s in setups.items()}
        errs = NF.check(job, counts, None, os.path.exists, plain=plain)
        if parent_doc is not None and cam is None:
            errs.append('The parent job\'s Manufacture data could not be read. Open its Manufacture '
                        'workspace once, then try again.')
        if errs:                                   # every check before anything is made
            ui.messageBox('\n'.join(errs), 'QuickStack')
            return

        # Capture the parent's real operations (read only) and note what needs re-picking.
        seed_id = NF.build_seed({}, '', False, {})['id']
        from . import fusion_templates as ft
        repick = {}
        for name, s in setups.items():
            slot = slot_of[name]
            trail.step('New From Job: capturing {} ({} operations)'.format(name, counts[name]))
            if not ft.capture(s, seed_id, slot):
                continue
            items = []
            for op in s.allOperations:
                titles = _picked(op)
                if titles:
                    items.append('{} > {}: {}'.format(name, op.name, ', '.join(titles)))
            repick[slot] = items
        parent_name = parent_doc.name
        seed = NF.build_seed(job or {}, parent_name, keep_orientation, repick, seed_id,
                             ops={slot_of[n]: counts[n] for n in setups if slot_of[n] in repick})
        trail.step('New From Job: seed {}'.format(json.dumps({k: v for k, v in seed.items() if k != 'repick'})))
        try:
            parent_design = adsk.fusion.Design.cast(parent_doc.products.itemByProductType('DesignProductType'))
            choices = ft.job_choices(parent_design)
        except Exception:
            choices = {}
        trail.step('New From Job: parent {}, {} setups captured'.format(parent_name, len(repick)))
        from .fusion_job import _new_job, SRC_FILE, SRC_OPEN
        if part_doc is not None:
            part_doc.activate()                  # New Job copies the active design's bodies; never closed
            _new_job(SRC_OPEN, None, templates=choices or None, seed=seed, job_name=job_name or None)
        else:
            _new_job(SRC_FILE, None, templates=choices or None, seed=seed, job_name=job_name or None,
                     part_path=part_path)
    except Exception:
        ui.messageBox('New From Job failed:\n' + traceback.format_exc(), 'QuickStack')
