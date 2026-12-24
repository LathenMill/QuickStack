"""Create or update the Prep, OP 1, and OP 2 .. OP n milling setups for a job.

Model = the Part, stock = the Stock body (dovetail included), fixtures = the stack, WCS from the
machine (OP 1) and the job (OP 2 and later). An existing setup is updated in place so toolpaths survive a
re-orient; setups are found by name ignoring case and spaces, so jobs from before 0.41 ('OP 1')
are still found.

Setup parameter names and choice values are looked up by keyword from the choices Fusion
reports, and anything that can't be set is returned as a note instead of failing the job.
"""

import contextlib
import threading

import adsk.core
import adsk.fusion
import adsk.cam

from . import trail
from . import names as nm
from . import ops as qo
from .library import (WCS_MODEL_TOP, WCS_PALLET, WCS_STOCK_TOP, WCS_STOCK_BOTTOM, WCS_MODEL_BOTTOM, OP2_WCS_DEFAULT,
                      OP1_OFFSET, OP2_OFFSET_DEFAULT, offset_label)



def _cam_product(doc):
    try:
        return adsk.cam.CAM.cast(doc.products.itemByProductType('CAMProductType'))
    except Exception:
        return None   # Fusion raises "failed to find product" until Manufacture has been opened


def _cam(app):
    doc = app.activeDocument
    cam = _cam_product(doc)
    if cam is None:
        # The CAM product only exists once Manufacture has been opened in this document.
        app.userInterface.workspaces.itemById('CAMEnvironment').activate()
        for _ in range(20):
            adsk.doEvents()
            cam = _cam_product(doc)
            if cam is not None:
                break
    return cam


def _choices(value):
    """(names, values) of a ChoiceParameterValue, across API return shapes."""
    res = value.getChoices()
    lists = [x for x in (res if isinstance(res, (tuple, list)) else [res]) if isinstance(x, (tuple, list))]
    if len(lists) >= 2:
        return list(lists[-2]), list(lists[-1])
    return [], list(lists[0]) if lists else []


def _unquote(v):
    return str(v).strip().strip("'\"")


def _current(p):
    """A choice parameter's value. A plain quoted expression ('point') is the value: Fusion's
    value object can lag behind it (wcs_origin_mode reads the orientation's 'coordinateSystem'
    after being set to 'point'). Formulas fall back to the value."""
    try:
        e = (p.expression or '').strip()
        if len(e) >= 2 and e[0] == e[-1] and e[0] in '\'"' and e.count(e[0]) == 2:
            return e[1:-1]
    except Exception:
        pass
    try:
        return _unquote(p.value.value)
    except Exception:
        return _unquote(p.expression or '')


def _set_choice(setup, param_names, words, exclude=()):
    """Set the first existing parameter in param_names to the choice matching all `words` and
    none of `exclude`, then read it back (Fusion can accept a value and keep the old one)."""
    for pname in param_names:
        p = setup.parameters.itemByName(pname)
        if p is None:
            continue
        names, values = _choices(p.value)
        values = [_unquote(v) for v in values]   # Fusion lists choices with their quotes
        names = [_unquote(n) for n in names]
        pick = None
        for n, v in zip(names if len(names) == len(values) else values, values):
            text = '{} {}'.format(n, v).lower()
            if all(w in text for w in words) and not any(x in text for x in exclude):
                pick = v
                break
        if pick is None:
            return '{}: no choice matching {} (choices: {})'.format(pname, words, ', '.join(values))
        if _current(p) == pick:
            return None                        # already set: touching it only rebuilds toolpaths
        trail.step('setups: {} {} -> {}'.format(setup.name, pname, pick))
        tried = []
        for how in ('expression', 'value'):
            try:
                if how == 'expression':
                    p.expression = "'{}'".format(pick)
                else:
                    p.value.value = pick
            except Exception as ex:
                tried.append('{}: {}'.format(how, ex))
                continue
            if _current(p) == pick:
                return None
            tried.append('{}: kept {}'.format(how, _current(p)))
        return '{} wanted {} ({}); choices: {}'.format(pname, pick, '; '.join(tried), ', '.join(values))
    near = [p.name for p in setup.parameters if any(w in p.name.lower() for w in ('origin', 'wcs'))]
    return 'none of {} exist (WCS-like parameters: {})'.format(param_names, ', '.join(near[:12]))


def _count(value):
    try:
        return len(value)
    except TypeError:
        try:
            return value.count
        except Exception:
            return 0


def _tokens(items):
    out = set()
    for b in items:
        try:
            out.add(b.entityToken)
        except Exception:
            return None
    return out


def _same_bodies(setup, prop, bodies):
    """True when the setup already holds exactly these bodies (compared by entity token)."""
    try:
        cur = getattr(setup, prop)
        cur = [cur.item(k) for k in range(cur.count)] if hasattr(cur, 'count') else list(cur)
    except Exception:
        return False
    a, b = _tokens(cur), _tokens(bodies)
    return bool(a) and a == b


def _current_valid(setup, prop):
    """(count, all valid) of what the setup holds now; (0, False) when it can't be read."""
    try:
        cur = getattr(setup, prop)
        items = [cur.item(k) for k in range(cur.count)] if hasattr(cur, 'count') else list(cur)
    except Exception:
        return 0, False
    try:
        return len(items), all(getattr(x, 'isValid', True) for x in items)
    except Exception:
        return len(items), False


def _assign(setup, prop, param_names, bodies, keep_valid=False, compare=True):
    """Set a setup's body list and read it back: Fusion can accept a value and keep nothing.

    Tries the property with a list, then with an ObjectCollection, then the CAM parameter."""
    if not bodies:
        return 'nothing to assign'
    if keep_valid:
        n, valid = _current_valid(setup, prop)
        trail.step('setups: {} {} now holds {} item(s), {}'.format(
            setup.name, prop, n, 'all valid' if valid else 'some missing'))
        if n and valid:
            # Re-orient / Adjust Stock: same part (and stock resized in place). Setting it again
            # only makes Fusion rebuild the setup, which has crashed it.
            return None
    if compare and _same_bodies(setup, prop, bodies):
        trail.step('setups: {} {} unchanged, left alone'.format(setup.name, prop))
        return None          # re-assigning the same bodies only makes Fusion rebuild (and can crash it)
    tried = []

    def ok():
        try:
            return _count(getattr(setup, prop)) > 0
        except Exception:
            for pname in param_names:
                p = setup.parameters.itemByName(pname)
                if p is not None:
                    try:
                        return _count(p.value.value) > 0
                    except Exception:
                        pass
            return False

    def coll():
        c = adsk.core.ObjectCollection.create()
        for b in bodies:
            c.add(b)
        return c

    for label, fn in (('list', lambda: setattr(setup, prop, list(bodies))),
                      ('collection', lambda: setattr(setup, prop, coll()))):
        try:
            trail.step('setups: {} {} as a {}'.format(setup.name, prop, label))
            fn()
            if ok():
                return None
            tried.append('{} {}: accepted but empty'.format(prop, label))
        except Exception as ex:
            tried.append('{} {}: {}'.format(prop, label, ex))
    for pname in param_names:
        p = setup.parameters.itemByName(pname)
        if p is None:
            continue
        try:
            trail.step('setups: {} {} via parameter {}'.format(setup.name, prop, pname))
            p.value.value = list(bodies)
            if ok():
                return None
            tried.append('{}: accepted but empty'.format(pname))
        except Exception as ex:
            tried.append('{}: {}'.format(pname, ex))
    return '; '.join(tried)


def _set_bool(setup, param_names, value):
    for pname in param_names:
        p = setup.parameters.itemByName(pname)
        if p is not None:
            try:
                p.value.value = value
                return True
            except Exception:
                pass
    return False


