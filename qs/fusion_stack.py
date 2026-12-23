"""Insert a stack into a job and joint every piece to its computed position.

Each piece (plate, vise, jaws, stock) gets a target joint origin in the job's root at the world
frame xform.layout() computed, and a rigid joint from its own FM_ origin to that target. Joints
are timeline features, so the positions stick (moving occurrences directly did not).
"""

import adsk.core
import adsk.fusion

from . import names as nm
from . import ops as qo
from . import xform as X
from . import trail
from .fusion_job import (ATTR, STOCK_NAME, _recompute, _health, _unground, _fmt_matrix,
                         _seat_origin, _top_occ)

ROLE_ATTR = 'stack_role'
URN_ATTR = 'stack_urn'          # which library file a placed piece came from
GROUP_ATTR = 'workholding_group'
GROUP_NAME = 'Workholding'
GROUP_NAMES = dict({'op1': 'Workholding', 'prep': 'Workholding Prep'},
                   **{k: 'Workholding Op{}'.format(k[2:]) for k in qo.all_later_keys()})
KEYS = ('op1', 'prep') + tuple(qo.all_later_keys())


def _tname(key, role):
    return TARGET + role if key == 'op1' else '{}{}:{}'.format(TARGET, key, role)


def _jname(key, role):
    return JOINT + role if key == 'op1' else '{}{}:{}'.format(JOINT, key, role)


def _belongs(name, prefix, key):
    """Is a QS target/joint name part of this setup's stack? OP 1 names carry no key."""
    if not name.startswith(prefix):
        return False
    rest = name[len(prefix):]
    if key == 'op1':
        return not any(rest.startswith(k + ':') for k in KEYS if k != 'op1')
    return rest.startswith(key + ':')
TARGET = 'QS target '
JOINT = 'QS stack '


def _m4(mx):
    return [[mx.getCell(r, c) for c in range(4)] for r in range(4)]


def frames_of(occ):
    """{name: 4x4 frame in the occurrence's own file coordinates} for its joint origins."""
    out = {}
    for jo in occ.component.jointOrigins:
        try:
            out[jo.name] = _m4(jo.transform)
        except Exception:
            pass
    return out


def _group(design, create=True, key='op1'):
    """A setup's Workholding component (one lightbulb per setup's stack)."""
    root = design.rootComponent
    for occ in root.occurrences:
        a = occ.attributes.itemByName(ATTR, GROUP_ATTR)
        if a and (a.value == key or (key == 'op1' and a.value == '1')):
            return occ
    if not create:
        return None
    occ = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    occ.component.name = GROUP_NAMES[key]
    occ.attributes.add(ATTR, GROUP_ATTR, key)
    occ.isGrounded = True
    return occ


def has_retired(design, key):
    """True while an old stack of this setup, taken out of use by retire_stack, is still in the job."""
    for occ in design.rootComponent.occurrences:
        a = occ.attributes.itemByName(ATTR, GROUP_ATTR)
        if a and a.value.startswith(key + '_old'):
            return True
    return False


def workholding_occurrences(design, key='op1'):
    """What a setup should treat as fixtures: its Workholding group (or, for OP 1 in jobs made
    before the group existed, the stack pieces at the top level)."""
    g = _group(design, create=False, key=key)
    if g is not None:
        return [g]
    if key != 'op1':
        return []
    return [o for o in design.rootComponent.occurrences if o.attributes.itemByName(ATTR, ROLE_ATTR)]


def remove_stack(design, key=None):
    """Remove one setup's stack (key), or every stack (key None)."""
    keys = KEYS if key is None else (key,)
    trail.step('stack: removing {}'.format(', '.join(keys)))
    root = design.rootComponent
    for k in keys:
        for j in list(root.joints):
            if _belongs(j.name, JOINT, k):
                j.deleteMe()
        g = _group(design, create=False, key=k)
        if g is not None:
            g.deleteMe()
        if k == 'op1':
            for occ in list(root.occurrences):       # stack pieces from before the group existed
                if occ.attributes.itemByName(ATTR, ROLE_ATTR):
                    occ.deleteMe()
        for jo in list(root.jointOrigins):
            if _belongs(jo.name, TARGET, k):
                jo.deleteMe()
        for sk in list(root.sketches):
            if _belongs(sk.name, TARGET, k):
                sk.deleteMe()


