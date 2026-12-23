"""Fill the Prep setup from the shop's dovetail prep template.

First run on a job: the template's operations are added to Prep and tagged with their role.
Later runs (re-orient): the tagged operations are kept and only their selections and job-specific
values are refreshed, so edits made to feeds, linking etc. survive.
"""

import os

import adsk.core
import adsk.cam

from . import prep as P
from .fusion_setup import _set_choice, _current, _unquote

ATTR = 'QuickStack'
ROLE_ATTR = 'prep_role'


def _param(op, name):
    return op.parameters.itemByName(name)


def _text(op, name):
    p = _param(op, name)
    return _current(p) if p is not None else ''


def _value(op, name):
    p = _param(op, name)
    try:
        return float(p.value.value)
    except Exception:
        return None


def _set_expr(op, name, expr, expect_cm=None):
    p = _param(op, name)
    if p is None:
        return '{} not found'.format(name)
    try:
        if (p.expression or '').strip() == expr.strip():
            return None                       # already set: touching it only invalidates the toolpath
    except Exception:
        pass
    try:
        p.expression = expr
    except Exception as ex:
        return '{}: {}'.format(name, ex)
    if expect_cm is not None:
        got = _value(op, name)
        # CAM values come back in internal units (cm), but accept inch/mm readings too.
        if got is None or not any(abs(got - expect_cm * f) < 1e-4 for f in (1.0, 1 / 2.54, 10.0)):
            return '{} set to {} but reads {}'.format(name, expr, got)
    return None


def _role(op):
    a = op.attributes.itemByName(ATTR, ROLE_ATTR)
    return a.value if a else None


def _ops(setup):
    out = []
    for k in range(setup.allOperations.count):
        op = setup.allOperations.item(k)
        if adsk.cam.Operation.cast(op) is not None:
            out.append(op)
    return out


def _apply_template(setup, path, notes, url=None):
    if url:
        from . import fusion_templates as ft
        tpl = ft.template_at(url)
        if tpl is None:
            notes.append('Prep template not found in your template library.')
            return []
        inp = adsk.cam.CreateFromCAMTemplateInput.create()
        inp.camTemplate = tpl
        return _tag(setup.createFromCAMTemplate2(inp))
    if not path:
        notes.append('No dovetail prep template set: Settings > Prep template.')
        return []
    if not os.path.exists(path):
        notes.append('Prep template not found: {}'.format(path))
        return []
    inp = adsk.cam.CreateFromCAMTemplateInput.create()
    inp.camTemplate = adsk.cam.CAMTemplate.createFromFile(path)
    return _tag(setup.createFromCAMTemplate2(inp))


def _tag(made):
    ops = []
    for item in made:
        op = adsk.cam.Operation.cast(item)
        if op is None:
            continue
        role = P.role_of(op.strategy, _text(op, 'tool_type'))
        op.attributes.add(ATTR, ROLE_ATTR, role or 'other')
        ops.append(op)
    return ops


def _edges(stock_occ, dv):
    """Shoulder and point edges of the dovetail stock, as root-context proxies."""
    body = stock_occ.component.bRepBodies.item(0)
    raw = []
    native = {}
    for k in range(body.edges.count):
        e = body.edges.item(k)
        try:
            s, t = e.startVertex.geometry, e.endVertex.geometry
        except Exception:
            continue
        raw.append((k, (s.x, s.y, s.z), (t.x, t.y, t.z)))
        native[k] = e
    found = P.classify(raw, dv.width, dv.depth)
    out = {}
    for kind, sides in found.items():
        out[kind] = {side: (native[key].createForAssemblyContext(stock_occ), s, e)
                     for side, (key, s, e) in sides.items()}
    return out


def _result_count(op, k):
    """How many edges Fusion ended up using for chain k (more than 1 = it closed the chain)."""
    try:
        ch = _param(op, 'contours').value.getCurveSelections().item(k)
        val = ch.value
        try:
            return len(val)
        except TypeError:
            return val.count
    except Exception:
        return None


def _apply_open(op, edges, comp, tool_d, open_flag):
    p = _param(op, 'contours')
    sel = p.value.getCurveSelections()
    sel.clear()
    for side in (1, -1):
        edge, s, e = edges[side]
        ch = sel.createNewChainSelection()
        ch.inputGeometry = [edge]
        try:
            ch.isOpen = open_flag
        except Exception:
            pass
        try:
            ch.isReverted = P.needs_reverse(s, e, side, comp)
        except Exception:
            pass
        for attr in ('startExtensionLength', 'endExtensionLength'):
            try:
                setattr(ch, attr, tool_d / 2.0 + 0.254)      # enter and leave clear of the stock
            except Exception:
                pass
    p.value.applyCurveSelections(sel)
    return sel


