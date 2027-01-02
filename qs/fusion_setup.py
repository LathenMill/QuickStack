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
from . import softjaw as SJ
from .library import (WCS_MODEL_TOP, WCS_PALLET, WCS_PLATE_TOP, PLATE_WCS_CHOICES, WCS_LABELS, WCS_STOCK_TOP,
                      WCS_STOCK_BOTTOM, WCS_MODEL_BOTTOM, WCS_OP2_POINT, OP2_WCS_DEFAULT,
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
    return [b for b in out if b.isSolid and not SJ.is_uncut(b.name)]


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


def activate_op(key):
    """Make this op's setup (key: prep, op1, op2... or softjaw) the active one: Fusion shows the active setup's machine,
    and leaves the last setup made active."""
    try:
        name = {'prep': PREP_NAME, 'softjaw': SOFTJAW_SETUP_NAME}.get(key) or 'OP {}'.format(key[2:])
        setup = find_setup(_cam(adsk.core.Application.get()), name)
        if setup is not None and not setup.isActive:
            setup.activate()
    except Exception as ex:
        trail.step('setups: {} not made active ({})'.format(key, ex))
        clear_api_error()


def active_axes():
    """The active setup's X, Y and Z directions in the job, or None."""
    try:
        cam = _cam(adsk.core.Application.get())
        setup = next((s for s in cam.setups if s.isActive), None) if cam else None
        if setup is None:
            return None
        m = setup.workCoordinateSystem.asArray()
        return [(m[k], m[k + 4], m[k + 8]) for k in range(3)]
    except Exception as ex:
        trail.step('setups: no axes for the view ({})'.format(ex))
        clear_api_error()
        return None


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


def _find_or_create(cam, name, models, notes, machine=None):
    setup = find_setup(cam, name)
    if setup is None:
        inp = _setup_input(cam)
        inp.models = models
        inp.name = name
        if machine is not None:
            try:
                inp.machine = machine                  # quicker than on a finished setup; _assign_machine checks it
            except Exception:
                clear_api_error(cam)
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
PLATE_TOP_ATTR = 'wcs_plate_top'  # ... and of setups whose WCS it put on the top of the plate
ATTACH_ATTR = 'attach_base'     # ... and of setups whose Part Attach Point QuickStack put there
AXES_ATTR = 'wcs_axes_base'     # ... and of setups whose WCS axes (not origin) are the stack plate's
POINT_ATTR = 'wcs_op2_point'    # ... and of setups whose WCS it put on the point of OP 2's zero (OP2 Softjaws)
WCS_LISTS = (PALLET_ATTR, PLATE_TOP_ATTR, AXES_ATTR, POINT_ATTR)
OP2_POINT = 'QS OP2 zero'       # that point: a joint origin in Part
JAWS_OFFSET = 'softjaw_offset'  # design attribute: the work offset QuickStack gave OP2 Softjaws


def stack_base_origin(groups):
    """The joint origin, in the job, where a placed stack sits on the machine (the adapter or
    zero-point plate's FM_PlateMount, else a bolted-down vise's FM_Bottom / stud), or None."""
    return _stack_origin(groups, nm.stack_base)


def stack_plate_top(groups):
    """The top center of a placed stack's zero-point plate (its FM_WCS; the adapter plate's when the
    stack has no zero-point plate), or None."""
    return _stack_origin(groups, nm.plate_top)


def _stack_origin(groups, pick):
    """The joint origin, in the job, that pick({role: [joint origin names]}) chooses, or None.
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
    hit = pick(pieces)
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
            notes.append('WCS on the stack\'s plate: ' + err)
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


def _wcs_on_plate(setup, choice, groups, notes, design):
    """WCS on the stack's plate, by choice: Zero Point Top Center or Table Top Center. False, with
    nothing changed, when the stack has no such point or Fusion won't take it."""
    attr = {WCS_PALLET: PALLET_ATTR, WCS_PLATE_TOP: PLATE_TOP_ATTR}[choice]
    jo = (stack_plate_top if choice == WCS_PLATE_TOP else stack_base_origin)(groups or [])
    if jo is None or not _wcs_at(setup, jo, notes):
        return False
    for a in WCS_LISTS:
        _remember_pallet(design, setup.name, a == attr, a)
    return True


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


def offset_now(name):
    """The work offset the job's setup of this name has now (it may have been set by hand), or None."""
    try:
        setup = find_setup(_cam_product(adsk.core.Application.get().activeDocument), name)
        return int(_current(setup.parameters.itemByName('job_workOffset')))
    except Exception:
        return None


def _plate_zero(setup, design, stack):
    """Where this setup's WCS is on its stack's plate, as a WCS choice: read from the setup, so one picked by hand
    counts too. One QuickStack put there still counts while it holds the stack that was just replaced. None when
    it's anywhere else."""
    if _current(setup.parameters.itemByName('wcs_orientation_mode')) != 'coordinateSystem':
        return None
    spots = [(WCS_PALLET, stack_base_origin(stack), PALLET_ATTR, nm.is_base_point),
             (WCS_PLATE_TOP, stack_plate_top(stack), PLATE_TOP_ATTR, nm.is_plate_top)]
    spots = [s for s in spots if s[1] is not None]
    picked = _picked(setup.parameters.itemByName('wcs_orientation_cSys'))
    for choice, jo, _, _ in spots:
        if picked and _same_joint_origin(picked[0], jo):
            return choice
    return next((choice for choice, jo, attr, ours in spots if setup.name in _pallet_setups(design, attr) and
                 _stale(setup, 'wcs_orientation_cSys', jo, ours)), None)


def op2_zero_now(design):
    """Where OP 2's WCS really is (it may have been moved by hand): a choice in PLATE_WCS_CHOICES, or WCS_OP2_POINT
    (on the part, or picked by hand).
    None when the job has no OP 2 setup."""
    from . import fusion_stack
    setup = find_setup(_cam_product(adsk.core.Application.get().activeDocument), OP2_NAME)
    if setup is None:
        return None
    return _plate_zero(setup, design, fusion_stack.workholding_occurrences(design, 'op2')) or WCS_OP2_POINT


def _place_wcs(setup, choice, groups, flip, notes, design, root=None, axes=None, part=None):
    """A new setup's WCS and Part Attach Point. Attach point: where the stack sits on the machine.
    WCS by choice: Table Top Center (there too), Zero Point Top Center (the plate's FM_WCS), Model Top
    Center (the part's side toward the spindle in that op) or Model Bottom Center (the side down on the
    jaws), and on OP 1 Stock Top / Bottom
    Center. flip: OP 2 and later. With a stack, the WCS axes are always its plate's. Table or Zero
    Point Top with no stack plate falls back to Model Top Center. axes: (x, z) in the job for a later op whose part sits on a side
    (not the plain flip), used when there's no stack plate. A stack or part that isn't square to
    the job (a picked angled face) takes its WCS axes from its own faces (part: the Part
    occurrence, for that case)."""
    jo = stack_base_origin(groups) if groups else None
    if jo is not None:
        _remember_pallet(design, setup.name, _attach_at(setup, jo, notes), ATTACH_ATTR)
    if choice in PLATE_WCS_CHOICES:
        if _wcs_on_plate(setup, choice, groups, notes, design):
            return
        notes.append('WCS: {} could not be used (no stack plate with that point); Model Top Center used.'.format(
            WCS_LABELS[choice]))
    for a in WCS_LISTS:
        _remember_pallet(design, setup.name, False, a)
    origin = 'stock' if choice in (WCS_STOCK_TOP, WCS_STOCK_BOTTOM) and not flip else 'model'
    side = 'bottom' if choice in (WCS_MODEL_BOTTOM, WCS_STOCK_BOTTOM) else 'top'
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


def _own_bodies(occ):
    """An occurrence's bodies, without a soft jaw's hidden uncut copy."""
    return [b for b in occ.bRepBodies if not SJ.is_uncut(b.name)]


def _plane_faces(occs):
    """Flat faces of these occurrences and everything in them (in the job's coordinates)."""
    out, todo = [], list(occs or [])
    while todo:
        occ = todo.pop()
        try:
            for b in _own_bodies(occ):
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
            for b in _own_bodies(occ):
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
    elif setup.name in _pallet_setups(design, PLATE_TOP_ATTR):
        top = stack_plate_top(groups)
        if top is None:
            notes.append('WCS: the new stack has no plate top center (FM_WCS); pick the WCS yourself.')
        elif _stale(setup, 'wcs_orientation_cSys', top, nm.is_plate_top):
            trail.step('setups: {} WCS moved to the new plate\'s top center'.format(setup.name))
            _wcs_at(setup, top, notes)
    elif setup.name in _pallet_setups(design, AXES_ATTR):
        # Axes are job construction axes + flips (no reference to the old plate): re-derive them
        # from the new plate, keeping the same box point side.
        trail.step('setups: {} WCS axes from the new stack'.format(setup.name))
        box = setup.parameters.itemByName('wcs_origin_boxPoint')
        keep = box.expression if box is not None else None
        if _orient_to(setup, jo, notes, design.rootComponent, groups) and keep:
            try:
                box = setup.parameters.itemByName('wcs_origin_boxPoint')
                if box.expression != keep:
                    box.expression = keep                          # same side, new axes
            except Exception as ex:
                notes.append('WCS box point not put back after the stack change: {}'.format(ex))


def _picked(p):
    """What a geometry parameter holds, as a list (empty when nothing, or it can't be read)."""
    try:
        cur = p.value.value
        try:
            return list(cur)                      # a BaseVector: iterable, no .item()
        except TypeError:
            return [cur.item(k) for k in range(cur.count)]
    except Exception:
        return []


def _stale(setup, pname, jo, ours=nm.is_base_point):
    """True when the parameter should move to jo: it's empty, or holds another stack's joint origin
    of the kind QuickStack picks (ours(name): FM_PlateMount / FM_Bottom / stud, or FM_WCS). False when it's already jo or was picked by hand."""
    p = setup.parameters.itemByName(pname)
    if p is None:
        return False
    items = _picked(p)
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
    if 'jointorigin' not in e.objectType.lower() or not ours(name):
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


def _box_stock(setup, notes, top=0.0):
    """Relative box around the model with no offsets: the raw block for Prep. top: extra on top that Prep
    faces off (dovetail fixtures)."""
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
            want = top if pname.endswith('Top') else 0.0
            if abs(p.value.value - want) > 1e-9:
                p.expression = '{:.4f} mm'.format(want * 10)
        except Exception as ex:
            notes.append('{}: {}'.format(pname, ex))


BOX_JAWS = ('⚠ Stock is a box around the jaws: QuickStack has no copy of them from before they were cut. Go online '
            'and run Soft Jaws again.')


def _jaw_stock(setup, jaws, notes):
    """OP2 Softjaws' stock: the jaws as they were before Soft Jaws cut them (their hidden uncut copies), or a
    box around them when a jaw has none."""
    from . import fusion_stack
    uncut = [fusion_stack.uncut_bodies(o) for o in jaws]
    if uncut and all(uncut):
        try:
            if setup.stockMode != adsk.cam.SetupStockModes.SolidStock:
                setup.stockMode = adsk.cam.SetupStockModes.SolidStock
            err = _assign(setup, 'stockSolids', ['job_stockSolid', 'job_stock_solid'],
                          [b for bodies in uncut for b in bodies])
        except Exception as ex:
            err = str(ex)
        if not err:
            return
        clear_api_error()
        trail.step('softjaw setup: uncut jaws not taken as stock ({})'.format(err))
    notes.append(BOX_JAWS)
    _box_stock(setup, notes)


def _our_jaw_stock(setup):
    """Is the OP2 Softjaws stock QuickStack's own (the uncut jaws, or the plain box older versions set)? One
    the user picked is left alone."""
    modes = adsk.cam.SetupStockModes
    if setup.stockMode == modes.SolidStock:
        return all(SJ.is_uncut(b.name) for b in setup.stockSolids)
    if setup.stockMode != modes.RelativeBoxStock:
        return False
    offsets = [setup.parameters.itemByName('job_stockOffset' + k) for k in ('Sides', 'Top', 'Bottom')]
    return all(p is not None and abs(p.value.value) < 1e-6 for p in offsets)


def _jaw_stock_later(design, setup, group):
    """A job from before the uncut jaws were the stock: change its OP2 Softjaws setup over once the dialog has
    closed. Nothing when it has them already, or has a stock the user picked. Returns notes."""
    from . import fusion_stack, fusion_templates as ft
    if setup.stockMode != adsk.cam.SetupStockModes.RelativeBoxStock or not _our_jaw_stock(setup):
        return []
    if not all(fusion_stack.uncut_bodies(o) for o in _jaws_and_rest(group)[0]):
        return [BOX_JAWS]

    def change():
        now = find_setup(_cam(adsk.core.Application.get()), ft.SOFTJAW_SETUP)
        stack = fusion_stack._group(design, create=False, key='op2')
        if now is None or stack is None:
            return
        trail.step('softjaw setup: stock from a box to the uncut jaws')
        notes = []
        _jaw_stock(now, _jaws_and_rest(stack)[0], notes)
        if notes:
            adsk.core.Application.get().userInterface.messageBox('\n'.join(notes), 'QuickStack Soft Jaws')
    queue_call(change)
    return ['its stock changes to the uncut jaws after you close this message.']


def _jaws_zero(setup, zero, design, stack):
    """(WCS choice, work offset) QuickStack has OP2 Softjaws on now; the choice is None on the top center of the jaws.
    None when its WCS or offset was picked by hand: then it's left alone. stack: the OP 2 stack's pieces, zero: where
    it should go (an offset that's already the right one is nobody's own)."""
    now = lambda n: _current(setup.parameters.itemByName(n))
    offset = now('job_workOffset')
    given = design.attributes.itemByName('QuickStack', JAWS_OFFSET)
    given = given.value if given is not None else None
    if not any(setup.name in _pallet_setups(design, a) for a in (PALLET_ATTR, PLATE_TOP_ATTR, POINT_ATTR)):
        on_jaws = (now('wcs_orientation_mode'), now('wcs_origin_mode'), now('wcs_origin_boxPoint')) == (
            'axesZX', 'modelPoint', 'top center')
        return (None, offset) if on_jaws and offset in ('0', '1', given, str(zero[1]) if zero else offset) else None
    on = WCS_OP2_POINT if _on_point(setup, design) else _plate_zero(setup, design, stack)
    if on is None or given not in (None, offset):
        return None                                     # QuickStack had it somewhere else, or gave it another offset
    return on, offset


def _wcs_differs(setup, zero, design, stack):
    """Does the OP2 Softjaws setup have to move to `zero` (WCS choice, work offset; None: the top center of the jaws)?"""
    now = _jaws_zero(setup, zero, design, stack)
    if now is None or zero is None:
        return now is not None and now[0] is not None
    if now != (zero[0], str(zero[1])):
        return True
    if zero[0] != WCS_OP2_POINT:
        return False
    at, picked = _point_at(design, _op2_frame(stack)), _picked(setup.parameters.itemByName('wcs_orientation_cSys'))
    return at is None or not picked or not picked[0].isValid or picked[0].name != at.name    # older points stay in Part


def _usable_zero(zero, stack):
    """`zero`, or None (the top center of the jaws) when it's OP 2's own point and that can't be used for the jaws."""
    return None if zero is not None and zero[0] == WCS_OP2_POINT and _op2_frame(stack) is None else zero


def zero_unchecked(zero):
    """Is `zero` OP 2's own point, and can't QuickStack tell inside this command whether it's been read right? Until
    Manufacture is refreshed it answers with the spot where the part was. Queued work runs after the refresh."""
    if not _IN_COMMAND[0] or zero is None or zero[0] != WCS_OP2_POINT:
        return False
    setup = find_setup(_cam_product(adsk.core.Application.get().activeDocument), OP2_NAME)
    return setup is not None and not _zero_checked(setup)


def _zero_checked(setup):
    """Is OP 2's zero right even before a refresh: on a joint origin, or the center of the part's box (measured on the
    part, see _op2_frame) with axes that don't turn with the part?"""
    from .fusion_job import PART_NAME
    mode = _current(setup.parameters.itemByName('wcs_orientation_mode'))
    if mode == 'coordinateSystem':
        picked = _picked(setup.parameters.itemByName('wcs_orientation_cSys'))
        return bool(picked) and picked[0].objectType.endswith('JointOrigin')
    if not mode.startswith('axes'):
        return False
    for axis in 'XYZ':
        for e in _picked(setup.parameters.itemByName('wcs_orientation_axis' + axis)):
            inside = e.assemblyContext.fullPathName.split('+') if e.assemblyContext else [PART_NAME]
            if any(name.rsplit(':', 1)[0] == PART_NAME for name in inside):
                return False
    _, x, y, z = setup.workCoordinateSystem.getAsCoordinateSystem()
    return _part_box_point(setup, [(v.x, v.y, v.z) for v in (x, y, z)]) is not None


def _op2_frame(stack):
    """(point, X, Z) of OP 2's zero in the job, cm, read from its setup. None without that setup, or when its Z isn't
    square to the jaws (a zero picked by hand on a slope)."""
    setup = find_setup(_cam_product(adsk.core.Application.get().activeDocument), OP2_NAME)
    if setup is None:
        return None
    o, x, y, z = setup.workCoordinateSystem.getAsCoordinateSystem()      # Manufacture answers in mm
    at, axes = tuple(v / 10.0 for v in (o.x, o.y, o.z)), [(v.x, v.y, v.z) for v in (x, y, z)]
    really = _part_box_point(setup, axes)
    if really is not None and max(abs(p - q) for p, q in zip(at, really)) > 0.002:
        # The part was moved with Manufacture open: until that's refreshed, it answers with the old spot.
        trail.step('softjaw setup: OP 2 zero read at {}, the part has it at {}'.format(at, really))
        at = really
    frame = at, axes[0], axes[2]
    base = stack_base_origin(stack)
    if base is not None:
        a = base.transform.asArray()
        if a[2] * z.x + a[6] * z.y + a[10] * z.z < 0.99999:
            return None
    return frame


def _part_box_point(setup, axes):
    """Where a Model Top / Bottom Center zero is, measured on the part itself (job, cm). None for any other zero, or a
    setup that doesn't have the whole part as its model."""
    from .fusion_register import active_design
    from .fusion_softjaw import _part_bodies
    now = lambda n: _current(setup.parameters.itemByName(n))
    side = now('wcs_origin_boxPoint')
    if now('wcs_orientation_mode') == 'coordinateSystem' or now('wcs_origin_mode') != 'modelPoint' or \
            side not in ('top center', 'bottom center'):
        return None
    bodies = _part_bodies(active_design())
    if not bodies or len(setup.models) != len(bodies):
        return None
    mm = adsk.core.Application.get().measureManager
    boxes = [mm.getOrientedBoundingBox(b, *[adsk.core.Vector3D.create(*a) for a in axes[:2]]) for b in bodies]
    return SJ.box_point([(b.centerPoint.x, b.centerPoint.y, b.centerPoint.z) for b in boxes],
                        [(b.length, b.width, b.height) for b in boxes], axes, side == 'top center')


def _points(part):
    return [jo for jo in part.component.jointOrigins if jo.name.startswith(OP2_POINT)] if part is not None else []


def _on_point(setup, design):
    """Did QuickStack put this setup on the point of OP 2's zero, and is it still there? (Also when that joint
    origin was deleted: then it needs a new one.)"""
    if setup.name not in _pallet_setups(design, POINT_ATTR) or \
            _current(setup.parameters.itemByName('wcs_orientation_mode')) != 'coordinateSystem':
        return False
    picked = _picked(setup.parameters.itemByName('wcs_orientation_cSys'))
    return not picked or not picked[0].isValid or picked[0].name.startswith(OP2_POINT)


def _point_at(design, frame):
    """The joint origin QuickStack has in Part at this (point, X, Z), or None."""
    from .fusion_job import PART_NAME, _top_occ
    part = _top_occ(design, PART_NAME)
    for jo in _points(part):
        jo = jo.createForAssemblyContext(part)
        a = jo.transform.asArray()
        if frame and all(abs(p - q) < 1e-4 for p, q in zip(
                (a[3], a[7], a[11], a[0], a[4], a[8], a[2], a[6], a[10]), frame[0] + frame[1] + frame[2])):
            return jo
    return None


def _new_point(design, frame, notes):
    """A joint origin in Part, so it moves with the part, at this (point, X, Z) in the job. None when it can't be made.
    Older ones stay, hidden, and are used again (_point_at): Fusion went down when one was deleted right after the
    setup had moved off it."""
    from .fusion_job import PART_NAME, _top_occ, _seat_origin
    part = _top_occ(design, PART_NAME)
    into = part.transform2.copy()
    into.invert()
    at, axes = adsk.core.Point3D.create(*frame[0]), [adsk.core.Vector3D.create(*v) for v in frame[1:]]
    for v in [at] + axes:
        v.transformBy(into)
    taken = {jo.name for jo in _points(part)} | {sk.name for sk in part.component.sketches}
    name = next(n for n in [OP2_POINT] + ['{} {}'.format(OP2_POINT, k) for k in range(2, 99)] if n not in taken)
    jo, err = _seat_origin(part.component, (at.x, at.y, at.z), *[(v.x, v.y, v.z) for v in axes],
                           sketch_name=name, jo_name=name)
    if jo is None:
        notes.append('OP 2\'s zero point: ' + err)
        return None
    jo.isLightBulbOn = False
    return jo.createForAssemblyContext(part)


def _jaws_to(setup, zero, stack, notes, design):
    """OP2 Softjaws' WCS and offset = `zero`, and remember the offset: another one later was set by hand. False,
    with nothing changed, when it can't be."""
    if zero[0] == WCS_OP2_POINT:
        frame = _op2_frame(stack)
        jo = frame and (_point_at(design, frame) or _new_point(design, frame, notes))
        if not jo or not _wcs_at(setup, jo, notes):
            return False
        for a in WCS_LISTS:
            _remember_pallet(design, setup.name, a == POINT_ATTR, a)
    elif not _wcs_on_plate(setup, zero[0], stack, notes, design):
        return False
    _work_offset(setup, zero[1], notes)
    design.attributes.add('QuickStack', JAWS_OFFSET, str(zero[1]))
    return True


def _jaws_on_top(setup, notes, design):
    """OP2 Softjaws' WCS = the top center of the jaws, with the job's axes turned over like OP 2. Its offset is left
    alone."""
    _place_wcs(setup, WCS_MODEL_TOP, None, True, notes, design, design.rootComponent,
               axes=((-1.0, 0.0, 0.0), (0.0, 0.0, -1.0)))


def jaws_touch_off(design, zero):
    """(text for the message, line for the setup's notes) on setting OP2 Softjaws' zero off the jaws, when that's
    OP 2's zero on the part. None when it's on the plate, on the jaws, or picked by hand."""
    from . import fusion_stack, fusion_templates as ft
    stack = fusion_stack.workholding_occurrences(design, 'op2')
    zero = _usable_zero(zero, stack)
    group = fusion_stack._group(design, create=False, key='op2')
    setup = find_setup(_cam_product(adsk.core.Application.get().activeDocument), ft.SOFTJAW_SETUP)
    if zero is None or zero[0] != WCS_OP2_POINT or group is None or setup is None or \
            _jaws_zero(setup, zero, design, stack) is None:
        return None
    boxes = [b.boundingBox for o in _jaws_and_rest(group)[0]
             for b in fusion_stack.split_jaw([b for b in _bodies(o) if b.isLightBulbOn])[0]]
    if not boxes:
        return None
    um = design.unitsManager
    unit = um.defaultLengthUnits
    return SJ.touch_off(offset_label(zero[1]), SJ.jaws_in_wcs(*_op2_frame(stack), boxes=[
        ((b.minPoint.x, b.minPoint.y, b.minPoint.z), (b.maxPoint.x, b.maxPoint.y, b.maxPoint.z)) for b in boxes]),
        unit, um.convert(1.0, 'cm', unit))


def softjaw_wcs_later(design, zero):
    """Put an OP2 Softjaws setup that's already there on `zero`, OP 2's (WCS choice, work offset), once the dialog has
    closed. On the top center of the jaws when OP 2's can't be used. Nothing when it's there or was picked by
    hand. Returns notes."""
    from . import fusion_stack, fusion_templates as ft
    setup = find_setup(_cam(adsk.core.Application.get()), ft.SOFTJAW_SETUP)
    stack = fusion_stack.workholding_occurrences(design, 'op2')
    zero = _usable_zero(zero, stack)
    if setup is None or not _wcs_differs(setup, zero, design, stack):
        return []
    if zero is not None and zero[0] != WCS_OP2_POINT and (
            stack_plate_top if zero[0] == WCS_PLATE_TOP else stack_base_origin)(stack) is None:
        return []                                       # no such point on this stack: OP 2 isn't on it either

    def change():
        now = find_setup(_cam(adsk.core.Application.get()), ft.SOFTJAW_SETUP)
        if now is None:
            return
        trail.step('softjaw setup: WCS to {}'.format(zero or 'the top of the jaws'))
        notes = []
        if zero is None:
            _jaws_on_top(now, notes, design)
        elif not _jaws_to(now, zero, fusion_stack.workholding_occurrences(design, 'op2'), notes, design):
            notes.append('⚠ OP2 Softjaws: its WCS could not be moved to OP 2\'s zero. Pick it yourself before you post it.')
        if notes:
            adsk.core.Application.get().userInterface.messageBox('\n'.join(notes), 'QuickStack Soft Jaws')
    queue_call(change)
    if zero is None:
        n = offset_now(ft.SOFTJAW_SETUP)
        return ['⚠ its WCS changes to the top center of the jaws after you close this message, because OP 2\'s zero '
                'can\'t be used for the jaws. Its offset stays {}: touch it off on the jaws before you cut them, '
                'or pick another one. Generate and post its toolpaths again before you run it.'.format(
                    offset_label(n) if n else 'as it is')]
    return ['⚠ its WCS changes to OP 2\'s, {} {}, after you close this message. Generate and post its toolpaths '
            'again before you run it.'.format(offset_label(zero[1]), WCS_LABELS.get(zero[0], 'on the part'))]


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


def _fixtures(setup, fixtures, notes, more=()):
    """Fixtures = all bodies of these occurrences, and the bodies in `more`."""
    bodies = [b for occ in fixtures for b in _bodies(occ)] + list(more)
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
             offset=None, offset_changed=False, axes=None, wcs_changed=False, turned=False):
    """What build_setups needs for OP n (n >= 2). axes: (x, z) of the part's pose in the job when
    it sits on a side rather than the plain flip (None for the flip). wcs_changed / offset_changed:
    Orient's choice differs from the one saved with the job, so an existing setup gets it again.
    turned: the kept stack sits turned another way in the job than before."""
    return {'n': n, 'key': qo.key(n), 'name': qo.name(n), 'fixtures': fixtures, 'machine_url': machine_url,
            'soft': soft, 'kept': kept, 'wcs': wcs,
            'offset': offset if offset is not None else qo.default_offset(n),
            'offset_changed': offset_changed, 'axes': axes, 'wcs_changed': wcs_changed, 'turned': turned}