_COPY_CACHE = {}


def _find_file(urn, label):
    """The library file for a fixture, with a plain reason when Fusion can't find it."""
    data = adsk.core.Application.get().data
    try:
        df = data.findFileById(urn)
    except Exception:
        df = None
    if df is not None:
        return df
    try:
        here = data.activeHub.name
    except Exception:
        here = '?'
    # Not in the active hub: look in the other hubs so the message can say where it is.
    found = None
    try:
        keep = data.activeHub
        for k in range(data.dataHubs.count):
            hub = data.dataHubs.item(k)
            if hub.id == keep.id:
                continue
            try:
                data.activeHub = hub
                if data.findFileById(urn) is not None:
                    found = hub.name
                    break
            except Exception:
                pass
        data.activeHub = keep
    except Exception:
        pass
    if found:
        raise RuntimeError('"{}" is in the hub "{}", but Fusion\'s active hub is "{}". Switch to that hub '
                           '(top of the Data Panel) and run Orient again.'.format(label, found, here))
    raise RuntimeError('Fusion can\'t find the file for "{}" in any of your hubs (active hub: "{}"). It may have '
                       'been moved, deleted or not shared with you. Open the fixture and run Register '
                       'on it again.'.format(label, here))


def _fixture_copy(urn, label, df=None):
    """(bodies [(name, temp body)], joint origins {name: frame}) of a library file: from this
    computer's offline copy when it's current (or Fusion is offline), else by opening the file in
    the background (which also refreshes the offline copy). Cached for the current build."""
    if urn in _COPY_CACHE:
        return _COPY_CACHE[urn]
    from . import fusion_fixcache as fc
    if df is None or fc.is_current(urn, df):
        got = fc.load(urn)
        if got is not None:
            trail.step('stack: {} from the offline copy'.format(label))
            _COPY_CACHE[urn] = got
            return got
        if df is None:
            raise RuntimeError(_not_saved([label]))
    app = adsk.core.Application.get()
    keep = app.activeDocument
    src, ours = open_document(app, df)
    trail.step('stack: {} {} to copy it'.format('opened' if ours else 'using the already open', label))
    try:
        d = adsk.fusion.Design.cast(src.products.itemByProductType('DesignProductType'))
        bodies, frames = fc.snapshot(d.rootComponent)
    finally:
        if ours:                       # never close a document the user had open (unsaved edits)
            src.close(False)
        try:
            keep.activate()
        except Exception:
            pass
    fc.save(urn, label, df, bodies, frames)
    _COPY_CACHE[urn] = (bodies, frames)
    return bodies, frames


def open_document(app, df):
    """(document, opened_here). Reuses the document if the user already has this file open, so
    closing ours can never throw away their unsaved edits."""
    for k in range(app.documents.count):
        doc = app.documents.item(k)
        try:
            if doc.dataFile is not None and doc.dataFile.id == df.id:
                return doc, False
        except Exception:
            continue
    return app.documents.open(df, False), True


def _not_saved(labels):
    one = len(labels) == 1
    return ('{} {} saved on this computer for offline use, and Fusion can\'t reach {} right now.\n'
            'Go online once, open Settings > Advanced, tick Save fixtures for offline and click OK.'.format(
                ', '.join('"{}"'.format(x) for x in labels), 'isn\'t' if one else 'aren\'t',
                'it' if one else 'them'))