def _chains(op, edges, notes, label):
    """Replace the op's contours with two OPEN chains, one edge along X per side, tool outside.

    Fusion closes a single edge into a loop around a neighbouring face unless told otherwise, and
    the API docs don't make the isOpen sense clear, so both settings are tried and the one that
    leaves each chain at a single edge wins."""
    if sorted(edges) != [-1, 1]:
        notes.append('{}: could not find both dovetail edges.'.format(label))
        return
    if _param(op, 'contours') is None:
        notes.append('{}: no contour selection on this op.'.format(label))
        return
    comp = _unquote(_text(op, 'compensation')) or 'left'
    tool_d = _value(op, 'tool_diameter') or 1.0
    sel, counts = None, None
    for open_flag in (True, False):
        sel = _apply_open(op, edges, comp, tool_d, open_flag)
        counts = [_result_count(op, k) for k in range(2)]
        if all(c == 1 for c in counts):
            break
    else:
        notes.append('{}: Fusion closed the chains around a face (edges used: {}). Set each chain to '
                     'open by hand for now.'.format(label, counts))
    for k in range(sel.count):
        ch = sel.item(k)
        try:
            if ch.hasError:
                notes.append('{}: chain {}: {}'.format(label, k + 1, ch.error))
            elif ch.hasWarning:
                notes.append('{}: chain {}: {}'.format(label, k + 1, ch.warning))
        except Exception:
            pass


def fill_prep(cam, setup, stock_occ, dv, template_path, generate, stock_kept=False, template_url=None):
    """Apply/refresh the prep template on `setup`. Returns notes (empty when all good).

    On a re-run (operations already there) the edge picks are only redone when the stock body
    was rebuilt (resized in place, Fusion keeps them), and toolpaths that were generated before are
    left to the user: re-picking and generating them from QuickStack has crashed Fusion.
    `generate`: toolpaths that have none yet are generated after the dialog closes
    (Settings > Defaults > Toolpaths), never in here."""
    from . import trail
    notes = []
    ops = [op for op in _ops(setup) if _role(op)]
    existing = bool(ops)
    others = 0 if existing else setup.allOperations.count      # made by hand, or New From Job's parent's
    if not ops:
        ops = _apply_template(setup, template_path, notes, template_url)
    if not ops:
        return notes
    rechain = not (existing and stock_kept)
    edges = _edges(stock_occ, dv) if rechain else {}
    for op in ops:
        role, label = _role(op), op.name
        trail.step('prep: {}{}'.format(label, '' if rechain else ' (edge picks kept)'))
        if role == P.ROLE_FLATS:
            if rechain:
                _chains(op, edges.get('point', {}), notes, label)
            err = _set_choice(op, ['bottomHeight_mode'], ['stock', 'top'], exclude=('bottom',))
            if err:
                notes.append('{}: bottom height mode: {}'.format(label, err))
            else:
                err = _set_expr(op, 'bottomHeight_offset', '-{:.4f} mm'.format(dv.depth * 10), -dv.depth)
                if err:
                    notes.append('{}: bottom height: {}'.format(label, err))
            tool_d, step = _value(op, 'tool_diameter'), _value(op, 'maximumStepover')
            if tool_d and step:
                k = P.roughing_steps(dv.flat, dv.depth, tool_d, step)
                err = _set_expr(op, 'maximumRoughingSteps', str(k))
                if err:
                    notes.append('{}: roughing passes: {}'.format(label, err))
            else:
                notes.append('{}: could not read tool diameter / stepover.'.format(label))
        elif role == P.ROLE_DOVETAIL and rechain:
            _chains(op, edges.get('shoulder', {}), notes, label)
        elif role == P.ROLE_CHAMFER and rechain:
            _chains(op, edges.get('point', {}), notes, label)
    from . import fusion_templates as ft
    if existing:
        from .fusion_register import active_design
        missing = ft.queue_missing(setup, active_design(), 'prep') if generate else []
        if not missing or ft.has_toolpaths(setup):
            notes.append('Prep toolpaths updated; regenerate them (right-click Prep > Generate).')
        return notes + missing
    if generate and others:
        # Generating goes by setup, so it would take these along, with picks nobody checked.
        notes.append('Template toolpaths added to {0}, but not generated: {0} also has other operations. Check '
                     'their picks and delete the ones you don\'t need, then right-click {0} > Generate.'.format(
                         setup.name))
        return notes
    notes.append(ft.added_note(setup.name, generate))
    if generate:
        ft.queue_generate(setup.name)
    return notes