def _bodies(occ):
    out = list(occ.bRepBodies)
    stack = list(occ.childOccurrences)
    while stack:
        o = stack.pop()
        out.extend(o.bRepBodies)
        stack.extend(o.childOccurrences)
    return [b for b in out if b.isSolid]


def dump_parameters(setup, path):
    """Write every setup parameter (name, title, expression, choices) to a text file."""
    import os
    lines = []
    for p in setup.parameters:
        try:
            title = p.title
        except Exception:
            title = ''
        try:
            expr = p.expression
        except Exception:
            expr = '?'
        line = '{} | {} | {}'.format(p.name, title, expr)
        try:
            names, values = _choices(p.value)
            if values:
                line += ' | choices: ' + ', '.join(
                    '{}={}'.format(n, v) for n, v in zip(names or values, values))
        except Exception:
            pass
        lines.append(line)
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(sorted(lines)))
    return path


PREP_NAME, OP1_NAME, OP2_NAME = 'Prep', 'OP 1', 'OP 2'


def same_setup(a, b):
    """Setup names match ignoring case, spaces and punctuation: 'OP 1', 'OP 1' and 'OP1' are one."""
    from .newfrom import _flat
    return _flat(a) == _flat(b)


def find_setup(cam, name):
    return next((x for x in cam.setups if same_setup(x.name, name)), None) if cam else None


def _setup_input(cam):
    """A milling SetupInput Fusion will accept. Fusion 2707 refuses setups.add ("Setup creation
    failed") unless the stock mode is set on the input, even though it already reads Relative box.
    The real stock (from solid, previous setup, box) is set after the setup exists."""
    inp = cam.setups.createInput(adsk.cam.OperationTypes.MillingOperation)
    try:
        inp.stockMode = adsk.cam.SetupStockModes.RelativeBoxStock
    except Exception:
        clear_api_error(cam)
    return inp


def clear_api_error(cam=None):
    """After a Fusion call fails, Fusion raises the same error again on the next API call (even a
    message box). One throwaway call takes it, so what comes next runs normally."""
    for _ in range(2):
        try:
            if cam is not None:
                cam.setups.count
            else:
                adsk.core.Application.get().activeDocument
            return
        except Exception:
            pass


def _find_or_create(cam, name, models, notes):
    setup = find_setup(cam, name)
    if setup is None:
        inp = _setup_input(cam)
        inp.models = models
        inp.name = name
        try:
            return cam.setups.add(inp), True
        except Exception as ex:
            clear_api_error(cam)
            raise RuntimeError('Fusion would not create the {} setup ({}).'.format(name, ex))
    err = _assign(setup, 'models', ['job_model'], models, keep_valid=True)
    if err:
        notes.append('Model not updated: ' + err)
    return setup, False


def _bool_now(setup, pname):
    """Current value of a boolean CAM parameter, read fresh (an old handle can be stale)."""
    p = setup.parameters.itemByName(pname)
    if p is None:
        return None
    try:
        expr = (p.expression or '').strip().strip("'\"").lower()
        if expr in ('true', 'false'):
            return expr == 'true'
    except Exception:
        pass
    try:
        return bool(p.value.value)
    except Exception:
        return None


def _set_bool_checked(setup, names, value, label, notes):
    for pname in names:
        p = setup.parameters.itemByName(pname)
        if p is None:
            continue
        if _bool_now(setup, pname) == value:
            return                                  # already right: leave it
        trail.step('setups: {} {} -> {}'.format(setup.name, pname, value))
        for how in ('expression', 'value'):
            try:
                if how == 'expression':
                    p.expression = 'true' if value else 'false'
                else:
                    p.value.value = value
            except Exception:
                continue
            if _bool_now(setup, pname) == value:
                return
        notes.append('{}: {} did not take'.format(label, pname))
        return
    near = [p.name for p in setup.parameters if 'flip' in p.name.lower()]
    notes.append('{}: none of {} exist (flip parameters: {})'.format(label, names, ', '.join(near[:10])))


def _set_value(setup, names, expr, label, notes):
    for pname in names:
        p = setup.parameters.itemByName(pname)
        if p is None:
            continue
        try:
            p.expression = expr
            return
        except Exception as ex:
            notes.append('{}: {} rejected {} ({})'.format(label, pname, expr, ex))
            return
    notes.append('{}: none of {} exist'.format(label, names))


def _assign_param(setup, pname, entities):
    """Set a geometry (CAD object) parameter and read it back fresh. Returns an error or None."""
    p = setup.parameters.itemByName(pname)
    if p is None:
        return '{} not found'.format(pname)
    try:
        cur = p.value.value
        if _count(cur) > 0 and _tokens(cur) == _tokens(entities):
            return None                             # already these: leave it
    except Exception:
        pass
    trail.step('setups: {} {}'.format(setup.name, pname))
    tried = []
    for label, val in (('list', list(entities)), ('collection', None)):
        try:
            if val is None:
                val = adsk.core.ObjectCollection.create()
                for e in entities:
                    val.add(e)
            p.value.value = val
        except Exception as ex:
            tried.append('{}: {}'.format(label, ex))
            continue
        try:
            if _count(setup.parameters.itemByName(pname).value.value) > 0:
                return None
        except Exception:
            pass
        tried.append('{}: accepted but empty'.format(label))
    return '{}: {}'.format(pname, '; '.join(tried))


def _wcs(setup, origin, flip_z, notes, root=None, flip_x=False, side=None):
    """origin 'model' (model box point) or 'stock' (stock box point), at the face toward the spindle.

    flip_z: the part turned left over right (about Y): Z down, X reversed, Y unchanged, which is
    how parts get flipped in the vise for Prep and OP 2. Model orientation ignores Flip Z, so this
    switches to 'Z axis/plane & X axis' with the job's own Z and X construction axes.

    The box point is picked here before the flip; Fusion then keeps that physical spot and
    relabels it in the flipped frame, so a flipped setup's 'bottom' lands on the face that points
    at the spindle (the OP 1 bottom). Set the box point after this to pick in the flipped frame.

    side: 'top' or 'bottom' box point to use instead (Stock Bottom Center on OP 1)."""
    if origin == 'model':
        err = _set_choice(setup, ['wcs_origin_mode'], ['model'], exclude=('stock', 'origin', 'select'))
    else:
        err = _set_choice(setup, ['wcs_origin_mode'], ['stock'], exclude=('model', 'origin', 'select'))
    if err:
        notes.append('WCS origin mode: ' + err)
    else:
        if side is None:
            side = 'bottom' if flip_z else 'top'
        other = 'top' if side == 'bottom' else 'bottom'
        err = _set_choice(setup, ['wcs_origin_boxPoint', 'wcs_origin_box_point'], [side, 'center'],
                          exclude=(other,))
        if err:
            notes.append('WCS box point: ' + err)
    if not flip_z:
        return
    if root is None:
        notes.append('WCS flip: no design to take the Z and X axes from.')
        return
    err = _set_choice(setup, ['wcs_orientation_mode'], ['axeszx'])
    if err:
        notes.append('WCS orientation mode: ' + err)
        return
    for pname, axis in (('wcs_orientation_axisZ', root.zConstructionAxis),
                        ('wcs_orientation_axisX', root.xConstructionAxis)):
        err = _assign_param(setup, pname, [axis])
        if err:
            notes.append('WCS axis: ' + err)
    _set_bool_checked(setup, ['wcs_orientation_flipZ'], True, 'WCS flip Z', notes)
    _set_bool_checked(setup, ['wcs_orientation_flipX'], flip_x, 'WCS flip X', notes)


PALLET_ATTR = 'wcs_pallet'      # design attribute: JSON list of setups whose WCS QuickStack put on the pallet
ATTACH_ATTR = 'attach_base'     # ... and of setups whose Part Attach Point QuickStack put there
AXES_ATTR = 'wcs_axes_base'     # ... and of setups whose WCS axes (not origin) are the stack plate's