def stack_problem(lib, stack):
    """Why this stack can't be placed right now, naming every fixture that can't be had, or None.
    Changes nothing: ask it BEFORE taking the old stack out, so the job isn't left with neither."""
    from . import fusion_fixcache as fc
    files, gone = lib.stack_files(stack)
    lines = ['The stack\'s {} no longer in the library.'.format(
        what + (' are' if what == 'jaws' else ' is')) for what in gone]
    missing = [(urn, name) for urn, name in files if not fc.has_copy(urn)]
    if missing and fc.offline():
        lines.append(_not_saved([name for _, name in missing]))
    else:
        for urn, name in missing:             # a fixture with a copy here can always be placed
            try:
                _find_file(urn, name)
            except RuntimeError as ex:
                lines.append(str(ex))
    if lines:
        trail.step('stack "{}" can\'t be placed: {}'.format(stack.get('name'), ' / '.join(lines)))
    return '\n'.join(lines) or None


def _insert_copy(design, group, urn, label, df=None):
    """A local component holding a copy of the fixture's bodies and its FM_ joint origins."""
    bodies, frames = _fixture_copy(urn, label, df)
    native = group.component.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    comp = native.component
    comp.name = label
    tbm = adsk.fusion.TemporaryBRepManager.get()
    bf = comp.features.baseFeatures.add()
    bf.startEdit()
    for name, tb in bodies:
        nb = comp.bRepBodies.add(tbm.copy(tb), bf)
        try:
            nb.name = name
        except Exception:
            pass
    bf.finishEdit()
    for name, f in frames.items():
        jo, err = _seat_origin(comp, X.origin(f), X.axis(f, 0), X.axis(f, 2),
                               sketch_name='QS copy ' + name, jo_name=name)
        if jo is None:
            raise RuntimeError('{}: could not copy {} ({})'.format(label, name, err))
    for sk in comp.sketches:
        sk.isVisible = False
    return native


def _insert_local(design, group, df, urn, label):
    """Fixture made local to the job: a copy of its bodies and FM_ origins (from this computer's
    offline copy when current). Falls back to insert + break link."""
    try:
        return _insert_copy(design, group, urn, label, df)
    except Exception as ex:
        first = ex
    try:
        trail.step('stack: inserting {} and breaking the link'.format(label))
        native = group.component.occurrences.addByInsert(df, adsk.core.Matrix3D.create(), True)
        ok = native.breakLink()
        if ok is not False and native.isValid and not native.isReferencedComponent:
            return native
        try:
            native.deleteMe()
        except Exception:
            pass
        raise RuntimeError('link not broken')
    except Exception as ex:
        raise RuntimeError('Could not bring {} into the job.\nCopy: {}\nInsert + break link: {}'.format(
            label, first, ex))


def _insert(design, urn, role, label, key='op1', copy=False):
    trail.step('stack {}: inserting {} ({})'.format(key, role, label))
    from .fusion_job import local_jobs
    group = _group(design, key=key)
    from . import fusion_fixcache as fc
    df = None
    if not fc.offline():
        try:
            df = _find_file(urn, label)
        except RuntimeError:
            if fc.meta(urn) is None:
                raise
    if df is None or copy:
        # Offline (or the file can't be reached, or a preview): a copy, never a link.
        native = _insert_copy(design, group, urn, label, df)
        native.attributes.add(ATTR, ROLE_ATTR, role)
        native.attributes.add(ATTR, URN_ATTR, urn)
        return native.createForAssemblyContext(group)
    if local_jobs():
        native = _insert_local(design, group, df, urn, label)
        native.attributes.add(ATTR, ROLE_ATTR, role)
        native.attributes.add(ATTR, URN_ATTR, urn)
        return native.createForAssemblyContext(group)
    native = group.component.occurrences.addByInsert(df, adsk.core.Matrix3D.create(), True)
    native.attributes.add(ATTR, ROLE_ATTR, role)
    native.attributes.add(ATTR, URN_ATTR, urn)
    return native.createForAssemblyContext(group)   # root-context proxy, for joints and transforms


