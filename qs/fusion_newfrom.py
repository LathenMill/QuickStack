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


def _job_of(doc):
    """The QuickStack job record of an open document, or None."""
    try:
        design = adsk.fusion.Design.cast(doc.products.itemByProductType('DesignProductType'))
        a = design.attributes.itemByName(ATTR, 'job') if design else None
        return json.loads(a.value) if a else None
    except Exception:
        return None


def _open_jobs():
    """[(label, document)] of open QuickStack jobs, the active one first."""
    app = _app()
    out = []
    active = app.activeDocument
    for k in range(app.documents.count):
        doc = app.documents.item(k)
        if _job_of(doc) is not None:
            out.append((doc.name, doc))
    out.sort(key=lambda x: (x[1] != active, x[0].lower()))
    return out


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
        jobs = _open_jobs()
        pj = i.addDropDownCommandInput('parent', 'Parent', dd)
        for k, (lab, _) in enumerate(jobs):
            pj.listItems.add(lab, k == 0)
        pj.listItems.add(BROWSE, not jobs)
        pj.tooltip = ('The job to copy: an open QuickStack job, or a job saved as an .f3d file on this '
                      'computer (opened as a copy; the file is not changed).')
        nm_in = i.addStringValueInput('job_name', 'Name', '')
        nm_in.tooltip = 'Name of the new job. Leave blank to use the new part\'s file name.'
        od = i.addDropDownCommandInput('orient', 'Orient', dd)
        od.listItems.add(NF.KEEP_ORIENTATION, True)
        od.listItems.add(NF.REPICK_ORIENTATION, False)
        od.tooltip = ('Keep the parent\'s: the new part sits the same way (it must be modelled the same '
                      'way round). Re-pick: Orient Part opens for new face and X picks (mirrored parts).')
        i.addTextBoxCommandInput('note', '', 'Build asks for the new part file, then opens Orient Part with '
                                 'the parent\'s machine, stacks and stock settings. The parent job is not '
                                 'changed.', 3, True)
        state = {'jobs': dict(jobs)}
        try:
            cmd.okButtonText = 'Build'
        except Exception:
            pass

        class Execute(adsk.core.CommandEventHandler):
            def notify(self, a):
                inp = a.command.commandInputs
                sel = inp.itemById('parent').selectedItem
                if sel and sel.name == BROWSE:
                    doc = _open_job_file()
                    if doc is None:
                        return
                else:
                    doc = state['jobs'].get(sel.name) if sel else None
                _build(doc,
                       inp.itemById('job_name').value.strip(),
                       inp.itemById('orient').selectedItem.name == NF.KEEP_ORIENTATION)

        h = Execute()
        cmd.execute.add(h)
        _handlers.append(h)
    except Exception:
        _ui().messageBox(traceback.format_exc(), 'QuickStack')


def _open_job_file():
    """Ask for a job saved on this computer and open it as a new, unsaved copy (the file itself is
    only read). Returns the document, or None if cancelled or it couldn't be opened."""
    app, ui = _app(), _ui()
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


def _build(parent_doc, job_name, keep_orientation):
    ui = _ui()
    try:
        trail.start('New From Job')
        job = _job_of(parent_doc) if parent_doc is not None else None
        cam = _cam_of(parent_doc) if parent_doc is not None else None
        setups = {}
        if cam is not None:
            for k in range(cam.setups.count):
                s = cam.setups.item(k)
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
        seed = NF.build_seed(job, parent_name, keep_orientation, repick, seed_id)
        try:
            parent_design = adsk.fusion.Design.cast(parent_doc.products.itemByProductType('DesignProductType'))
            choices = ft.job_choices(parent_design)
        except Exception:
            choices = {}
        trail.step('New From Job: parent {}, {} setups captured'.format(parent_name, len(repick)))
        from .fusion_job import _new_job, SRC_FILE
        _new_job(SRC_FILE, None, templates=choices or None, seed=seed, job_name=job_name or None)
    except Exception:
        ui.messageBox('New From Job failed:\n' + traceback.format_exc(), 'QuickStack')