def build_setups(app, part, stock, fixtures, dovetail, machine_url='', prep_fixtures=None,
                 prep_machine_url=None, op1_kept=False, prep_kept=False, op1_wcs=WCS_MODEL_TOP,
                 later=(), op_count=None, op1_offset=OP1_OFFSET, op1_offset_changed=False,
                 prep_facing=0.0, prep_zero=None):
    """Create or update Prep (dovetail jobs), OP 1, and OP 2 .. OP n (`later`, from later_op).
    Returns {name: notes}. op1_wcs: the OP 1 WCS choice (defaults.op1_wcs); each later op has the job's
    WCS choice (library.WCS_*). Each setup gets its work offset when it's
    made or when Orient's choice changed, and so does its WCS. Setups past op_count are left alone (they may have
    toolpaths), with a note. prep_facing: raw stock over the dovetail for Prep to face off. prep_zero:
    (WCS choice, work offset) for a new Prep setup, or None for the block's own bottom center."""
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
        prep, created = _find_or_create(cam, PREP_NAME, stock_bodies, notes, prep_machine)
        prep_new = created
        if prep_new:
            trail.step('setups: Prep stock and WCS')
            _box_stock(prep, notes, prep_facing)
            if prep_zero and prep_fixtures:
                _place_wcs(prep, prep_zero[0], prep_fixtures, True, notes, design, root)
                _work_offset(prep, prep_zero[1], notes)
            else:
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
    op1, op1_new = _find_or_create(cam, OP1_NAME, part_bodies, notes, machine)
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
    if op1_new or op1_offset_changed:
        _work_offset(op1, op1_offset, notes)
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
        op_machine = _mach(op['machine_url']) if op['machine_url'] else machine
        setup, new = _find_or_create(cam, name, part_bodies, notes, op_machine)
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
                if op.get('turned') and not op['wcs_changed']:
                    # The WCS axes are the plate's: they turn with it (only ones QuickStack set).
                    _repoint_wcs(setup, op['fixtures'], notes)
            else:
                # Always give the setup its new stack: Fusion often keeps the old fixture list when
                # asked to clear it (the log shows "left after release: 5"), and a setup left
                # pointing at deleted jaws freezes Manufacture the moment any setup is clicked.
                if op['soft']:
                    notes.append('Run Soft Jaws again: the jaws are back to blanks.')
                queue_fixtures(name, key)
        trail.step('setups: {} machine'.format(name))
        _assign_machine(setup, op_machine, notes)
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
_in_execute = [False]   # Build Job / Soft Jaws is building (its message may be showing)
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
                                         'showing by then. Open that job and run Build Job (or Soft Jaws) '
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
        if _pending or _old_stacks():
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
            if design:
                problems += delete_old_stacks(design, cam)
            from .fusion_job import _save
            _save(design, 'QuickStack: fixtures attached')
        except Exception as ex:
            clear_api_error()
            problems += ['{}: Fixtures not attached.'.format(p[0]) for p in _pending] + [str(ex)]
            _pending[:] = []                       # no event is coming for these, and _last waits for them
        if problems:
            app.userInterface.messageBox('Some setups need a look:\n\n' + '\n'.join(problems), 'QuickStack')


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