def stack_base_origin(groups):
    """The joint origin, in the job, where a placed stack sits on the machine (the adapter or
    zero-point plate's FM_PlateMount, else a bolted-down vise's FM_Bottom / stud), or None.
    groups: what workholding_occurrences returns (the setup's Workholding group, or old-style
    top-level stack pieces)."""
    from .fusion_job import ATTR
    from .fusion_stack import ROLE_ATTR
    pieces, occ_of = {}, {}
    for g in groups or []:
        try:
            if g.attributes.itemByName(ATTR, ROLE_ATTR):
                cands = [(g, g)]
            else:
                cands = [(n, n.createForAssemblyContext(g)) for n in g.component.occurrences]
        except Exception:
            continue
        for native, occ in cands:
            a = native.attributes.itemByName(ATTR, ROLE_ATTR)
            if a and a.value not in pieces:
                pieces[a.value] = [jo.name for jo in occ.component.jointOrigins]
                occ_of[a.value] = occ
    hit = nm.stack_base(pieces)
    if hit is None:
        return None
    role, key = hit
    occ = occ_of[role]
    jo = next((j for j in occ.component.jointOrigins if j.name == key), None)
    return jo.createForAssemblyContext(occ) if jo is not None else None


def _wcs_at(setup, jo, notes):
    """WCS = this joint origin: its point is X0 Y0 Z0 and its axes are the WCS axes (Z up as the
    stack sits in use, so a turned-over OP 2 stack still gives Z toward the spindle)."""
    before = {n: setup.parameters.itemByName(n).expression for n in ('wcs_orientation_mode', 'wcs_origin_mode')
              if setup.parameters.itemByName(n) is not None}
    steps = (lambda: _set_choice(setup, ['wcs_orientation_mode'], ['coordinate']),
             lambda: _assign_param(setup, 'wcs_orientation_cSys', [jo]),
             lambda: _set_choice(setup, ['wcs_origin_mode'], ['selected']),
             lambda: _assign_param(setup, 'wcs_origin_point', [jo]))
    for step in steps:
        err = step()
        if err:
            notes.append('WCS on the pallet top: ' + err)
            for n, v in before.items():          # back to how it was, so the fallback is clean
                try:
                    setup.parameters.itemByName(n).expression = v
                except Exception:
                    pass
            return False
    for flip in ('wcs_orientation_flipZ', 'wcs_orientation_flipX'):
        _set_bool_checked(setup, [flip], False, 'WCS ' + flip[-5:], notes)
    return True


def _pallet_setups(design, attr=PALLET_ATTR):
    import json
    from .fusion_job import ATTR
    a = design.attributes.itemByName(ATTR, attr) if design else None
    try:
        return set(json.loads(a.value)) if a else set()
    except Exception:
        return set()


def _remember_pallet(design, name, on, attr=PALLET_ATTR):
    import json
    from .fusion_job import ATTR
    names = _pallet_setups(design, attr)
    names = names | {name} if on else names - {name}
    try:
        design.attributes.add(ATTR, attr, json.dumps(sorted(names)))
    except Exception:
        pass


def _attach_at(setup, jo, notes):
    """Part Attach Point = where the stack sits on the machine, so Fusion's machine simulation seats
    the plate on the table, centred. (Fusion's default, the fixture box bottom center, is off
    whenever the stack's box isn't centred on its mount or reaches below it.)"""
    err = (_set_choice(setup, ['job_positionReference_origin_mode'], ['point'],
                       exclude=('model', 'fixture', 'stock'))
           or _assign_param(setup, 'job_positionReference_origin_point', [jo]))
    if err:
        notes.append('Part Attach Point (Machine tab) not set to the pallet top: ' + err)
        return False
    return True


def _work_offset(setup, n, notes):
    """Setup 'WCS Offset' (Post Process tab): 1 = G54, 2 = G55 ..."""
    p = setup.parameters.itemByName('job_workOffset')
    if p is None:
        notes.append('Work offset {}: Fusion has no WCS Offset on this setup; set it by hand.'.format(
            offset_label(n)))
        return
    if _current(p) == str(n):
        return
    trail.step('setups: {} work offset -> {}'.format(setup.name, offset_label(n)))
    try:
        p.expression = str(n)
    except Exception as ex:
        notes.append('Work offset {} not set: {}'.format(offset_label(n), ex))
        return
    if _current(p) != str(n):
        notes.append('Work offset {} not set (Fusion kept {}).'.format(offset_label(n), _current(p)))


def _place_wcs(setup, choice, groups, flip, notes, design, root=None, axes=None, part=None):
    """A new setup's WCS and Part Attach Point. Attach point: where the stack sits on the machine.
    WCS by choice: Pallet Top Center (there too), Model Top Center (the part's side toward the
    spindle in that op), Stock Top / Bottom Center (OP 1), or Model Bottom Center (OP 2 and later,
    flip True: the side down on the jaws). With a stack, the WCS axes are
    always its plate's. Pallet with no stack plate falls back to Stock Top Center on OP 1 and Model
    Bottom Center on OP 2. axes: (x, z) in the job for a later op whose part sits on a side
    (not the plain flip), used when there's no stack plate. A stack or part that isn't square to
    the job (a picked angled face) takes its WCS axes from its own faces (part: the Part
    occurrence, for that case)."""
    jo = stack_base_origin(groups) if groups else None
    if jo is not None:
        _remember_pallet(design, setup.name, _attach_at(setup, jo, notes), ATTACH_ATTR)
    if choice == WCS_PALLET:
        if jo is None:
            notes.append('WCS: no stack plate found for Pallet Top Center; {} used.'.format(
                'Model Bottom Center' if flip else 'Stock Top Center'))
        elif _wcs_at(setup, jo, notes):
            _remember_pallet(design, setup.name, True)
            return
    _remember_pallet(design, setup.name, False)
    _remember_pallet(design, setup.name, False, AXES_ATTR)
    # Later ops have no stock box point of their own: anything else falls back to Model Bottom Center.
    origin = 'model' if flip or choice == WCS_MODEL_TOP else 'stock'
    side = 'top' if choice == WCS_MODEL_TOP or not (flip or choice == WCS_STOCK_BOTTOM) else 'bottom'
    # Axes: the stack plate's, so the stack sits the right way round on the machine (an OP 2
    # stack is turned over left over right: X reversed). No stack: the job's axes, flipped left
    # over right for OP 2. The box point is picked after the axes, so it's in the WCS's own frame:
    # OP 2's 'top' is the side toward the spindle, 'bottom' the side down on the jaws.
    if jo is not None and _orient_to(setup, jo, notes, design.rootComponent if design else None, groups):
        _remember_pallet(design, setup.name, True, AXES_ATTR)
    elif flip and axes is not None and _orient_axes(setup, axes[0], axes[1], notes, root,
                                                    occs=[part] if part is not None else None):
        pass
    else:
        if flip:
            _wcs(setup, 'model', True, notes, root, flip_x=True)
        else:
            _wcs(setup, 'stock', False, notes)
    _origin_box(setup, origin, side, notes)


def _orient_to(setup, jo, notes, root=None, groups=None):
    """WCS axes = this joint origin's, leaving the origin to the box point. ('Coordinate system'
    orientation would also move the origin onto the joint origin.) Stack plates sit square to the
    job, so each plate axis is a job construction axis, maybe reversed: 'Z axis & X axis' with
    flips. A plate that isn't square (a stack tilted onto an angled face) uses faces of the stack
    (groups) instead. False, and nothing changed, when Fusion won't take it."""
    a = jo.transform.asArray()
    return _orient_axes(setup, (a[0], a[4], a[8]), (a[2], a[6], a[10]), notes, root, 'the stack plate',
                        occs=groups)


