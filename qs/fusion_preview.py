"""Show in 3D: a stack from the library placed in a new, unsaved design (no part, no stock).
Check fit: the same, built at the smallest and largest jaw opening, with every overlap between
its parts found and reported (fitcheck sorts and words them).
Both run after the dialog closes (a custom event), since opening a document from inside a
command is unreliable."""

import json
import traceback

import adsk.core
import adsk.fusion

from . import names as nm
from . import trail

EVENT_ID = 'QuickStack_ShowStack'
_handlers = []


def queue(stack_id, opening_cm, mode='show', units='mm'):
    """mode 'show' (Show in 3D at opening_cm) or 'fit' (Check fit; opening_cm unused)."""
    try:
        adsk.core.Application.get().fireCustomEvent(EVENT_ID, json.dumps(
            {'stack': stack_id, 'opening_cm': opening_cm, 'mode': mode, 'units': units}))
    except Exception:
        pass


def show(stack_id, opening_cm):
    from .fusion_register import open_library
    from . import fusion_stack
    app = adsk.core.Application.get()
    lib = open_library()
    stack = lib.stacks.get(stack_id)
    if stack is None:
        raise RuntimeError('That stack is no longer in the library.')
    machine = lib.machines.get(stack.get('machine'), {}).get('name', '?')
    trail.start('Show in 3D: {} > {}'.format(machine, stack['name']))
    doc = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
    design = adsk.fusion.Design.cast(app.activeProduct)
    design.designType = adsk.fusion.DesignTypes.ParametricDesignType
    try:
        design.rootComponent.name = 'Stack preview - {} - {}'.format(machine, stack['name'])
    except Exception:
        pass
    res = fusion_stack.place_stack(design, lib, stack, opening_cm, 0.0, preview=True)
    try:
        from .fusion_job import _hide_rigging
        _hide_rigging(design)
    except Exception:
        pass
    try:
        app.activeViewport.fit()
    except Exception:
        pass
    _first_picture(design, lib, stack)
    trail.step('Show in 3D: done')
    return doc, res


def _first_picture(design, lib, stack):
    """A stack with no picture yet gets one, seen from the front-right corner (Orient and Library
    show it). One already there is kept: Library > Picture from this view replaces it."""
    from . import pictures, fusion_pictures
    try:
        if pictures.find(lib.path, stack):
            return
        fusion_pictures.corner_view(design)
        fusion_pictures.take(lib, stack)
    except Exception as ex:
        trail.step('Show in 3D: no picture ({})'.format(ex))


ROLE_LABELS = {'jaw1': 'Jaw 1', 'jaw2': 'Jaw 2', 'carriage1': 'Carrier 1', 'carriage2': 'Carrier 2'}
RED, YELLOW = (220, 40, 40), (235, 190, 30)


def _parts(design):
    """{label: occurrence (root-context proxy)} of the placed stack's pieces."""
    from . import fusion_stack as fs
    group = fs._group(design, create=False)
    out = {}
    if group is None:
        return out
    for native in group.component.occurrences:
        a = native.attributes.itemByName(fs.ATTR, fs.ROLE_ATTR)
        role = a.value if a else native.name
        base = role[:-2] if role.endswith('_b') else role
        label = ROLE_LABELS.get(base) or native.component.name
        if role.endswith('_b'):
            label += ' (vise 2)'
        out[label] = native.createForAssemblyContext(group)
    return out


def _bodies(occ):
    col = adsk.core.ObjectCollection.create()
    for b in occ.bRepBodies:
        if b.isSolid:
            col.add(b)
    return col


def _lump_key(lump):
    bb = lump.boundingBox
    return (round(lump.volume, 4), round(bb.minPoint.x, 3), round(bb.minPoint.y, 3), round(bb.minPoint.z, 3))


def _interference(design, a, b):
    """Interference results between the bodies in collection a + b (or a alone)."""
    col = adsk.core.ObjectCollection.create()
    for c in (a, b):
        for k in range(c.count if c is not None else 0):
            col.add(c.item(k))
    if col.count < 2:
        return []
    inp = design.createInterferenceInput(col)
    inp.areCoincidentFacesIncluded = False          # touching faces are how parts sit: fine
    return list(design.analyzeInterference(inp))


def _overlaps(design):
    """[(part a, part b, [(volume cm3, (dx, dy, dz) cm)], [interference bodies])] between different
    parts of the placed stack. Overlaps inside one part's own file (e.g. a vise's screw in its
    body) aren't the stack's business and are left out."""
    parts = _parts(design)
    bodies = {name: _bodies(o) for name, o in parts.items()}
    inside = set()
    for name, col in bodies.items():
        for r in _interference(design, col, None):
            for lump in r.interferenceBody.lumps:
                inside.add(_lump_key(lump))
    names = sorted(parts)
    out = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            lumps, shapes = [], []
            for r in _interference(design, bodies[a], bodies[b]):
                ib = r.interferenceBody
                for lump in ib.lumps:
                    if _lump_key(lump) in inside:
                        continue
                    bb = lump.boundingBox
                    lumps.append((lump.volume, (bb.maxPoint.x - bb.minPoint.x, bb.maxPoint.y - bb.minPoint.y,
                                                bb.maxPoint.z - bb.minPoint.z)))
                    shapes.append((ib, lump))          # the body keeps its lump alive
            if lumps:
                out.append((a, b, lumps, shapes))
    return out