def name_programs(design, only=None):
    """Fill in each setup's program number and comment from the work order and part name (workorder.py).
    only: one slot ('softjaw'). Returns notes."""
    import json
    from . import workorder as W
    from .fusion_job import _job_name
    from .newfrom import key_for
    from .names import without_ending
    from .fusion_register import load_config
    cam = _cam_product(design.parentDocument)
    wo = design.attributes.itemByName('QuickStack', 'work_order')
    done = design.attributes.itemByName('QuickStack', 'programs')
    try:
        last = json.loads(done.value)
    except (AttributeError, ValueError):
        last = {}
    part, notes, numbers = without_ending(_job_name(design), load_config().get('job_ending')), [], []
    for setup in (cam.setups if cam else []):
        slot = key_for(setup.name)
        if slot not in W.PROGRAM_DIGIT or (only and slot != only):
            continue
        was = last.get(slot) or [None, None]
        want = [W.program_number(wo.value if wo else '', slot), W.program_comment(part, slot)]
        for k, (param, untouched) in enumerate((('job_programName', W.FUSION_NUMBERS), ('job_programComment', ('',)))):
            try:
                p = setup.parameters.itemByName(param)
                new = W.fill_in(str(p.value.value), want[k], was[k], untouched)
                if new is not None:
                    p.value.value = new
                    if str(p.value.value) != new:
                        raise RuntimeError('Fusion kept ' + repr(p.value.value))
                    was[k] = new
                if k == 0:
                    numbers.append(str(p.value.value))
            except Exception as ex:
                clear_api_error(cam)
                trail.step('setups: {} {} not set ({})'.format(setup.name, param, ex))
                notes.append('{}: program {} not filled in. Type it in the setup, Post Process tab.'.format(
                    setup.name, 'comment' if k else 'number'))
        last[slot] = was
    design.attributes.add('QuickStack', 'programs', json.dumps(last))
    warn = W.number_warning(numbers)
    return notes + ([warn] if warn else [])