def _plane_faces(occs):
    """Flat faces of these occurrences and everything in them (in the job's coordinates)."""
    out, todo = [], list(occs or [])
    while todo:
        occ = todo.pop()
        try:
            for b in occ.bRepBodies:
                for f in b.faces:
                    if f.geometry.surfaceType == adsk.core.SurfaceTypes.PlaneSurfaceType:
                        out.append(f)
            todo.extend(occ.childOccurrences)
        except Exception:
            pass
    return out


def _line_edges(occs):
    """Straight edges of these occurrences and everything in them (in the job's coordinates)."""
    out, todo = [], list(occs or [])
    while todo:
        occ = todo.pop()
        try:
            for b in occ.bRepBodies:
                for e in b.edges:
                    if e.geometry.curveType == adsk.core.Curve3DTypes.Line3DCurveType:
                        out.append(e)
            todo.extend(occ.childOccurrences)
        except Exception:
            pass
    return out


def _edge_along(edges, v):
    """(edge, flip) for a straight edge running along v, or (None, False). Used as a WCS axis an
    edge points from its start to its end (checked in Fusion), Flip reverses it."""
    back = None
    for e in edges:
        try:
            a, b = e.startVertex.geometry, e.endVertex.geometry
            d = (b.x - a.x, b.y - a.y, b.z - a.z)
            n = (d[0] ** 2 + d[1] ** 2 + d[2] ** 2) ** 0.5
            dot = (d[0] * v[0] + d[1] * v[1] + d[2] * v[2]) / n if n > 1e-9 else 0.0
        except Exception:
            continue
        if dot > 0.9999:
            return e, False
        if dot < -0.9999 and back is None:
            back = e
    return back, back is not None


def _face_along(faces, v):
    """(face, flip) for a flat face whose normal runs along v, or (None, False). A face facing
    along v is preferred; one facing against it is used flipped."""
    back = None
    for f in faces:
        try:
            ok, n = f.evaluator.getNormalAtPoint(f.pointOnFace)
        except Exception:
            continue
        if not ok:
            continue
        d = n.x * v[0] + n.y * v[1] + n.z * v[2]
        if d > 0.9999:
            return f, False
        if d < -0.9999 and back is None:
            back = f
    return back, back is not None


def _orient_faces(setup, x, z, occs, notes, what):
    """WCS axes along x and z (in the job) for something not square to the job: 'Z axis & X
    axis' with a flat face of occs whose normal runs along each, or else a straight edge along it
    (the way you'd pick them by hand; a part on an angled face often has no face along its X, but
    has an edge: the X along edge). False, and nothing changed, when none is found or Fusion won't
    take them."""
    faces = _plane_faces(occs)
    edges = None
    picks = []
    for v in (z, x):
        ent, flip = _face_along(faces, v)
        if ent is None:
            edges = _line_edges(occs) if edges is None else edges
            ent, flip = _edge_along(edges, v)
        picks.append((ent, flip))
    (fz, flip_z), (fx, flip_x) = picks
    if fz is None or fx is None:
        notes.append('WCS axes: {} isn\'t square to the job and has no flat face or straight edge '
                     'along its {}; pick the WCS axes by hand.'.format(
                         what, 'Z and X' if fz is None and fx is None else ('Z' if fz is None else 'X')))
        return False
    before = setup.parameters.itemByName('wcs_orientation_mode').expression
    err = (_set_choice(setup, ['wcs_orientation_mode'], ['axeszx'])
           or _assign_param(setup, 'wcs_orientation_axisZ', [fz])
           or _assign_param(setup, 'wcs_orientation_axisX', [fx]))
    if err:
        notes.append('WCS axes from {}: {}'.format(what, err))
        try:
            setup.parameters.itemByName('wcs_orientation_mode').expression = before
        except Exception:
            pass
        return False
    _set_bool_checked(setup, ['wcs_orientation_flipZ'], flip_z, 'WCS flip Z', notes)
    _set_bool_checked(setup, ['wcs_orientation_flipX'], flip_x, 'WCS flip X', notes)
    trail.step('setups: {} WCS axes from faces of {}'.format(setup.name, what))
    return True


def _orient_axes(setup, x, z, notes, root=None, what='the part\'s side', occs=None):
    """WCS axes = these X and Z directions (in the job), as job construction axes with flips.
    Not square to the job: from flat faces of occs along them (_orient_faces). False, and
    nothing changed, when that can't be done or Fusion won't take them."""
    if root is None:
        from .fusion_register import active_design
        d = active_design()
        root = d.rootComponent if d else None
    zi, zs = nm.square_axis(tuple(z))
    xi, xs = nm.square_axis(tuple(x))
    if root is None or zi is None or xi is None or zi == xi:
        if root is not None and occs:
            return _orient_faces(setup, x, z, occs, notes, what)
        notes.append('WCS axes: {} isn\'t square to the job; the job\'s axes are used.'.format(what))
        return False
    axes = (root.xConstructionAxis, root.yConstructionAxis, root.zConstructionAxis)
    before = setup.parameters.itemByName('wcs_orientation_mode').expression
    err = (_set_choice(setup, ['wcs_orientation_mode'], ['axeszx'])
           or _assign_param(setup, 'wcs_orientation_axisZ', [axes[zi]])
           or _assign_param(setup, 'wcs_orientation_axisX', [axes[xi]]))
    if err:
        notes.append('WCS axes from {}: {}'.format(what, err))
        try:
            setup.parameters.itemByName('wcs_orientation_mode').expression = before
        except Exception:
            pass
        return False
    _set_bool_checked(setup, ['wcs_orientation_flipZ'], zs < 0, 'WCS flip Z', notes)
    _set_bool_checked(setup, ['wcs_orientation_flipX'], xs < 0, 'WCS flip X', notes)
    return True


def _origin_box(setup, origin, side, notes):
    """WCS origin = the model ('model') or stock ('stock') box point, top or bottom center, in the
    WCS's current axes."""
    if origin == 'model':
        err = _set_choice(setup, ['wcs_origin_mode'], ['model'], exclude=('stock', 'origin', 'select'))
    else:
        err = _set_choice(setup, ['wcs_origin_mode'], ['stock'], exclude=('model', 'origin', 'select'))
    if err:
        notes.append('WCS origin mode: ' + err)
        return
    other = 'top' if side == 'bottom' else 'bottom'
    err = _set_choice(setup, ['wcs_origin_boxPoint', 'wcs_origin_box_point'], [side, 'center'],
                      exclude=(other, 'side'))
    if err:
        notes.append('WCS box point: ' + err)


def _same_joint_origin(a, b):
    """Fusion reads a setup's joint origin back with a different token and a longer path, so also
    compare the name and the end of the component path it sits in."""
    if _tokens([a]) == _tokens([b]):
        return True
    try:
        pa = a.assemblyContext.fullPathName if a.assemblyContext else ''
        pb = b.assemblyContext.fullPathName if b.assemblyContext else ''
        # Read back from a setup, the path gains Fusion's CAM prefix ('CAM Component:1+Job:1+...').
        return a.name == b.name and (pa == pb or ('+' + pa).endswith('+' + pb) or ('+' + pb).endswith('+' + pa))
    except Exception:
        return False