def _draw(design, overlaps):
    """Show the overlaps: red where a part sits into another, yellow for bolt-like overlaps, with
    the parts see-through so they can be seen."""
    from . import fitcheck as F
    if not overlaps:
        return
    root = design.rootComponent
    for occ in _parts(design).values():
        for b in occ.bRepBodies:
            try:
                b.opacity = 0.35
            except Exception:
                pass
    cg = root.customGraphicsGroups.add()
    tbm = adsk.fusion.TemporaryBRepManager.get()
    for a, b, lumps, shapes in overlaps:
        # Each lump in its own colour: one overlap body can hold both a bolt in its hole and a
        # real clash between the same two parts. Fusion can't copy a lump, so draw its faces.
        for (vol, size), (_, lump) in zip(lumps, shapes):
            rgb = RED if F.classify(size, vol)[0] in F.ERRORS else YELLOW
            colour = adsk.fusion.CustomGraphicsSolidColorEffect.create(adsk.core.Color.create(*rgb, 255))
            for shell in lump.shells:
                for face in shell.faces:
                    try:
                        cg.addBRepBody(tbm.copy(face)).color = colour
                    except Exception:
                        pass


def check_fit(stack_id, units='mm', tell=True):
    """Build the stack at its smallest and largest jaw opening (one opening when the vise has no
    clamping range), find every overlap between its parts, leave the view at the worst opening
    with the overlaps drawn, and say what was found (tell=False: just return it).
    Returns (title, text, number of rig errors)."""
    from .fusion_register import open_library
    from . import fitcheck as F
    lib = open_library()
    stack = lib.stacks.get(stack_id)
    if stack is None:
        raise RuntimeError('That stack is no longer in the library.')
    r = lib.clamp_range(stack)
    if r:
        openings = [(r[0], 'the smallest opening, ' + F.length(r[0], units)),
                    (r[1], 'the largest opening, ' + F.length(r[1], units))]
    else:
        w = 2 * 2.54
        openings = [(w, F.length(w, units) + ' (the vise has no clamping range in Register, so '
                        'only this opening was checked)')]
    holder = lib.item(stack['fixture']) or {}
    if holder.get('kind') != nm.VISE:
        openings = openings[:1]                     # a fixture's parts don't move
    # Largest first, so the usual end state (no problem: show the smallest) needs no rebuild.
    order = list(range(len(openings)))[::-1]
    doc, _ = show(stack_id, openings[order[0]][0])
    design = adsk.fusion.Design.cast(adsk.core.Application.get().activeProduct)
    checks, raw = [None] * len(openings), [None] * len(openings)
    for n, k in enumerate(order):
        w, label = openings[k]
        if n:
            _rebuild(design, lib, stack, w)
        trail.step('Check fit: {}'.format(label))
        raw[k] = _overlaps(design)
        checks[k] = (label, F.findings([(a, b, lumps) for a, b, lumps, _ in raw[k]]))
    # Leave the view at the first opening with a problem (else the smallest), overlaps drawn.
    worst = next((k for k, (_, fs) in enumerate(checks) if any(f[0] in F.ERRORS for f in fs)), 0)
    if worst != order[-1]:
        _rebuild(design, lib, stack, openings[worst][0])
        raw[worst] = _overlaps(design)
    _draw(design, raw[worst])
    try:
        adsk.core.Application.get().activeViewport.fit()
    except Exception:
        pass
    title, text, errors = F.report(stack['name'], checks, units, shown=openings[worst][1])
    trail.step('Check fit: done')
    if tell:
        adsk.core.Application.get().userInterface.messageBox(text, title)
    return title, text, errors


def _rebuild(design, lib, stack, opening_cm):
    """The stack again at another opening, in the same check design."""
    from . import fusion_stack
    for jo in list(design.rootComponent.jointOrigins):
        if jo.name == 'Stock bottom center':
            jo.deleteMe()
    fusion_stack.place_stack(design, lib, stack, opening_cm, 0.0, preview=True)
    try:
        from .fusion_job import _hide_rigging
        _hide_rigging(design)
    except Exception:
        pass


def _wait_idle(tries=300):
    """Let the command that queued this finish closing first. Opening a document while it is
    still winding down leaves the old document stuck mid-command (its tab can't be clicked)."""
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


class _Show(adsk.core.CustomEventHandler):
    def notify(self, args):
        ui = adsk.core.Application.get().userInterface
        try:
            _wait_idle()
            data = json.loads(args.additionalInfo)
            if data.get('mode') == 'fit':
                check_fit(data['stack'], data.get('units') or 'mm')
            else:
                show(data['stack'], data['opening_cm'])
        except Exception as ex:
            from . import __version__
            ui.messageBox('Show in 3D / Check fit failed:\n{}\n\nQuickStack {}, last step: {}'.format(
                ex if isinstance(ex, RuntimeError) else traceback.format_exc(), __version__, trail.LAST[0]),
                'QuickStack')


def start():
    app = adsk.core.Application.get()
    try:
        app.unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    ev = app.registerCustomEvent(EVENT_ID)
    h = _Show()
    ev.add(h)
    _handlers.append(h)


def stop():
    try:
        adsk.core.Application.get().unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    _handlers.clear()