def write_workholding(design, lib, stacks, zero_line=None):
    """Each setup's workholding in its notes (setup_notes.py). stacks: {slot: the stack as this job uses it,
    or None}; a setup whose slot isn't in it is left alone. zero_line: OP2 Softjaws' (jaws_touch_off). Turned off in Settings: QuickStack's lines are
    taken out again. Returns notes for the message."""
    import json
    from . import defaults as qd
    from . import setup_notes as N
    from .newfrom import key_for
    from .fusion_register import load_config
    on = qd.setup_notes(load_config())
    done = design.attributes.itemByName('QuickStack', 'setup_notes')
    try:
        last = json.loads(done.value)
    except (AttributeError, TypeError, ValueError):
        last = {}
    if not on and not last:
        return []
    cam, out = _cam_product(design.parentDocument), []
    for setup in (cam.setups if cam else []):
        slot = key_for(setup.name)
        if slot not in stacks:
            continue
        want = N.lines(lib, stacks[slot]) if on else []
        if want and slot == 'softjaw' and zero_line:
            want.append(N.zero_line(zero_line))
        try:
            new = N.merge(setup.notes or '', want, last.get(slot))
            if new is not None:
                setup.notes = new
                if (setup.notes or '').split() != new.split():
                    raise RuntimeError('Fusion kept ' + repr(setup.notes))
            last[slot] = want
        except Exception as ex:
            clear_api_error(cam)
            trail.step('setups: {} notes not set ({})'.format(setup.name, ex))
            out.append('⚠ {}: the workholding in its setup notes was not updated. Check the notes before you '
                       'post.'.format(setup.name))
    design.attributes.add('QuickStack', 'setup_notes', json.dumps({k: v for k, v in last.items() if v}))
    return out