def _repoint_wcs(setup, groups, notes):
    """After a setup's stack is replaced: a WCS and Part Attach Point QuickStack put on the old
    stack's pallet top move to the new stack's. Ones picked by hand (anything but a stack's base
    joint origin) are left."""
    from .fusion_register import active_design
    design = active_design()
    if design is None:
        return
    jo = stack_base_origin(groups)
    if jo is None:
        return
    if setup.name in _pallet_setups(design, ATTACH_ATTR) and _stale(setup, 'job_positionReference_origin_point', jo):
        trail.step('setups: {} Part Attach Point moved to the new stack'.format(setup.name))
        _attach_at(setup, jo, notes)
    if setup.name in _pallet_setups(design) and _stale(setup, 'wcs_orientation_cSys', jo):
        trail.step('setups: {} WCS moved to the new stack'.format(setup.name))
        _wcs_at(setup, jo, notes)
    elif setup.name in _pallet_setups(design, AXES_ATTR):
        # Axes are job construction axes + flips (no reference to the old plate): re-derive them
        # from the new plate, keeping the same box point side.
        trail.step('setups: {} WCS axes from the new stack'.format(setup.name))
        box = setup.parameters.itemByName('wcs_origin_boxPoint')
        keep = box.expression if box is not None else None
        if _orient_to(setup, jo, notes, design.rootComponent, groups) and keep:
            try:
                setup.parameters.itemByName('wcs_origin_boxPoint').expression = keep   # same side, new axes
            except Exception as ex:
                notes.append('WCS box point not put back after the stack change: {}'.format(ex))


def _stale(setup, pname, jo):
    """True when the parameter should move to jo: it's empty, or holds another stack's base joint
    origin (FM_PlateMount / FM_Bottom / stud). False when it's already jo or was picked by hand."""
    p = setup.parameters.itemByName(pname)
    if p is None:
        return False
    try:
        cur = p.value.value
        try:
            items = list(cur)                     # a BaseVector: iterable, no .item()
        except TypeError:
            items = [cur.item(k) for k in range(cur.count)]
    except Exception:
        items = []
    if not items:
        return True
    e = items[0]
    if _same_joint_origin(e, jo):
        return False                              # already on this stack
    try:
        name = e.name if e.isValid else ''
    except Exception:
        name = ''
    if not name:
        return True                               # the old pick is gone
    if 'jointorigin' not in e.objectType.lower() or not nm.is_base_point(name):
        return False                              # picked by hand
    return True


def _solid_stock(setup, bodies, notes):
    try:
        if setup.stockMode != adsk.cam.SetupStockModes.SolidStock:
            setup.stockMode = adsk.cam.SetupStockModes.SolidStock
    except Exception as ex:
        notes.append('Stock mode not set to From solid: {}'.format(ex))
    err = _assign(setup, 'stockSolids', ['job_stockSolid', 'job_stock_solid'], bodies, keep_valid=True)
    if err:
        notes.append('Stock body not attached (Stock > pick the stock body): ' + err)


def _box_stock(setup, notes):
    """Relative box with zero offsets: exactly the model's box (the raw block for Prep)."""
    try:
        if setup.stockMode != adsk.cam.SetupStockModes.RelativeBoxStock:
            setup.stockMode = adsk.cam.SetupStockModes.RelativeBoxStock
    except Exception:
        err = _set_choice(setup, ['job_stockMode'], ['relative'], exclude=('cylinder', 'tube'))
        if err:
            notes.append('Stock mode (relative box): ' + err)
    _set_choice(setup, ['job_stockOffsetMode'], ['simple'])        # one value for sides, top, bottom
    for pname in ('job_stockOffsetSides', 'job_stockOffsetTop', 'job_stockOffsetBottom'):
        p = setup.parameters.itemByName(pname)
        if p is None:
            notes.append('Stock offset parameter {} not found; set Prep stock offsets to 0.'.format(pname))
            continue
        try:
            if abs(p.value.value) > 1e-9:
                p.expression = '0 mm'
        except Exception as ex:
            notes.append('{}: {}'.format(pname, ex))


def _previous_stock(setup, notes):
    """Stock = what the preceding setup leaves."""
    mode = next((getattr(adsk.cam.SetupStockModes, n) for n in dir(adsk.cam.SetupStockModes)
                 if 'previous' in n.lower() or 'preceding' in n.lower()), None)
    if mode is not None:
        try:
            if setup.stockMode != mode:
                setup.stockMode = mode
            return
        except Exception:
            pass
    err = _set_choice(setup, ['job_stockMode'], ['previous'])
    if err:
        notes.append('Stock from preceding setup: ' + err)


def _fixtures(setup, fixtures, notes):
    bodies = [b for occ in fixtures for b in _bodies(occ)]
    trail.step('setups: {} fixture bodies found: {}'.format(setup.name, len(bodies)))
    try:
        on = setup.fixtureEnabled
    except Exception:
        on = None
    if on is not True:
        trail.step('setups: {} turning fixtures on'.format(setup.name))
        try:
            setup.fixtureEnabled = True
        except Exception:
            _set_bool(setup, ['job_fixture', 'job_useFixture'], True)
    # No compare: the old list may point at deleted bodies, and reading those has crashed Fusion.
    err = _assign(setup, 'fixtures', ['job_fixtures', 'job_fixture_solids'], bodies, compare=False)
    if err:
        notes.append('Fixtures not attached: ' + err)


def _move_first(cam, setup, notes):
    """Put Prep above OP 1 when it was added to an existing job."""
    first = cam.setups.item(0)
    if first is None or first.name == setup.name:
        return
    for how in ('moveBefore',):
        try:
            getattr(setup, how)(first)
            return
        except Exception:
            pass
    notes.append('Prep was added after the other setups: drag it above OP 1 in the browser.')


def _assign_machine(setup, machine, notes):
    """Put the Fusion machine on a setup and confirm it took."""
    if machine is None:
        return
    try:
        cur = setup.machine
        if cur is not None and (cur.model or '') == (machine.model or '') and \
                (getattr(cur, 'vendor', '') or '') == (getattr(machine, 'vendor', '') or ''):
            trail.step('setups: {} machine already {}, left alone'.format(setup.name, cur.model))
            return
    except Exception:
        pass
    trail.step('setups: {} machine -> {}'.format(setup.name, machine.model))
    try:
        setup.machine = machine
    except Exception as ex:
        notes.append('Machine not assigned: {}'.format(ex))
        return
    try:
        got = setup.machine
        if got is None or (got.model or '') != (machine.model or ''):
            notes.append('Machine set but the setup shows {}'.format(got.model if got else 'none'))
    except Exception:
        pass


def _fixture_count(setup):
    try:
        return _count(setup.fixtures)
    except Exception:
        pass
    for pname in ('job_fixtures', 'job_fixture_solids'):
        p = setup.parameters.itemByName(pname)
        if p is not None:
            try:
                return _count(p.value.value)
            except Exception:
                pass
    return -1


def release_fixtures(app, names=None):
    """Before the old stacks are deleted: take their bodies out of every setup's fixture list,
    so no setup is left pointing at deleted bodies (that can take Fusion down). Doesn't open
    Manufacture; a job that never had setups is left alone."""
    cam = _cam_product(app.activeDocument)
    if cam is None:
        return
    for setup in list(cam.setups):
        if names is not None and setup.name not in names:
            continue
        trail.step('setups: releasing fixtures of ' + setup.name)
        try:
            setup.fixtures = []
        except Exception:
            pass
        left = _fixture_count(setup)
        if left:
            # Fusion can accept [] and keep the old list: those bodies are about to be deleted,
            # and a setup pointing at deleted bodies freezes Manufacture. Clear the parameter too.
            for pname in ('job_fixtures', 'job_fixture_solids'):
                p = setup.parameters.itemByName(pname)
                if p is None:
                    continue
                try:
                    p.value.value = []
                except Exception:
                    pass
            left = _fixture_count(setup)
        trail.step('setups: {} fixtures left after release: {}'.format(setup.name, left))
        # Also switch "use fixtures" off: a setup with fixtures on but none picked is a state the
        # Fusion dialog never allows, and clicking any setup then froze Fusion.
        try:
            setup.fixtureEnabled = False
        except Exception:
            _set_bool(setup, ['job_fixture', 'job_useFixture'], False)