def _target(design, role, world, key='op1'):
    root = design.rootComponent
    jo, err = _seat_origin(root, X.origin(world), X.axis(world, 0), X.axis(world, 2),
                           sketch_name=_tname(key, role), jo_name=_tname(key, role))
    if jo is None:
        raise RuntimeError('Target for {}: {}'.format(role, err))
    return jo


def _joint(design, role, occ, fm_name, target, want, key='op1'):
    """Rigid joint occ.fm_name -> target, trying flip/angle until occ lands at `want`."""
    trail.step('stack: jointing {} on {}'.format(role, fm_name))
    root = design.rootComponent
    jos = list(occ.component.jointOrigins)
    hit = nm.find([j.name for j in jos], fm_name)   # same lookup as the layout: any capitalization
    native = next((j for j in jos if j.name == hit), None) if hit else None
    if native is None:
        raise RuntimeError('{} has no joint origin {}.'.format(occ.name, fm_name))
    one = native.createForAssemblyContext(occ)
    _unground(occ)
    tried = []
    for flip in (False, True):
        for ang in (0, 180, 90, 270):
            ji = root.joints.createInput(one, target)
            ji.setAsRigidJointMotion()
            ji.isFlipped = flip
            ji.angle = adsk.core.ValueInput.createByString('{} deg'.format(ang))
            try:
                joint = root.joints.add(ji)
            except Exception as ex:
                tried.append('flip={} angle={} failed: {}'.format(flip, ang, ex))
                continue
            _recompute(design)
            got = _m4(occ.transform2)
            if X.close(got, want, 1e-3):
                joint.name = _jname(key, role)
                return
            tried.append('flip={} angle={} [{}]'.format(flip, ang, _health(joint)))
            joint.deleteMe()
            _recompute(design)
            if 'conflict' in tried[-1].lower():
                break
        else:
            continue
        break
    raise RuntimeError('{}: no joint setting put it in place.\n  '.format(role) + '\n  '.join(tried[:4]))