# On the job while the OP2 Softjaws setup Build made still has uncut jaws: no toolpaths until they're cut.
JAWS_WAITING = 'softjaw_waiting'


def _uses_stack(setup, group):
    """True when all of this setup's models are pieces of that stack (not of one that was swapped out)."""
    try:
        paths = ['+' + m.assemblyContext.fullPathName + '+' for m in setup.models]
        return bool(paths) and all('+' + group.name + '+' in p for p in paths)
    except Exception:
        return False


# What a setup can pick on a stack besides its bodies: its zero and its Part Attach Point.
_STACK_PICKS = ('wcs_orientation_cSys', 'wcs_origin_point', 'wcs_orientation_axisZ', 'wcs_orientation_axisX',
                'job_positionReference_origin_point')


def _still_on(setup, group):
    """What this setup still has on that stack ('part', 'fixtures', 'zero'...), or None. A list Fusion won't
    read counts as being on it: a setup pointing at deleted bodies takes Fusion down."""
    def on(items):
        for x in items:
            occ = x if hasattr(x, 'fullPathName') else x.assemblyContext
            if occ is not None and '+' + group.name + '+' in '+' + occ.fullPathName + '+':
                return True
        return False
    try:
        if on(setup.models):
            return 'part'
        if on(setup.fixtures):
            return 'fixtures'
        if on(setup.stockSolids):
            return 'stock'
        for pname in _STACK_PICKS:
            p = setup.parameters.itemByName(pname)
            if p is not None and on(p.value.value or []):
                return 'attach point' if pname.startswith('job_') else 'zero'
    except Exception as ex:
        trail.step('setups: {} could not be read ({})'.format(setup.name, ex))
        clear_api_error()
        return 'picks (Fusion could not read them)'
    return None


