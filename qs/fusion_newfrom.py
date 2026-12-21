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
        elif design.attributes.itemByName(ATTR, 'source_name') is not None:
            why = 'QuickStack job never oriented (run Orient Part on it first)'
        else:
            why = 'not a QuickStack job'
        trail.step('New From Job: open document {!r}: {}'.format(name, why))
    out.sort(key=lambda x: (x[0] != active_name, x[0].lower()))
    return out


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
        if design is not None and _job_of(doc) is None:
            out.append(('Open: ' + doc.name, doc))
    return out


def _part_errors(part_doc, part_path):
    """Why the picked part can't be used (checked before anything is made)."""
    from .fusion_job import LOCAL_CAD
    if part_doc is not None:
        return [] if part_doc.isValid else ['The picked part design was closed. Pick it again.']
    if not part_path:
        return ['Pick the new part: click Choose part file.']
    if not os.path.exists(part_path):
        return ['The new part file was not found: {}'.format(part_path)]
    ext = os.path.splitext(part_path)[1].lower()
    if ext not in LOCAL_CAD:
        return ['{} is a {} file. Fusion only opens that through its cloud translator, which an add-in '
                'can\'t do from a file on disk. Open it with File > Open (or upload it to the Data Panel and '
                'open it), then run New From Job with Part from: The open design.\n(Opened straight from disk: STEP, '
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
        trail.KEEP_UNTIL[0] = None
        trail.start('New From Job: dialog')
        trail.keep()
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
        # The new part: the same three choices as New Job's "Part from".
        from .fusion_job import SRC_FILE, SRC_OPEN, SRC_PANEL, SRC_BY_KEY, _panel_designs
        from .fusion_register import load_config
        from . import defaults as qd
        start = SRC_BY_KEY[qd.get(load_config())['newfrom_part_from']]   # Settings > Defaults
        src = i.addDropDownCommandInput('source', 'Part from', dd)
        for lab in (SRC_FILE, SRC_OPEN, SRC_PANEL):
            src.listItems.add(lab, lab == start)
        i.addTextBoxCommandInput('part_file', 'File', 'No file chosen', 1, True)
        i.addBoolValueInput('part_browse', 'Choose part file…', False, '', False)
        parts = _open_designs()
        op = i.addDropDownCommandInput('open_part', 'Design', dd)
        for k, (lab, _) in enumerate(parts):
            op.listItems.add(lab, k == 0)
        if not parts:
            op.listItems.add('(no other design open)', True)
        files = _panel_designs()
        pf = i.addDropDownCommandInput('panel_file', 'Design', dd)
        for k, (lab, _) in enumerate(files):
            pf.listItems.add(lab, k == 0)
        if not files:
            pf.listItems.add('(no designs in the open Data Panel folder)', True)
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
        state = {'jobs': dict(jobs), 'saved': dict(saved), 'parts': dict(parts), 'files': dict(files),
                 'path': None}

        def show(ins):
            mode = ins.itemById('source').selectedItem.name
            ins.itemById('part_file').isVisible = mode == SRC_FILE
            ins.itemById('part_browse').isVisible = mode == SRC_FILE
            ins.itemById('open_part').isVisible = mode == SRC_OPEN
            ins.itemById('panel_file').isVisible = mode == SRC_PANEL
        show(i)
        try:
            cmd.okButtonText = 'Build'
        except Exception:
            pass

        class Changed(adsk.core.InputChangedEventHandler):
            def notify(self, a):
                try:
                    inp = a.input
                    if inp.id == 'source':
                        show(a.inputs)
                        return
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
                        errs = _part_errors(None, dlg.filename)
                        if errs:                      # say so now, not at Build
                            _ui().messageBox('\n'.join(errs), 'QuickStack')
                except Exception:
                    _ui().messageBox(traceback.format_exc(), 'QuickStack')

        hc = Changed()
        cmd.inputChanged.add(hc)
        _handlers.append(hc)

        class Execute(adsk.core.CommandEventHandler):
            def notify(self, a):
                inp = a.command.commandInputs
                mode = inp.itemById('source').selectedItem.name
                part_doc = part_path = panel_file = None
                if mode == SRC_FILE:
                    part_path = state['path']
                    errs = _part_errors(None, part_path)
                elif mode == SRC_OPEN:
                    it = inp.itemById('open_part').selectedItem
                    part_doc = state['parts'].get(it.name) if it else None
                    errs = _part_errors(part_doc, None) if part_doc else ['Open the new part design first.']
                else:
                    it = inp.itemById('panel_file').selectedItem
                    panel_file = state['files'].get(it.name) if it else None
                    errs = [] if panel_file else ['Open the folder with the new part in the Data Panel first.']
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
                       part_doc, part_path, panel_file)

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
        dlg.title = 'QuickStack: programmed job to copy'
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
    if _job_of(doc) is None:
        ui.messageBox('{} is not a QuickStack job (no Orient Part settings in it). It was opened as an '
                      'unsaved copy; close it without saving.'.format(os.path.basename(path)), 'QuickStack')
        return None
    return doc


def _build(parent_doc, job_name, keep_orientation, part_doc=None, part_path=None, panel_file=None):
    ui = _ui()
    try:
        trail.step('New From Job: Build')
        job = _job_of(parent_doc) if parent_doc is not None else None
        cam = _cam_of(parent_doc) if parent_doc is not None else None
        setups = {}
        if cam is not None:
            for k in range(cam.setups.count):
                s = cam.setups.item(k)
                try:
                    trail.step('New From Job: parent setup {!r}: {} operations'.format(s.name, s.allOperations.count))
                except Exception:
                    pass
                if NF.key_for(s.name):
                    setups[s.name] = s
        counts = {n: s.allOperations.count for n, s in setups.items()}
        errs = NF.check(job, counts, None, os.path.exists)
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
            slot = NF.key_for(name)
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
        seed = NF.build_seed(job, parent_name, keep_orientation, repick, seed_id,
                             ops={NF.key_for(n): counts[n] for n in setups if NF.key_for(n) in repick})
        trail.step('New From Job: seed {}'.format(json.dumps({k: v for k, v in seed.items() if k != 'repick'})))
        try:
            parent_design = adsk.fusion.Design.cast(parent_doc.products.itemByProductType('DesignProductType'))
            choices = ft.job_choices(parent_design)
        except Exception:
            choices = {}
        trail.step('New From Job: parent {}, {} setups captured'.format(parent_name, len(repick)))
        from .fusion_job import _new_job, SRC_FILE, SRC_OPEN, SRC_PANEL
        if panel_file is not None:
            _new_job(SRC_PANEL, panel_file, templates=choices or None, seed=seed, job_name=job_name or None)
        elif part_doc is not None:
            part_doc.activate()                  # New Job copies the active design's bodies; never closed
            _new_job(SRC_OPEN, None, templates=choices or None, seed=seed, job_name=job_name or None)
        else:
            _new_job(SRC_FILE, None, templates=choices or None, seed=seed, job_name=job_name or None,
                     part_path=part_path)
    except Exception:
        ui.messageBox('New From Job failed:\n' + traceback.format_exc(), 'QuickStack')