def place_stack(design, lib, stack, stock_w, drop=0.0, key='op1', held=None, preview=False):
    """Insert and position the stack. Returns a short summary; raises on failure.
    preview: no Stock to joint (Show in 3D); fixtures are copied, and a marker shows where the
    stock's bottom centre would sit."""
    holder = lib.item(stack['fixture'])
    if holder is None:
        raise RuntimeError('The stack\'s vise/fixture is no longer in the library.')
    plate = lib.item(stack['plate']['urn']) if stack.get('plate') else None
    jaw = lib.item(stack['jaws']['urn']) if stack.get('jaws') else None
    if holder['kind'] == nm.VISE and jaw is None:
        raise RuntimeError('The stack\'s jaws are no longer in the library.')

    riser = lib.item(stack['riser']['urn']) if stack.get('riser') else None
    if stack.get('riser') and riser is None:
        raise RuntimeError('The stack\'s riser is no longer in the library.')
    adapter = lib.item(stack['adapter']['urn']) if stack.get('adapter') else None
    if stack.get('adapter') and adapter is None:
        raise RuntimeError('The stack\'s adapter plate is no longer in the library.')

    remove_stack(design, key)
    _COPY_CACHE.clear()          # copies always come from the current library files
    occs = {}
    soft = jaw is not None and jaw.get('kind') == nm.SOFT_JAW

    def ins(urn, role, label):
        # Soft jaws always come in as copies (bodies in their own base feature), so Soft Jaws can
        # re-cut the same body in place; linked jaws can't be, and replacing them breaks setups.
        return _insert(design, urn, role, label, key, copy=preview or (soft and role.startswith('jaw')))
    if adapter:
        occs['adapter'] = ins(adapter['urn'], 'adapter', adapter['name'])
    if plate:
        occs['plate'] = ins(plate['urn'], 'plate', plate['name'])
    if riser:
        occs['riser'] = ins(riser['urn'], 'riser', riser['name'])
        if stack.get('plate2'):
            occs['riser_b'] = ins(riser['urn'], 'riser_b', riser['name'])
    occs['holder'] = ins(holder['urn'], 'holder', holder['name'])
    if holder['kind'] == nm.VISE:
        occs['jaw1'] = ins(jaw['urn'], 'jaw1', jaw['name'])
        occs['jaw2'] = ins(jaw['urn'], 'jaw2', jaw['name'])
    carriage = lib.item(holder.get('carriage')) if holder.get('carriage') else None
    if carriage is not None and holder['kind'] == nm.VISE:
        movers = ('1', '2') if holder.get('centering', True) else ('2',)
        for n in movers:
            occs['carriage' + n] = ins(carriage['urn'], 'carriage' + n, carriage['name'])
            if stack.get('plate2'):
                occs['carriage' + n + '_b'] = ins(carriage['urn'], 'carriage' + n + '_b', carriage['name'])
    if stack.get('plate2'):
        occs['holder_b'] = ins(holder['urn'], 'holder_b', holder['name'])
        occs['jaw1_b'] = ins(jaw['urn'], 'jaw1_b', jaw['name'])
        occs['jaw2_b'] = ins(jaw['urn'], 'jaw2_b', jaw['name'])

    res = X.layout_stack(stack, frames_of(occs['plate']) if plate else None, holder,
                   frames_of(occs['holder']), jaw, frames_of(occs['jaw1']) if jaw else None,
                   stock_w, drop, frames_of(occs['riser']) if riser else None,
                   frames_of(occs['carriage2']) if 'carriage2' in occs else None,
                   frames_of(occs['adapter']) if adapter else None)
    if held is not None:
        res = X.place_held(res, held)     # Prep / OP 2: around the block or part where it already is

    for role in ('adapter', 'plate', 'riser', 'holder', 'jaw1', 'jaw2', 'carriage1', 'carriage2',
                 'riser_b', 'holder_b', 'jaw1_b', 'jaw2_b', 'carriage1_b', 'carriage2_b'):
        if role not in occs:
            continue
        fm_name, world = res['targets'][role]
        if fm_name is None:                       # holder with no plate: ground it as inserted
            occs[role].isGrounded = True
            continue
        _joint(design, role, occs[role], fm_name, _target(design, role, world, key), res['occ'][role], key)

    if held is not None:
        return res
    if preview:
        jo = _target(design, 'stock', res['targets']['stock'][1])   # marker: stock bottom centre
        try:
            jo.name = 'Stock bottom center'
        except Exception:
            pass
        return res
    stock = _top_occ(design, STOCK_NAME)
    _, world = res['targets']['stock']
    _joint(design, 'stock', stock, nm.STOCK, _target(design, 'stock', world), res['occ']['stock'])
    return res


def shift_stack(design, key, delta):
    """Move a setup's whole stack by `delta` (4x4, job coordinates) instead of rebuilding it: the
    same occurrences and bodies stay, so setups that use them as fixtures or models (and cut soft
    jaws) are untouched. Its joints and targets are removed and the pieces are grounded where
    they land. Returns True when moved."""
    group = _group(design, create=False, key=key)
    if group is None:
        return False
    root = design.rootComponent
    trail.step('stack: moving {} with the part'.format(key))
    # Where each piece is NOW, read while its joint still holds it there: once the joints are gone
    # Fusion puts a piece back where it was inserted (its file origin), which scattered the stack.
    pieces = [n.createForAssemblyContext(group) for n in list(group.component.occurrences)]
    now = [_m4(o.transform2) for o in pieces]
    for j in list(root.joints):
        if _belongs(j.name, JOINT, key):
            j.deleteMe()
    for jo in list(root.jointOrigins):
        if _belongs(jo.name, TARGET, key):
            jo.deleteMe()
    for sk in list(root.sketches):
        if _belongs(sk.name, TARGET, key):
            sk.deleteMe()
    for occ, cur in zip(pieces, now):                 # root-context proxies: Fusion only moves these
        _unground(occ)
        m = adsk.core.Matrix3D.create()
        m.setWithArray([v for row in X.mul(delta, cur) for v in row])
        occ.transform2 = m
        try:
            occ.isGrounded = True
        except Exception:
            pass
    _capture(design)
    check = _check_moved(pieces, [X.mul(delta, c) for c in now])
    trail.step('stack: {} moved; check: {}'.format(key, check))
    if check != 'ok':
        raise RuntimeError('the moved pieces did not stay put ({})'.format(check))
    return True