def _old_stacks():
    try:
        from . import fusion_stack
        from .fusion_register import active_design
        return fusion_stack.retired(active_design())
    except Exception:
        return []


def delete_old_stacks(design, cam):
    """Delete the stacks that were swapped out, now the setups have the new ones. Only after the command has
    closed. One a setup is still on stays, hidden. Returns lines for the user about those."""
    from . import fusion_stack
    notes = []
    for group in fusion_stack.retired(design):
        name = group.name
        users = [(s.name, _still_on(s, group)) for s in cam.setups]
        users = ['{} ({})'.format(n, what) for n, what in users if what]
        if not users:
            trail.step('stack: deleting {} (no setup uses it)'.format(name))
            try:
                if group.deleteMe():
                    continue
            except Exception as ex:
                trail.step('stack: {} not deleted ({})'.format(name, ex))
                clear_api_error(cam)
            notes.append('Fusion would not delete "{}". Delete it in the browser.'.format(name))
            continue
        trail.step('stack: {} kept, used by {}'.format(name, ', '.join(users)))
        notes.append('"{}" is still used by {}, so it was kept, hidden. Pick the new stack there (or delete that '
                     'setup), then click Build again to remove it.'.format(name, ', '.join(users)))
    return notes


def _softjaws_to_new(design):
    """OP2 Softjaws was on jaws that were swapped out: put it on the new ones, once the command has closed."""
    def move():
        from . import fusion_stack, fusion_templates as ft
        setup = find_setup(_cam(adsk.core.Application.get()), ft.SOFTJAW_SETUP)
        group = fusion_stack._group(design, create=False, key='op2')
        if setup is None or group is None or _uses_stack(setup, group):
            return
        jaws, rest = _jaws_and_rest(group)
        trail.step('softjaw setup: moving to the new jaws')
        notes = []
        shown = group.isLightBulbOn
        group.isLightBulbOn = True                       # in a hidden stack no jaw counts as visible
        try:
            jaw_bodies, bolts = _jaw_bodies(jaws)
            err = _assign(setup, 'models', ['job_model'], jaw_bodies, compare=False)
            if err:
                notes.append(err)
            _fixtures(setup, rest, notes, bolts)
            _repoint_wcs(setup, [group], notes)
            if _our_jaw_stock(setup):
                _jaw_stock(setup, jaws, notes)
        finally:
            group.isLightBulbOn = shown
        for n in notes:
            trail.step('softjaw setup: ' + n)            # delete_old_stacks tells the user if it's still on the old one
    queue_call(move)