SOFTJAW_SETUP_NAME = 'OP2 Softjaws'


def _put_before(setup, names, cam, notes):
    """Move a NEW setup above the first of `names` that exists (a new setup otherwise lands at
    the end, e.g. after OP2 Softjaws, which would become OP 2's preceding-setup stock)."""
    # Moving setups around OP2 Softjaws from the API crashed Fusion once, so this only says what
    # to do (it only happens when OP 1 / OP 2 had been deleted by hand).
    for name in names:
        other = find_setup(cam, name)
        if other is not None:
            notes.append('Drag {} above {} in the browser (setup order: Prep, OP 1, OP 2, then the '
                         'rest).'.format(setup.name, name))
            return


def _job_template(cam, setup, key, notes):
    """Apply the template picked for this setup in New Job (new setups only)."""
    try:
        from . import fusion_templates as ft
        from .fusion_register import active_design, load_config
        # New From Job: the parent job's own operations come first.
        if ft.apply_captured(setup, active_design(), key, notes):
            return
        url = ft.job_choices(active_design()).get(key)
        if url and url != ft.PARENT and ft.apply(cam, setup, url, False, notes):
            # Never generated inside the command (that crashed Fusion on OP2 Softjaws). With
            # Settings > Defaults > Toolpaths on Yes, they're generated after the dialog closes.
            gen = ft.generate_on()
            notes.append(ft.added_note(setup.name, gen))
            if gen:
                ft.queue_generate(setup.name)
    except Exception as ex:
        notes.append('Template not applied: {}'.format(ex))


def _missing_toolpaths(setup, design, key, notes):
    """A setup that was already there: generate the toolpaths that never were (after the dialog
    closes, if Settings says so). Generated ones are left alone."""
    try:
        from . import fusion_templates as ft
        notes.extend(ft.queue_missing(setup, design, key))
    except Exception as ex:
        notes.append('Toolpaths not checked: {}'.format(ex))


def later_op(n, fixtures=None, machine_url=None, soft=False, kept=False, wcs=OP2_WCS_DEFAULT,
             offset=None, offset_changed=False, axes=None, wcs_changed=False):
    """What build_setups needs for OP n (n >= 2). axes: (x, z) of the part's pose in the job when
    it sits on a side rather than the plain flip (None for the flip). wcs_changed / offset_changed:
    Orient's choice differs from the one saved with the job, so an existing setup gets it again."""
    return {'n': n, 'key': qo.key(n), 'name': qo.name(n), 'fixtures': fixtures, 'machine_url': machine_url,
            'soft': soft, 'kept': kept, 'wcs': wcs,
            'offset': offset if offset is not None else qo.default_offset(n),
            'offset_changed': offset_changed, 'axes': axes, 'wcs_changed': wcs_changed}


def build_setups(app, part, stock, fixtures, dovetail, machine_url='', prep_fixtures=None,
                 prep_machine_url=None, op1_kept=False, prep_kept=False, op1_wcs=WCS_STOCK_TOP,
                 later=(), op_count=None):
    """Create or update Prep (dovetail jobs), OP 1, and OP 2 .. OP n (`later`, from later_op).
    Returns {name: notes}. op1_wcs: the OP 1 WCS choice (defaults.op1_wcs); each later op has the job's
    WCS choice (library.WCS_*). Work offsets: OP 1 is G54; a later op gets its offset when it's
    made or when Orient's choice changed, and so does its WCS. Setups past op_count are left alone (they may have
    toolpaths), with a note."""
    trail.step('setups: opening Manufacture')
    cam = _cam(app)
    if cam is None:
        return {'Setups': ['Could not open the Manufacture workspace; create the setups by hand.']}
    out = {}
    part_bodies, stock_bodies = _bodies(part), _bodies(stock)
    from .fusion_register import active_design
    design = active_design()
    root = design.rootComponent if design else None
    from . import fusion_machinelib

    def _mach(url):
        return fusion_machinelib.machine_at(url) if url else None

    trail.step('setups: finding the Fusion machine')
    machine = _mach(machine_url)
    if machine_url and machine is None:
        out['Machine'] = ['The Fusion machine set for this machine was not found in your library.']
    prep_machine = _mach(prep_machine_url) if prep_machine_url else machine
    later_names = [qo.name(n) for n in range(2, qo.MAX_OPS + 1)]

    # Prep: dovetail the raw block. Model = dovetailed stock body, stock = its box, upside down.
    if dovetail:
        notes = []
        had_op1 = find_setup(cam, OP1_NAME) is not None
        trail.step('setups: Prep model')
        prep, created = _find_or_create(cam, PREP_NAME, stock_bodies, notes)
        prep_new = created
        if prep_new:
            trail.step('setups: Prep stock and WCS')
            _box_stock(prep, notes)
            _wcs(prep, 'model', True, notes, root)
        else:
            trail.step('setups: Prep stock and WCS kept as they are')
        if created and had_op1:
            _move_first(cam, prep, notes)
        if created:
            # New From Job: the parent's Prep operations go in first; filling the prep template
            # afterwards then re-picks and resizes them for this job's dovetail.
            try:
                from . import fusion_templates as ft
                ft.apply_captured(prep, design, 'prep', notes)
            except Exception as ex:
                notes.append('Prep: the parent job\'s operations were not applied: {}'.format(ex))
        if prep_fixtures:
            trail.step('setups: Prep fixtures')
            if prep_new:
                _fixtures(prep, prep_fixtures, notes)
            elif prep_kept:
                trail.step('setups: Prep fixtures kept (same pieces)')
            else:
                queue_fixtures(PREP_NAME, 'prep')
        trail.step('setups: Prep machine')
        _assign_machine(prep, prep_machine, notes)
        out[PREP_NAME] = notes

    # OP 1: part in the stack.
    notes = []
    trail.step('setups: OP 1 model')
    op1, op1_new = _find_or_create(cam, OP1_NAME, part_bodies, notes)
    if op1_new:
        _put_before(op1, later_names + [SOFTJAW_SETUP_NAME], cam, notes)
    trail.step('setups: OP 1 stock')
    if op1_new:
        _solid_stock(op1, stock_bodies, notes)
    else:
        err = _assign(op1, 'stockSolids', ['job_stockSolid', 'job_stock_solid'], stock_bodies, keep_valid=True)
        if err:
            notes.append('Stock solid not updated: ' + err)
    if fixtures:
        trail.step('setups: OP 1 fixtures')
        if op1_new:
            _fixtures(op1, fixtures, notes)
        elif op1_kept:
            trail.step('setups: OP 1 fixtures kept (same pieces, moved)')
        else:
            queue_fixtures(OP1_NAME, 'op1')
    if op1_new:
        trail.step('setups: OP 1 WCS')
        _place_wcs(op1, op1_wcs, fixtures, False, notes, design)
        _work_offset(op1, OP1_OFFSET, notes)
    trail.step('setups: OP 1 machine')
    _assign_machine(op1, machine, notes)
    if op1_new:
        _job_template(cam, op1, 'op1', notes)
    else:
        _missing_toolpaths(op1, design, 'op1', notes)
    out[OP1_NAME] = notes

    # OP 2 and later: the part held on one of its sides. Stock = what the op before leaves.
    for op in later:
        name, key = op['name'], op['key']
        notes = []
        trail.step('setups: {} model'.format(name))
        setup, new = _find_or_create(cam, name, part_bodies, notes)
        if new:
            # Right after the op before: its stock is "from preceding setup", so nothing else may
            # sit between.
            _put_before(setup, later_names[op['n'] - 1:] + [SOFTJAW_SETUP_NAME], cam, notes)
            trail.step('setups: {} stock and WCS'.format(name))
            _previous_stock(setup, notes)
            _place_wcs(setup, op['wcs'], op['fixtures'], True, notes, design, root, axes=op.get('axes'),
                       part=part)
        elif op['wcs_changed']:
            # Like the offset: changing the choice in Orient resets an existing setup's WCS (and
            # Part Attach Point); left alone, a WCS set by hand is kept.
            trail.step('setups: {} WCS changed in Orient, set again'.format(name))
            _place_wcs(setup, op['wcs'], op['fixtures'], True, notes, design, root, axes=op.get('axes'),
                       part=part)
        else:
            trail.step('setups: {} stock and WCS kept as they are'.format(name))
        if new or op['offset_changed']:
            _work_offset(setup, op['offset'], notes)
        if op['fixtures']:
            trail.step('setups: {} fixtures'.format(name))
            if new:
                _fixtures(setup, op['fixtures'], notes)
            elif op['kept']:
                trail.step('setups: {} fixtures kept (stack unchanged)'.format(name))
            else:
                # Always give the setup its new stack: Fusion often keeps the old fixture list when
                # asked to clear it (the log shows "left after release: 5"), and a setup left
                # pointing at deleted jaws freezes Manufacture the moment any setup is clicked.
                if op['soft']:
                    notes.append('Run Soft Jaws again: the jaws are back to blanks.')
                queue_fixtures(name, key)
        trail.step('setups: {} machine'.format(name))
        _assign_machine(setup, _mach(op['machine_url']) if op['machine_url'] else machine, notes)
        if new:
            _job_template(cam, setup, key, notes)
        else:
            _missing_toolpaths(setup, design, key, notes)
        out[name] = notes
    if op_count is not None:
        for n in range(op_count + 1, qo.MAX_OPS + 1):
            if find_setup(cam, qo.name(n)) is not None:
                out[qo.name(n)] = ['Left as it was: Setups is set to {} now. Delete this setup yourself '
                                   'if you don\'t need it.'.format(op_count)]
    trail.step('setups: done')
    return out