def _capture(design):
    """Keep moved pieces where they were put: capture the position BEFORE anything recomputes,
    or Fusion drops the move and puts unjointed pieces back at their file origin."""
    try:
        if design.snapshots.hasPendingSnapshot:
            design.snapshots.add()
    except Exception as ex:
        trail.step('stack: position capture failed ({})'.format(ex))
    _recompute(design)


def _check_moved(occs, wanted):
    """'ok', or how far the worst piece is from where it should be (cm), after the recompute."""
    worst = 0.0
    for o, w in zip(occs, wanted):
        try:
            g = _m4(o.transform2)
            worst = max(worst, max(abs(g[r][c] - w[r][c]) for r in range(3) for c in range(4)))
        except Exception:
            return 'unreadable'
    return 'ok' if worst < 1e-3 else 'OFF by {:.4f} cm'.format(worst)


def _placed_urn(native):
    """The library URN a placed piece came from, recorded at insert (0.31.1+); None for pieces
    placed by older versions, which are then treated as before (kept and moved)."""
    a = native.attributes.itemByName(ATTR, URN_ATTR)
    return a.value if a else None


def pieces_match(design, lib, stack, key):
    """False when a placed piece came from a different library file than the stack now uses
    (the stack was edited, e.g. another vise): then it must be rebuilt, not moved."""
    group = _group(design, create=False, key=key)
    if group is None:
        return True
    holder = lib.item(stack.get('fixture')) or {}
    one = lambda part: (stack.get(part) or {}).get('urn')
    want = {'holder': stack.get('fixture'), 'adapter': one('adapter'), 'plate': one('plate'), 'riser': one('riser'),
            'riser_b': one('riser'), 'jaw1': one('jaws'), 'jaw2': one('jaws'),
            'carriage1': holder.get('carriage'), 'carriage2': holder.get('carriage')}
    for native in group.component.occurrences:
        a = native.attributes.itemByName(ATTR, ROLE_ATTR)
        have = _placed_urn(native)
        if a and have and want.get(a.value) and have != want[a.value]:
            trail.step('stack {}: {} is a different file now, rebuilding'.format(key, a.value))
            return False
    return True


def placed_pieces(design, lib, stack, key='op1'):
    """{role: occurrence} of the stack already in the job, when its pieces can simply be moved
    (reposition_stack); None when the stack has to be built again from its library files."""
    group = _group(design, create=False, key=key)
    if group is None:
        return None
    holder = lib.item(stack['fixture'])
    plate = lib.item(stack['plate']['urn']) if stack.get('plate') else None
    riser = lib.item(stack['riser']['urn']) if stack.get('riser') else None
    adapter = lib.item(stack['adapter']['urn']) if stack.get('adapter') else None
    if holder is None or stack.get('plate2'):
        return None                                   # two-vise stacks: rebuild
    occs = {}
    for native in group.component.occurrences:
        a = native.attributes.itemByName(ATTR, ROLE_ATTR)
        if a:
            occs[a.value] = native
    want_roles = {'holder'} | ({'plate'} if plate else set()) | ({'riser'} if riser else set()) \
        | ({'adapter'} if adapter else set())
    if holder['kind'] == nm.VISE:
        want_roles |= {'jaw1', 'jaw2'}
        carriage = lib.item(holder.get('carriage')) if holder.get('carriage') else None
        if carriage is not None:
            want_roles |= {'carriage' + n for n in (('1', '2') if holder.get('centering', True) else ('2',))}
    if set(occs) != want_roles:
        trail.step('stack {}: pieces differ ({} vs {}), rebuilding'.format(key, sorted(occs), sorted(want_roles)))
        return None
    # Same kinds of piece isn't enough: the stack may have been edited to use another vise / plate /
    # jaw. Any piece from a different file means rebuilding (the old stack is retired, not deleted).
    if not pieces_match(design, lib, stack, key):
        return None
    return occs