def _jaws_and_rest(group):
    from . import fusion_stack
    jaws, rest = [], []
    for native in group.component.occurrences:
        a = native.attributes.itemByName(fusion_stack.ATTR, fusion_stack.ROLE_ATTR)
        (jaws if a and a.value.startswith('jaw') else rest).append(native.createForAssemblyContext(group))
    return jaws, rest


def _jaw_bodies(jaws):
    """What shows in these soft jaws: (the jaws to cut, the bolts and pins in them)."""
    from . import fusion_stack
    split = [fusion_stack.split_jaw([b for b in _bodies(o) if b.isVisible]) for o in jaws]
    return [b for jaw, _ in split for b in jaw], [b for _, bolts in split for b in bolts]


def softjaw_setup_after_build(design, soft, zero=None):
    """Build's part of the OP2 Softjaws setup. soft: OP 2 is on soft jaws, so the setup is made now, without
    toolpaths; Soft Jaws adds those once there's a pocket. One still waiting for its jaws to be cut, with no
    toolpaths in it, follows a change of stack: made again, or taken out when OP 2 isn't on soft jaws any more.
    One made for jaws that were swapped out is put on the new jaws after the command.
    Returns notes, or None when there's no new setup."""
    from . import fusion_stack, fusion_templates as ft
    cam = _cam(adsk.core.Application.get())
    kept = find_setup(cam, ft.SOFTJAW_SETUP)
    if kept is not None:
        waiting = design.attributes.itemByName('QuickStack', JAWS_WAITING)
        group = fusion_stack._group(design, create=False, key='op2')
        if soft and _uses_stack(kept, group):
            return None
        if kept.allOperations.count or (soft and waiting is None):
            if soft and fusion_stack.has_retired(design, 'op2'):
                _softjaws_to_new(design)
                return ['Toolpaths in OP2 Softjaws: re-pick anything they had on the old jaws, then Generate.'
                        ] if kept.allOperations.count else []
            return None
        trail.step('softjaw setup: OP 2 changed, taking the empty setup out')
        kept.deleteMe()
        if waiting is not None:
            waiting.deleteMe()
    if not soft:
        return None
    was = next((s for s in cam.setups if s.isActive), None)
    notes = build_softjaw_setup(design, zero, cut=False)
    if was is not None:
        was.activate()
    return notes