# ---- Fixtures for setups that already exist are attached after the command has closed.
# Changing an existing setup's geometry inside a command (while its toolpaths are open to
# rebuild) has crashed Fusion; done afterwards, it's like a normal edit.
ATTACH_EVENT = 'QuickStack_AttachFixtures'
_pending = []
_attach_handlers = []
_IN_COMMAND = [True]
_calls = []
_last = []          # run after _calls and the fixtures (toolpath generation)
# Fusion can still call the command open for a while after it closed (or its message is still
# showing). Trying a few times and giving up left the work here until some later run, maybe in
# another job. So the event is fired again every AGAIN_SECONDS until nothing is queued.
AGAIN, AGAIN_SECONDS = 'again', 1.0
DESIGN_WS, CAM_WS = 'FusionSolidEnvironment', 'CAMEnvironment'
_timer = [None]
_in_execute = [False]   # Orient Part / Soft Jaws is building (its message may be showing)
_running = [False]      # the queued work is being done (one of its messages may be showing)
_job_names = {}         # document token -> its name, for the message about a job you left


def has_setups(app):
    cam = _cam_product(app.activeDocument)
    try:
        return cam is not None and cam.setups.count > 0
    except Exception:
        return False


def _queued():
    return bool(_pending or _calls or _last)


def _fire(info=''):
    try:
        adsk.core.Application.get().fireCustomEvent(ATTACH_EVENT, info)
    except Exception:
        pass


def _wake():
    """Start the queued work once the command has closed, and keep asking until it's done."""
    _fire()
    _ask_again()


def _ask_again():
    if _timer[0] is None and _queued():
        _timer[0] = threading.Timer(AGAIN_SECONDS, _tick)
        _timer[0].daemon = True
        _timer[0].start()


def _tick():
    # On the timer's own thread: firing the event is the only Fusion call allowed here.
    _timer[0] = None
    if _queued():
        _fire(AGAIN)
        _ask_again()


@contextlib.contextmanager
def executing():
    """Around a command's execute: queued work must not start while its message is showing. In a job
    with setups something is always queued, because that work starts with _refresh_cam."""
    _in_execute[0] = True
    try:
        yield
    finally:
        _in_execute[0] = False
        if not _queued() and has_setups(adsk.core.Application.get()):
            queue_call(lambda: None)


def _refresh_cam(app):
    """Make Manufacture see where the part, stock and stacks are now. It works on its own copy of the
    job, and pieces moved by an add-in while Manufacture is open don't reach that copy: toolpaths were
    then calculated where the part used to be (or failed, "Model is empty") and old ones still showed
    as good. Going into Manufacture from another workspace updates it."""
    if not has_setups(app):
        return
    spaces = app.userInterface.workspaces
    was = app.userInterface.activeWorkspace.id
    trail.step('setups: refreshing Manufacture (from {})'.format(was))
    order = [DESIGN_WS, CAM_WS] if was == CAM_WS else [CAM_WS, was]
    try:
        for ws_id in order:
            spaces.itemById(ws_id).activate()
            for _ in range(20):
                adsk.doEvents()
    except Exception as ex:
        trail.step('setups: refresh failed ({})'.format(ex))
        app.userInterface.messageBox('QuickStack could not refresh Manufacture, so toolpaths may be calculated '
                                     'where the part used to be. Switch to Design, back to Manufacture, then '
                                     'generate all toolpaths again.', 'QuickStack')


def queue_call(fn):
    """Run fn() after the current command has closed (outside it, changes to existing setups
    behave like a normal edit)."""
    _calls.append((fn, _doc_token()))
    _wake()


def queue_last(fn):
    """Run fn() after the current command has closed, once the other queued calls and fixture
    attachments are done (so toolpaths are generated with the setups complete)."""
    _last.append((fn, _doc_token()))
    _wake()


def queue_fixtures(setup_name, key):
    if not _IN_COMMAND[0]:
        from . import fusion_stack
        from .fusion_register import active_design
        cam = _cam_product(adsk.core.Application.get().activeDocument)
        setup = find_setup(cam, setup_name)
        occs = fusion_stack.workholding_occurrences(active_design(), key)
        if setup is not None and occs:
            trail.step('setups: {} fixtures'.format(setup_name))
            _fixtures(setup, occs, [])
            _repoint_wcs(setup, occs, [])
        return
    item = (setup_name, key, _doc_token())
    if item not in _pending:
        _pending.append(item)
    trail.step('setups: {} fixtures will be attached after the command closes'.format(setup_name))
    _wake()


def _doc_token():
    """Which document queued work belongs to (it must not run against another one)."""
    try:
        doc = adsk.core.Application.get().activeDocument
        token = doc.creationId if hasattr(doc, 'creationId') else doc.name
        _job_names[token] = doc.name
        return token
    except Exception:
        return None


def _wait_idle(tries=300):
    app = adsk.core.Application.get()
    for _ in range(tries):
        try:
            cmd = app.userInterface.activeCommand
        except Exception:
            cmd = 'SelectCommand'
        if cmd == 'SelectCommand':
            break
        adsk.doEvents()
    for _ in range(5):
        adsk.doEvents()


def _busy(app):
    """Is a command open?"""
    try:
        return app.userInterface.activeCommand != 'SelectCommand'
    except Exception:
        return False