def reposition_stack(design, lib, stack, stock_w, drop=0.0, key='op1', held=None):
    """Move an already placed stack's pieces to where place_stack would put them for this
    opening, keeping the very same occurrences and bodies (so setups using them stay valid).
    Returns the layout, or None when the placed stack doesn't match (then rebuild instead)."""
    occs = placed_pieces(design, lib, stack, key)
    if occs is None:
        return None
    group = _group(design, create=False, key=key)
    holder = lib.item(stack['fixture'])
    plate = lib.item(stack['plate']['urn']) if stack.get('plate') else None
    jaw = lib.item(stack['jaws']['urn']) if stack.get('jaws') else None
    riser = lib.item(stack['riser']['urn']) if stack.get('riser') else None
    adapter = lib.item(stack['adapter']['urn']) if stack.get('adapter') else None
    px = {r: o.createForAssemblyContext(group) for r, o in occs.items()}
    res = X.layout_stack(stack, frames_of(px['plate']) if plate else None, holder,
                         frames_of(px['holder']), jaw, frames_of(px['jaw1']) if jaw else None,
                         stock_w, drop, frames_of(px['riser']) if riser else None,
                         frames_of(px['carriage2']) if 'carriage2' in px else None,
                         frames_of(px['adapter']) if adapter else None)
    if held is not None:
        res = X.place_held(res, held)
    trail.step('stack {}: moving the placed pieces (no rebuild)'.format(key))
    root = design.rootComponent
    for j in list(root.joints):
        if _belongs(j.name, JOINT, key):
            j.deleteMe()
    for jo in list(root.jointOrigins):
        if _belongs(jo.name, TARGET, key):
            jo.deleteMe()
    for sk in list(root.sketches):
        if _belongs(sk.name, TARGET, key):
            sk.deleteMe()
    if held is None:
        # OP 1: the stock rides in these jaws; its joint was just removed with the others.
        stock = _top_occ(design, STOCK_NAME)
        if stock is not None and 'stock' in res['occ']:
            occs['stock'] = stock
            px['stock'] = stock                       # already a root occurrence
    for role, native in occs.items():
        m = adsk.core.Matrix3D.create()
        m.setWithArray([v for row in res['occ'][role] for v in row])
        occ = px[role]                                # root-context proxy: its transform is in job space
        _unground(occ)
        occ.transform2 = m
        try:
            occ.isGrounded = True
        except Exception:
            pass
    _capture(design)
    roles = list(occs)
    check = _check_moved([px[r] for r in roles], [res['occ'][r] for r in roles])
    trail.step('stack {}: pieces moved; check: {}'.format(key, check))
    if check != 'ok':
        raise RuntimeError('the moved pieces did not stay put ({})'.format(check))
    return res


def _drop_links(design, key):
    """Remove a setup's stack joints and target origins/sketches (op1's include the stock joint)."""
    root = design.rootComponent
    for j in list(root.joints):
        if _belongs(j.name, JOINT, key):
            j.deleteMe()
    for jo in list(root.jointOrigins):
        if _belongs(jo.name, TARGET, key):
            jo.deleteMe()
    for sk in list(root.sketches):
        if _belongs(sk.name, TARGET, key):
            sk.deleteMe()