def _softjaw_toolpaths(cam, setup, design, notes):
    """The Jaw cut template (or the parent job's operations) in the OP2 Softjaws setup."""
    from . import fusion_templates as ft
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


def _jaws_now_cut(design):
    """The setup Build made has its pocket now: add its toolpaths once the dialog has closed (changing a setup
    that's already there inside a command has crashed Fusion). Returns notes."""
    from . import fusion_templates as ft
    if not ft.job_choices(design).get('softjaw') and ft.captured_for(design, 'softjaw')[0] is None:
        return []

    def fill():
        app = adsk.core.Application.get()
        notes = []
        try:
            cam = _cam(app)
            setup = find_setup(cam, ft.SOFTJAW_SETUP)
            if setup is not None and not setup.allOperations.count:
                _softjaw_toolpaths(cam, setup, design, notes)
        except Exception as ex:
            clear_api_error()
            notes.append('OP2 Softjaws: toolpaths not added ({}).'.format(ex))
        if notes:
            app.userInterface.messageBox('\n'.join(notes), 'QuickStack Soft Jaws')
    queue_call(fill)
    return ['toolpaths are added after you close this message.']


def build_softjaw_setup(design, zero=None, cut=True):
    """Create the OP2 Softjaws setup (after OP 2 in the list) for cutting the jaws: model = the
    cut soft jaws, stock = the same jaws before they were cut (_jaw_stock), WCS = `zero` (WCS choice, work offset;
    library.softjaw_zero: the same point and offset as OP 2), or model box top center when that can't be used, fixtures = the rest of the OP 2 stack, machine = OP 2's, toolpaths from the template picked in New Job. An existing
    one is left as it is (Build's, made before the jaws were cut, gets its toolpaths now), except that
    toolpaths it never had are generated (not while an old OP 2
    stack is still in the job: the setup may be on its jaws). cut: the jaws have their
    pocket; without it no toolpaths are added. Returns notes."""
    from . import fusion_stack, fusion_templates as ft
    from .fusion_register import load_config
    app = adsk.core.Application.get()
    notes = []
    cam = _cam(app)
    if cam is None:
        return ['OP2 Softjaws: could not open Manufacture.']
    kept = find_setup(cam, ft.SOFTJAW_SETUP)
    waiting = design.attributes.itemByName('QuickStack', JAWS_WAITING)
    if kept is not None and waiting is not None:
        if not cut:
            return []
        group = fusion_stack._group(design, create=False, key='op2')
        if _uses_stack(kept, group):
            waiting.deleteMe()
            if not kept.allOperations.count:
                return _jaw_stock_later(design, kept, group) + _jaws_now_cut(design)     # stock before toolpaths
    if kept is not None:
        if fusion_stack.has_retired(design, 'op2'):
            # It's on the old jaws until this closes: toolpaths made now look fine and are wrong.
            _softjaws_to_new(design)
            return ['OP2 Softjaws goes onto the new jaws after you close this message; no toolpaths generated. '
                    'Re-pick anything its toolpaths had on the old jaws, then right-click OP2 Softjaws > Generate.']
        group = fusion_stack._group(design, create=False, key='op2')
        missing = _jaw_stock_later(design, kept, group) if group and _uses_stack(kept, group) else []
        had = len(missing)
        _missing_toolpaths(kept, design, 'softjaw', missing)
        if len(missing) > had and not ft.has_toolpaths(kept):
            return ['OP2 Softjaws setup kept (same jaw bodies, re-cut).'] + missing
        return ['OP2 Softjaws setup kept (same jaw bodies, re-cut): regenerate its toolpaths.'] + missing
    group = fusion_stack._group(design, create=False, key='op2')
    if group is None:
        return ['OP2 Softjaws: no OP 2 stack in this job.']
    jaws, rest = _jaws_and_rest(group)
    shown = group.isLightBulbOn
    group.isLightBulbOn = True                       # in a hidden stack no jaw counts as visible
    jaw_bodies, bolts = _jaw_bodies(jaws)
    if not jaw_bodies:
        group.isLightBulbOn = shown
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
    finally:
        group.isLightBulbOn = shown
    # Left at the end of the list on purpose: OP 2's stock is "from preceding setup", so a setup
    # placed right above OP 2 would become OP 2's stock (and moving it there crashed Fusion).
    op2 = find_setup(cam, OP2_NAME)
    trail.step('softjaw setup: stock and WCS')
    _jaw_stock(setup, jaws, notes)
    # The OP 2 stack sits turned over in the job (like OP 2 itself), so the jaw tops face world -Z. On the
    # jaw top center, X is opposite to OP 1's, as the jaws sit on the machine for cutting.
    stack = fusion_stack.workholding_occurrences(design, 'op2')
    base = stack_base_origin(stack)
    if base is not None:
        _remember_pallet(design, setup.name, _attach_at(setup, base, notes), ATTACH_ATTR)
    unchecked = zero_unchecked(zero)                  # then it's moved after the command (fusion_softjaw.zero_later)
    zero = None if unchecked else _usable_zero(zero, stack)
    if unchecked:
        _jaws_on_top(setup, notes, design)
    elif not zero or not _jaws_to(setup, zero, stack, notes, design):
        notes.append('WCS: {}, so it\'s on the top center of the jaws. Pick its work offset yourself.'.format(
            'the zero on the plate could not be used' if zero and zero[0] != WCS_OP2_POINT else
            'OP 2\'s zero can\'t be used for the jaws'))
        _jaws_on_top(setup, notes, design)
    if rest or bolts:
        trail.step('softjaw setup: fixtures')
        _fixtures(setup, rest, notes, bolts)
    if op2 is not None:
        try:
            if op2.machine is not None:
                _assign_machine(setup, op2.machine, notes)
        except Exception:
            pass
    if cut:
        _softjaw_toolpaths(cam, setup, design, notes)
    else:
        design.attributes.add('QuickStack', JAWS_WAITING, '1')
    trail.step('softjaw setup: done')
    return notes