class _Attach(adsk.core.CustomEventHandler):
    def notify(self, args):
        if not _queued() or _in_execute[0] or _running[0]:
            return                  # still queued work is asked for again (_tick)
        _running[0] = True
        try:
            self._run(args is not None and args.additionalInfo == AGAIN)
        finally:
            _running[0] = False

    def _run(self, again):
        app = adsk.core.Application.get()
        # Asked again, a dialog may be open that the user is working in: leave it alone.
        if not (again and _busy(app)):
            _wait_idle()
        if _busy(app):
            return                  # never change setups inside a command: _tick asks again
        here = _doc_token()
        if here is None:
            return                  # Fusion can't say which document is showing: ask again
        skipped = [c[1] for c in _calls + _last if c[1] != here] + [p[2] for p in _pending if p[2] != here]
        _calls[:] = [c for c in _calls if c[1] == here]
        _last[:] = [c for c in _last if c[1] == here]
        _pending[:] = [p for p in _pending if p[2] == here]
        if skipped:
            names = sorted({'"{}"'.format(_job_names[t]) if _job_names.get(t) else 'another job' for t in skipped})
            app.userInterface.messageBox('QuickStack did not finish the setups in {}: another document was '
                                         'showing by then. Open that job and run Orient Part (or Soft Jaws) '
                                         'again.'.format(' and '.join(names)), 'QuickStack')
            if not _queued():
                return
        _refresh_cam(app)
        while _calls:
            fn, _ = _calls.pop(0)
            _IN_COMMAND[0] = False
            try:
                fn()
            except Exception:
                import traceback
                app.userInterface.messageBox('QuickStack failed after the dialog closed:\n'
                                             + traceback.format_exc(), 'QuickStack')
            finally:
                _IN_COMMAND[0] = True
        if _pending:
            self._attach(app)
        if _pending or _calls:
            return                  # a call queued more work: the next event does it, then the last calls
        while _last:
            fn, _ = _last.pop(0)
            try:
                fn()
            except Exception:
                import traceback
                app.userInterface.messageBox('QuickStack failed after the dialog closed:\n'
                                             + traceback.format_exc(), 'QuickStack')

    def _attach(self, app):
        problems = []
        try:
            from . import fusion_stack
            from .fusion_register import active_design
            design = active_design()
            cam = _cam_product(app.activeDocument)
            while _pending:
                name, key, _ = _pending.pop(0)
                setup = find_setup(cam, name)
                occs = fusion_stack.workholding_occurrences(design, key) if design else []
                if setup is None or not occs:
                    continue
                trail.step('setups: attaching fixtures to {} (after the command)'.format(name))
                notes = []
                try:
                    _fixtures(setup, occs, notes)
                    _repoint_wcs(setup, occs, notes)
                except Exception as ex:            # the other setups still get theirs
                    clear_api_error(cam)
                    trail.step('setups: {} fixtures failed ({})'.format(name, ex))
                    notes.append('Fixtures not attached: {}'.format(ex))
                problems += ['{}: {}'.format(name, n) for n in notes]
            trail.step('setups: fixtures attached')
            from .fusion_job import _save
            _save(design, 'QuickStack: fixtures attached')
        except Exception as ex:
            clear_api_error()
            problems += ['{}: Fixtures not attached.'.format(p[0]) for p in _pending] + [str(ex)]
            _pending[:] = []                       # no event is coming for these, and _last waits for them
        if problems:
            app.userInterface.messageBox('Fixtures not attached to every setup. Pick them in the setup '
                                         '(Fixture tab) if needed:\n\n' + '\n'.join(problems), 'QuickStack')


def start():
    app = adsk.core.Application.get()
    try:
        app.unregisterCustomEvent(ATTACH_EVENT)
    except Exception:
        pass
    ev = app.registerCustomEvent(ATTACH_EVENT)
    h = _Attach()
    ev.add(h)
    _attach_handlers.append(h)


def stop():
    try:
        adsk.core.Application.get().unregisterCustomEvent(ATTACH_EVENT)
    except Exception:
        pass
    for queue in (_pending, _calls, _last):
        queue.clear()                             # so the timer stops asking
    if _timer[0] is not None:
        _timer[0].cancel()
        _timer[0] = None
    _attach_handlers.clear()


def build_softjaw_setup(design):
    """Create the OP2 Softjaws setup (after OP 2 in the list) for cutting the jaws: model = the
    cut soft jaws, stock = their box, WCS = model box top center, fixtures = the rest of the
    OP 2 stack, machine = OP 2's, toolpaths from the template picked in New Job. An existing
    one is left as it is, except that toolpaths it never had are generated (not while an old OP 2
    stack is still in the job: the setup may be on its jaws). Returns notes."""
    from . import fusion_stack, fusion_templates as ft
    from .fusion_register import load_config
    app = adsk.core.Application.get()
    notes = []
    cam = _cam(app)
    if cam is None:
        return ['OP2 Softjaws: could not open Manufacture.']
    kept = find_setup(cam, ft.SOFTJAW_SETUP)
    if kept is not None:
        if fusion_stack.has_retired(design, 'op2'):
            # Its model may still be the old, hidden jaws: toolpaths on those look fine and are wrong.
            return ['OP2 Softjaws setup kept, no toolpaths generated: an old OP 2 stack is still in this job '
                    '("Workholding Op2 (old N)", hidden). Check that the setup\'s model is the new jaws, re-pick '
                    'it if not, then right-click OP2 Softjaws > Generate.']
        missing = []
        _missing_toolpaths(kept, design, 'softjaw', missing)
        if missing and not ft.has_toolpaths(kept):
            return ['OP2 Softjaws setup kept (same jaw bodies, re-cut).'] + missing
        return ['OP2 Softjaws setup kept (same jaw bodies, re-cut): regenerate its toolpaths.'] + missing
    group = fusion_stack._group(design, create=False, key='op2')
    if group is None:
        return ['OP2 Softjaws: no OP 2 stack in this job.']
    jaws, rest = [], []
    for native in group.component.occurrences:
        occ = native.createForAssemblyContext(group)
        a = native.attributes.itemByName(fusion_stack.ATTR, fusion_stack.ROLE_ATTR)
        (jaws if a and a.value.startswith('jaw') else rest).append(occ)
    jaw_bodies = [b for o in jaws for b in _bodies(o) if b.isVisible]
    if not jaw_bodies:
        return ['OP2 Softjaws: no soft jaw bodies found in the OP 2 stack.']
    trail.step('softjaw setup: creating with {} jaw bodies'.format(len(jaw_bodies)))
    inp = _setup_input(cam)
    inp.models = jaw_bodies
    inp.name = ft.SOFTJAW_SETUP
    try:
        setup = cam.setups.add(inp)
    except Exception as ex:
        clear_api_error(cam)
        raise RuntimeError('Fusion would not create the {} setup ({}).'.format(ft.SOFTJAW_SETUP, ex))
    # Left at the end of the list on purpose: OP 2's stock is "from preceding setup", so a setup
    # placed right above OP 2 would become OP 2's stock (and moving it there crashed Fusion).
    op2 = find_setup(cam, OP2_NAME)
    trail.step('softjaw setup: stock and WCS')
    _box_stock(setup, notes)
    # The OP 2 stack sits turned over in the job (like OP 2 itself), so the jaw tops face world
    # -Z: same WCS as OP 2, which lands on the jaw top center with Z toward the spindle.
    # X opposite to OP 1's, as the jaws sit on the machine for cutting.
    _wcs(setup, 'model', True, notes, design.rootComponent, flip_x=True)
    if rest:
        trail.step('softjaw setup: fixtures')
        _fixtures(setup, rest, notes)
    if op2 is not None:
        try:
            if op2.machine is not None:
                _assign_machine(setup, op2.machine, notes)
        except Exception:
            pass
    url = None if ft.apply_captured(setup, design, 'softjaw', notes) else ft.job_choices(design).get('softjaw')
    if url == ft.PARENT:
        url = None
    if url:
        # Not generated here: generating this setup's toolpaths inside Soft Jaws has crashed
        # Fusion twice. With Settings > Defaults > Toolpaths on Yes, after the dialog closes.
        if ft.apply(cam, setup, url, False, notes):
            gen = ft.generate_on()
            notes.append(ft.added_note(ft.SOFTJAW_SETUP, gen))
            if gen:
                ft.queue_generate(ft.SOFTJAW_SETUP)
    trail.step('softjaw setup: done')
    return notes