def retire_stack(design, key):
    """Take a stack out of use WITHOUT deleting its bodies: CAM setups may still point at them
    (Fusion often ignores requests to clear a setup's fixtures), and a setup pointing at deleted
    bodies takes Fusion down. The group is renamed '(old)', hidden and unlinked; it can be
    deleted by hand once the setups use the new stack. Returns True when something was retired."""
    group = _group(design, create=False, key=key)
    done = False
    # Keep every piece exactly where it is: once its joints are gone Fusion would put it back at
    # its file origin, and setups still using it as a fixture would see it there.
    pieces = []
    if group is not None:
        pieces += [n.createForAssemblyContext(group) for n in group.component.occurrences]
    if key == 'op1':
        pieces += [o for o in design.rootComponent.occurrences if o.attributes.itemByName(ATTR, ROLE_ATTR)]
    now = []
    for o in pieces:
        try:
            now.append(_m4(o.transform2))
        except Exception:
            now.append(None)
    _drop_links(design, key)
    for o, m4 in zip(pieces, now):
        if m4 is None:
            continue
        try:
            _unground(o)
            m = adsk.core.Matrix3D.create()
            m.setWithArray([v for row in m4 for v in row])
            o.transform2 = m
            o.isGrounded = True
        except Exception:
            pass
    if pieces:
        _capture(design)
    if group is not None:
        n = 1
        root = design.rootComponent
        taken = {o.attributes.itemByName(ATTR, GROUP_ATTR).value for o in root.occurrences
                 if o.attributes.itemByName(ATTR, GROUP_ATTR)}
        while '{}_old{}'.format(key, n) in taken:
            n += 1
        group.attributes.add(ATTR, GROUP_ATTR, '{}_old{}'.format(key, n))
        try:
            group.component.name = '{} (old {})'.format(GROUP_NAMES[key], n)
        except Exception:
            pass
        try:
            group.isLightBulbOn = False
        except Exception:
            pass
        done = True
    if key == 'op1':
        # Pieces from before the group existed sit at the top level: unmark and hide them.
        for occ in list(design.rootComponent.occurrences):
            a = occ.attributes.itemByName(ATTR, ROLE_ATTR)
            if a:
                a.deleteMe()
                try:
                    occ.isLightBulbOn = False
                except Exception:
                    pass
                done = True
    if done:
        trail.step('stack {}: old stack kept hidden (setups may still use it)'.format(key))
    return done


def unjoint_stock(design):
    """Free the stock from the OP 1 stack and put it back at the origin, so it can be resized in
    place (the same body: setups using it stay valid). The stack places it again afterwards."""
    root = design.rootComponent
    for j in list(root.joints):
        if j.name == _jname('op1', 'stock'):
            j.deleteMe()
    for jo in list(root.jointOrigins):
        if jo.name == _tname('op1', 'stock'):
            jo.deleteMe()
    for sk in list(root.sketches):
        if sk.name == _tname('op1', 'stock'):
            sk.deleteMe()
    stock = _top_occ(design, STOCK_NAME)
    if stock is None:
        return
    _unground(stock)
    stock.transform2 = adsk.core.Matrix3D.create()
    try:
        stock.isGrounded = True
    except Exception:
        pass
    _capture(design)


def jaws_are_copies(design, key):
    """Are this stack's jaws separate copies (each its own component, bodies in a base feature)?
    Only those can be re-cut in place by Soft Jaws."""
    group = _group(design, create=False, key=key)
    if group is None:
        return False
    comps = []
    for native in group.component.occurrences:
        a = native.attributes.itemByName(ATTR, ROLE_ATTR)
        if not (a and a.value.startswith('jaw')):
            continue
        comp = native.component
        comps.append(comp.entityToken)
        bodies = list(comp.bRepBodies)
        in_bf = set()
        for bf in comp.features.baseFeatures:
            try:
                in_bf |= {b.entityToken for b in bf.bodies}
            except Exception:
                pass
        if not bodies or not any(b.entityToken in in_bf for b in bodies):
            return False
    return len(comps) >= 1 and len(set(comps)) == len(comps)
