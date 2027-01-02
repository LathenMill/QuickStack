"""Soft Jaws: cut OP 2's soft jaw blanks to hold the part.

Zero-clearance pocket from the part's sections through the grip depth at the one level it sits on,
clearance around and under its other levels (softjaw.one_level), a relief at every sharp
corner of the part that pushes into the jaw, sized for the relief end mill. The jaws are made
local to the job first (the library blanks are never touched).
"""

import json


def _L(design, cm):
    """A length in the document's units, e.g. 0.2 in."""
    try:
        um = design.unitsManager
        txt = um.formatInternalValue(cm, um.defaultLengthUnits, True)
        num, unit = txt.split(' ', 1)
        return '{} {}'.format('{:.4f}'.format(float(num)).rstrip('0').rstrip('.'), unit)
    except Exception:
        return '{:.4f} cm'.format(cm)
import math
import os
import traceback

import adsk.core
import adsk.fusion

from . import names as nm
from . import ops as qo
from . import softjaw as SJ
from . import trail
from . import jaw_choice as jc
from .library import Library, softjaw_on_op1, softjaw_zero, with_shift, saved_shift
from .fusion_register import library_path, open_library, active_design, _fit_rows

CMD_ID = 'QuickStack_SoftJaws'
ATTR = 'QuickStack'
SK_PREFIX = 'QS softjaw '
TOUCH_ATTR = 'softjaw_touch'     # design attribute: what the last message said about touching off the jaws
REST_FLOOR = 'On the pocket floor'
REST_PARALLELS = 'On parallels (jaws grip the sides only)'
INFO_CHARS = 44         # characters that fit on a row of the dialog's full-width text (a little under)
AUTO_LEVEL = 'Automatic'
# The level the part sits on, and its others: (appearance in the job, Fusion's own one it's made from, colour)
FUSION_APPEARANCES = 'BA5EE55E-9982-449B-9D66-9F036540E140'
SITS_LOOK = ('QuickStack level the part sits on', 'Prism-118', (40, 200, 80))        # Plastic - Matte (Green)
OTHER_LOOK = ('QuickStack other levels', 'Prism-115', (50, 130, 255))               # Plastic - Matte (Blue)
_handlers = []


def _ui():
    return adsk.core.Application.get().userInterface


def _job(design):
    a = design.attributes.itemByName(ATTR, 'job')
    try:
        return json.loads(a.value) if a else {}
    except ValueError:
        return {}


def _widths(design):
    """{setup key: jaw opening (cm)} where Orient or Soft Jaws last put each later stack."""
    try:
        return json.loads(design.attributes.itemByName(ATTR, 'extra_widths').value)
    except Exception:
        return {}


def _part_bodies(design):
    root = design.rootComponent
    part = next((o for o in root.occurrences if o.component.name == 'Part'), None)
    if part is None:
        return []
    out = list(part.bRepBodies)
    stack = list(part.childOccurrences)
    while stack:
        o = stack.pop()
        out.extend(o.bRepBodies)
        stack.extend(o.childOccurrences)
    return [b for b in out if b.isSolid]


def _z_range(bodies):
    """World Z extent of the part, tight (oriented box along world axes), box as a fallback."""
    lo, hi = None, None
    mm = adsk.core.Application.get().measureManager
    for b in bodies:
        try:
            obb = mm.getOrientedBoundingBox(b, adsk.core.Vector3D.create(1, 0, 0),
                                            adsk.core.Vector3D.create(0, 1, 0))
            c, h = obb.centerPoint.z, obb.height / 2.0
            blo, bhi = c - h, c + h
        except Exception:
            bb = b.boundingBox
            blo, bhi = bb.minPoint.z, bb.maxPoint.z
        lo = blo if lo is None else min(lo, blo)
        hi = bhi if hi is None else max(hi, bhi)
    return lo, hi


def _section_into(sk, body, z):
    """Slice a temporary copy of body at world Z and draw the section's edges into sk."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    tb = tbm.copy(body)
    plane = adsk.core.Plane.create(adsk.core.Point3D.create(0, 0, z), adsk.core.Vector3D.create(0, 0, 1))
    wire = tbm.planeIntersection(tb, plane)
    return [] if wire is None else _draw(sk, [e.geometry for e in wire.edges])


def _draw(sk, curves):
    """Draw world-space curves into the sketch. Returns the sketch curves."""
    to_sk = sk.transform.copy()
    to_sk.invert()                                         # world -> sketch space
    out = []
    lines = sk.sketchCurves.sketchLines
    for c in curves:
        g = c.copy()
        g.transformBy(to_sk)
        kind = g.objectType.split('::')[-1]
        if kind == 'Line3D':
            out.append(lines.addByTwoPoints(g.startPoint, g.endPoint))
        elif kind == 'Circle3D':
            out.append(sk.sketchCurves.sketchCircles.addByCenterRadius(g.center, g.radius))
        elif kind == 'Arc3D':
            ok, p0, p1 = g.evaluator.getParameterExtents()
            ok, mid = g.evaluator.getPointAtParameter((p0 + p1) / 2.0)
            out.append(sk.sketchCurves.sketchArcs.addByThreePoints(g.startPoint, mid, g.endPoint))
        else:
            nurbs = g if kind == 'NurbsCurve3D' else g.asNurbsCurve
            out.append(sk.sketchCurves.sketchFixedSplines.addByNurbsCurve(nurbs))
    return out


def _copies(bodies):
    """Temporary copies of the bodies, in the job's coordinates."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    return [tbm.copy(b) for b in bodies]


def _change_heights(copies):
    """World Z of everywhere the part's shape can change: its corners, and the middle of curved
    faces that are widest there (a cylinder on its side, a ball, a ring)."""
    S = adsk.core.SurfaceTypes
    zs = set()
    for b in copies:
        zs.update(round(v.geometry.z, 5) for v in b.vertices)
        for f in b.faces:
            g = f.geometry
            if g.surfaceType in (S.SphereSurfaceType, S.TorusSurfaceType) or (
                    g.surfaceType == S.CylinderSurfaceType and abs(g.axis.z) < 0.999):
                zs.add(round(g.origin.z, 5))
    return sorted(zs)


def _exposed(face, copies, heights, s):
    """The share of a flat face with no part deeper into the jaws (s) below it. What the part covers
    is cut away under the face, so it can't rest there."""
    z = face.pointOnFace.z
    ends = [z] + sorted((h for h in heights if s * (h - z) > 1e-3), key=lambda h: s * h)
    mids = [(p + q) / 2.0 for p, q in zip(ends, ends[1:])]
    if not mids:
        return 1.0
    ev, box, n = face.evaluator, face.evaluator.parametricRange(), 12
    pts = []
    for i in range(n):
        for j in range(n):
            q = adsk.core.Point2D.create(box.minPoint.x + (box.maxPoint.x - box.minPoint.x) * (i + 0.5) / n,
                                         box.minPoint.y + (box.maxPoint.y - box.minPoint.y) * (j + 0.5) / n)
            if ev.isParameterOnFace(q):
                pts.append(ev.getPointAtParameter(q)[1])
    pts = pts or [face.pointOnFace]
    within = adsk.fusion.PointContainment.PointInsidePointContainment
    covered = sum(1 for p in pts if any(
        b.pointContainment(adsk.core.Point3D.create(p.x, p.y, m)) == within for m in mids for b in copies))
    return 1.0 - covered / float(len(pts))


def _main_face(bodies, s):
    """Finds the part's main resting face for OP 2: the flat face with the most area that points into the jaws
    (s = +1 for world +Z, -1 for -Z) and isn't above a deeper piece of the part. Returns a function: its world Z
    among the faces deeper than jaw_top (None: among all of them), or None if there is no such face."""
    copies = _copies(bodies)
    faces = []
    for b in copies:
        for f in b.faces:
            if f.geometry.surfaceType != adsk.core.SurfaceTypes.PlaneSurfaceType:
                continue
            ok, n = f.evaluator.getNormalAtPoint(f.pointOnFace)
            if n.z * s >= 0.999:
                faces.append(f)
    heights = _change_heights(copies)
    shares = {}                                       # slow to find, and the same at every depth

    def exposed(k):
        if k not in shares:
            shares[k] = _exposed(faces[k], copies, heights, s)
        return shares[k]

    def find(jaw_top=None):
        at = [k for k, f in enumerate(faces) if jaw_top is None or s * (f.pointOnFace.z - jaw_top) > 1e-4]
        return SJ.resting_face([(faces[k].area, faces[k].pointOnFace.z) for k in at], lambda i: exposed(at[i]))
    return find


def _width_across(design, held):
    """The part's size across the OP 2 jaws (the hold's Y), or None without a part."""
    x, y = ([held[r][c] for r in range(3)] for c in (0, 1))
    mm = adsk.core.Application.get().measureManager
    ends = []
    for b in _part_bodies(design):
        try:
            box = mm.getOrientedBoundingBox(b, adsk.core.Vector3D.create(*y), adsk.core.Vector3D.create(*x))
            c, half = box.centerPoint, box.length / 2.0
        except Exception:                             # as _z_range: the plain box instead
            lo, hi = b.boundingBox.minPoint, b.boundingBox.maxPoint
            c = adsk.core.Point3D.create((lo.x + hi.x) / 2.0, (lo.y + hi.y) / 2.0, (lo.z + hi.z) / 2.0)
            half = (abs(y[0]) * (hi.x - lo.x) + abs(y[1]) * (hi.y - lo.y) + abs(y[2]) * (hi.z - lo.z)) / 2.0
        mid = c.x * y[0] + c.y * y[1] + c.z * y[2]
        ends += [mid - half, mid + half]
    return max(ends) - min(ends) if ends else None


def _measured_held(design, held):
    """The recorded OP 2 hold, moved onto the part where it really is: centred on its outline
    and at its lowest point in OP 2, which the depth is measured to. Orientation stays as recorded."""
    bodies = _part_bodies(design)
    if not bodies:
        return held
    xs, ys = [], []
    for b in bodies:
        bb = b.boundingBox
        xs += [bb.minPoint.x, bb.maxPoint.x]
        ys += [bb.minPoint.y, bb.maxPoint.y]
    out = [list(row) for row in held]
    out[0][3] = (min(xs) + max(xs)) / 2.0
    out[1][3] = (min(ys) + max(ys)) / 2.0
    out[2][3] = _z_range(bodies)[1]
    return out


# ------------------------------------------------------------------ sketch geometry

def _segments(curves):
    """(start, end, t_start, t_end) in 2D for each curve (sketch curve, edge or plain geometry), plus sample points."""
    segs, samples = [], []
    for c in curves:
        try:
            g = c if isinstance(c, adsk.core.Curve3D) else c.geometry
            ev = g.evaluator
            ok, p0, p1 = ev.getParameterExtents()
            ok, a = ev.getPointAtParameter(p0)
            ok, b = ev.getPointAtParameter(p1)
            ok, ta = ev.getFirstDerivative(p0)
            ok, tb = ev.getFirstDerivative(p1)
            # Curves need close points: outlines are compared with each other (SJ.covers).
            n = 8 if g.objectType.endswith('Line3D') else 48
            ok, qs = ev.getPointsAtParameters([p0 + (p1 - p0) * k / float(n) for k in range(n + 1)])
            pts = [(q.x, q.y) for q in qs]
        except Exception:
            continue
        segs.append(((a.x, a.y), (b.x, b.y), (ta.x, ta.y), (tb.x, tb.y), pts))
    return segs


def _loops(segs):
    """Group segments into closed loops: [(chained segments, polygon points)]."""
    pool = list(segs)
    loops = []
    while pool:
        first = pool.pop(0)
        group = [first]
        changed = True
        while changed:
            changed = False
            ends = [g[0] for g in group] + [g[1] for g in group]
            for k, sg in enumerate(pool):
                if any(math.hypot(sg[0][0] - e[0], sg[0][1] - e[1]) < SJ.TOL or
                       math.hypot(sg[1][0] - e[0], sg[1][1] - e[1]) < SJ.TOL for e in ends):
                    group.append(pool.pop(k))
                    changed = True
                    break
        if len(group) == 1 and math.hypot(group[0][0][0] - group[0][1][0],
                                          group[0][0][1] - group[0][1][1]) < SJ.TOL:
            loops.append(([g[:4] for g in group], group[0][4]))     # full circle / closed spline
            continue
        try:
            # Points in the order the outline runs (not sorted around the centre, which scrambles
            # L / U / notched shapes and broke the inside tests).
            chained, poly = SJ.chain_points(group)
        except ValueError:
            continue
        loops.append((chained, poly))
    return loops


_inside = SJ.inside


def _outer(polys):
    """Indexes of the loops not inside any other loop (the pocket follows those; holes are filled)."""
    return [i for i, poly in enumerate(polys)
            if not any(j != i and _inside(poly[0], polys[j]) for j in range(len(polys)))]


def _slice(copies, z):
    """Each body's cut at world Z, as wires. Fusion raises an error for a body the plane misses: left out."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    plane = adsk.core.Plane.create(adsk.core.Point3D.create(0, 0, z), adsk.core.Vector3D.create(0, 0, 1))
    cuts = [tbm.planeIntersection(b, plane) for b in copies if b.boundingBox.minPoint.z < z < b.boundingBox.maxPoint.z]
    return [c for c in cuts if c is not None]


def _outlines(copies, z):
    """The part's outer outlines at world Z, as point lists. Nothing is drawn in the job."""
    edges = [e for cut in _slice(copies, z) for e in cut.edges]
    polys = [poly for _, poly in _loops(_segments(edges))]
    return [polys[i] for i in _outer(polys)]


# ------------------------------------------------------------------ levels with clearance

def _sheet(tbm, curves, grow=0.0):
    """A flat sheet body inside a closed loop of curves, made `grow` bigger all round. Corners stay sharp."""
    wire = tbm.createWireFromCurves(curves, False)[0]
    if grow <= 0:
        return tbm.createFaceFromPlanarWires([wire])
    up, sharp = adsk.core.Vector3D.create(0, 0, 1), adsk.fusion.OffsetCornerTypes.ExtendedOffsetCornerType
    best, size = None, 0.0
    for d in (grow, -grow):                               # which way is out depends on how the loop runs
        for w in wire.wires.item(0).offsetPlanarWire(up, d, sharp).wires:
            # More than one when a notch closes up: the outside one is the biggest.
            f = tbm.createFaceFromPlanarWires([tbm.createWireFromCurves([e.geometry for e in w.edges], False)[0]])
            a = sum(x.area for x in f.faces)
            if a > size:
                best, size = f, a
    return best


def _join(tbm, sheets, how=None):
    """The sheets as one (or `how` instead of a union). None when there's nothing left."""
    out = None
    for s in sheets:
        if s is None:
            continue
        if out is None:
            out = tbm.copy(s)
        elif not tbm.booleanOperation(out, s, adsk.fusion.BooleanTypes.UnionBooleanType if how is None else how):
            raise RuntimeError('Fusion could not combine two outlines.')
        if out.faces.count == 0:
            return None
    return out


def _outer_edges(sheet):
    """The curves around each face of a sheet, holes left out: one list for each face."""
    return [[e.geometry for e in next(lp for lp in f.loops if lp.isOuter).edges] for f in sheet.faces]


def _level_sheet(tbm, copies, z, flat_z):
    """The part's outer outlines at world Z as a sheet, moved to flat_z. Holes are filled."""
    loops = []
    for cut in _slice(copies, z):
        for w in cut.wires:
            curves = [e.geometry for e in w.edges]
            loops.append((curves, _loops(_segments(w.edges))[0][1]))
    move = adsk.core.Matrix3D.create()
    move.translation = adsk.core.Vector3D.create(0, 0, flat_z - z)
    sheets = []
    for i in _outer([poly for _, poly in loops]):
        s = _sheet(tbm, loops[i][0])
        tbm.transform(s, move)
        sheets.append(s)
    return _join(tbm, sheets)


def _with_clearance(tbm, level, sits, clear):
    """The curves to cut for a level the part doesn't sit on: its outline, `clear` bigger all round, except
    where that would cut into the wall the part locates on. level, sits: sheets at the same height."""
    kinds = adsk.fusion.BooleanTypes
    grown = _join(tbm, [_sheet(tbm, c, clear) for c in _outer_edges(level)])
    parts = [level, _join(tbm, [grown, sits], kinds.IntersectionBooleanType)]
    beyond = _join(tbm, [level, sits], kinds.DifferenceBooleanType)   # what sticks out past the sitting level
    for f, curves in zip(beyond.faces, _outer_edges(beyond)) if beyond else ():
        if f.area > SJ.FIT * sum(e.length for e in f.edges):          # not a sliver of two walls in line
            parts.append(_sheet(tbm, curves, clear))
    return _outer_edges(_join(tbm, parts))


def _reach(jaw_list, held):
    """How far outlines go into the jaw they reach least, as a function of them. None if the jaws can't be told apart."""
    y = (held[0][1], held[1][1])
    big = max(b.volume for b in jaw_list)
    spans = []
    for b in jaw_list:
        if b.volume < big / 4.0:
            continue                                      # a screw or a pin in the jaw file
        lo, hi = b.boundingBox.minPoint, b.boundingBox.maxPoint
        at = [px * y[0] + py * y[1] for px in (lo.x, hi.x) for py in (lo.y, hi.y)]
        spans.append((min(at), max(at)))
    gap = SJ.jaw_gap(spans)
    return None if gap is None else lambda polys: SJ.reach_into(polys, y, gap)


def _all_loops(curves, deep):
    """_loops, but an error when any of the curves was left out: what can't be read can't be measured."""
    curves = list(curves)
    loops = _loops(_segments(curves))
    closed = all(math.hypot(c[0][0][0] - c[-1][1][0], c[0][0][1] - c[-1][1][1]) < SJ.TOL for c, _ in loops)
    if not loops or not closed or sum(len(chained) for chained, _ in loops) != len(curves):
        raise ValueError('the part\'s outline {:.2f} mm deep could not be read'.format(deep * 10.0))
    return loops


def _pocket(copies, plan, jaw_top, through, tool_d, style, corner_cl, radial):
    """The pocket cut_jaws would cut for this plan, as softjaw.Pieces. Nothing is drawn in the job. through: how deep
    a section is cut on parallels."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    sheet_of = lambda d: _level_sheet(tbm, copies, jaw_top + d, 0.0)
    reliefs_of = lambda loops: [x for lp, _ in loops for x in SJ.corner_reliefs(lp, tool_d, style, corner_cl)]
    sits_on, out = None, []
    for d, floor, sits in plan:
        wider = None
        if not sits and radial > 0:
            try:
                if sits_on is None:
                    sits_on = _join(tbm, [sheet_of(e) for e, _, s in plan if s])
                level = sheet_of(d)
                wider, own = _with_clearance(tbm, level, sits_on, radial), _outer_edges(level)
            except Exception:                         # cut_jaws cuts it to size then, and says so
                from . import fusion_setup
                fusion_setup.clear_api_error()
                wider = None
        if wider:
            loops = [lp for c in wider for lp in _all_loops(c, d)]
            part = reliefs_of([lp for c in own for lp in _all_loops(c, d)])
            found = SJ.part_corners_only(reliefs_of(loops), part, radial)
        else:
            loops = _all_loops([e for cut in _slice(copies, jaw_top + d) for e in cut.edges], d)
            loops = [loops[i] for i in _outer([poly for _, poly in loops])]
            found = reliefs_of(loops)
        out += [SJ.Piece(poly, [], floor or through) for _, poly in loops]
        out[-1] = out[-1]._replace(circles=[(c, r) for c, r, _ in found])
    return out


def _edge_points(body):
    """Points all along a body's edges, in the job's coordinates."""
    out = []
    for e in body.edges:
        ev = e.evaluator
        ok, a, b = ev.getParameterExtents()
        # The ends as Fusion gave them: one that rounds past its end is refused.
        ok, pts = ev.getPointsAtParameters([a] + [a + (b - a) * k / 24.0 for k in range(1, 24)] + [b])
        out += [(p.x, p.y, p.z) for p in pts]
    return out


def _in_the_way(group):
    """What the pocket mustn't touch in the OP 2 stack: [(name, body)]. Everything that shows but the jaws themselves."""
    from . import fusion_setup
    jaws, rest = fusion_setup._jaws_and_rest(group)
    return ([('a bolt or pin in the soft jaws', b) for b in fusion_setup._jaw_bodies(jaws)[1]] +
            [(o.component.name, b) for o in rest for b in fusion_setup._bodies(o) if b.isVisible])


def _hits(tbm, cutters, things, sgn, jaw_top, jaw_end):
    """[(name, how far below the jaw top)] of the things the cutters run into. jaw_end: world Z the cut really stops
    at, when the cutters go on past it (right through, for parallels), else None."""
    P, V = adsk.core.Point3D.create, adsk.core.Vector3D.create
    both = adsk.fusion.BooleanTypes.IntersectionBooleanType
    out = []
    for c in cutters:
        c = tbm.copy(c)
        if jaw_end is not None:
            lo, hi = c.boundingBox.minPoint, c.boundingBox.maxPoint
            tbm.booleanOperation(c, tbm.createBox(adsk.core.OrientedBoundingBox3D.create(
                P((lo.x + hi.x) / 2.0, (lo.y + hi.y) / 2.0, (jaw_top + jaw_end) / 2.0), V(1, 0, 0), V(0, 1, 0),
                hi.x - lo.x + 1.0, hi.y - lo.y + 1.0, abs(jaw_end - jaw_top))), both)
        for name, body in things:
            if not c.boundingBox.intersects(body.boundingBox):
                continue
            shared = tbm.copy(c)
            if not tbm.booleanOperation(shared, tbm.copy(body), both):
                raise RuntimeError('could not compare the pocket with {}'.format(name))
            if shared.faces.count and shared.volume > 1e-4:     # more than touching
                box = shared.boundingBox
                out.append((name, max(0.0, sgn * ((box.minPoint.z if sgn > 0 else box.maxPoint.z) - jaw_top))))
    return out


# ------------------------------------------------------------------ the cut

RELIEF_TIP = ('End mill size: a circle the size of the relief end mill at each sharp corner.\n'
              'Drilled, sized to the corner: a hole just big enough that the end mill never runs into the corner. At a '
              'square corner it\'s smaller, so more of the wall is left to hold the part. Drill the holes first.')


def cut_jaws(design, jaw_bodies, held, depth, rest, tool_d, fillet_r=0.0254, corner_cl=0.0254,
             blank=None, relief_style=SJ.RELIEF_MILL, radial=SJ.LEVEL_CLEAR,
             axial=SJ.LEVEL_CLEAR, pick=None, things=()):
    """Cut the pocket into the jaw bodies. radial, axial: room around and under the levels the part doesn't sit on.
    things: what the pocket mustn't run into (_in_the_way).
    pick: the level it does sit on (softjaw.Level.below), None for automatic. Returns (reliefs made, notes)."""
    root = design.rootComponent
    notes = []
    for sk in list(root.sketches):
        if sk.name.startswith(SK_PREFIX):
            sk.deleteMe()
    for pl in list(root.constructionPlanes):
        if pl.name.startswith(SK_PREFIX):
            pl.deleteMe()

    bodies = _part_bodies(design)
    if not bodies:
        raise RuntimeError('No Part component found in this job.')
    jaw_list = [jaw_bodies.item(j) for j in range(jaw_bodies.count)]
    pz_lo, pz_hi = _z_range(bodies)
    jz_lo, jz_hi = _z_range(jaw_list)
    # The pocket is wherever the part is inside the jaws: the overlap of their heights. Measured,
    # so it doesn't matter which way up the OP 2 stack sits in the design.
    band_lo, band_hi = max(pz_lo, jz_lo), min(pz_hi, jz_hi)
    if band_hi - band_lo < 1e-4:
        raise RuntimeError('The part does not reach into the jaws (part Z {} to {}, jaws Z {} to {}). '
                           'Check the depth.'.format(*[_L(design, v) for v in (pz_lo, pz_hi, jz_lo, jz_hi)]))
    # Which way is "into the jaws" (OP 2 down) in the job: toward the side the jaws extend to.
    sgn = 1 if (jz_hi - pz_hi) >= (pz_lo - jz_lo) else -1
    jaw_top = jz_lo if sgn > 0 else jz_hi             # jaw face the part enters through
    tip = pz_hi if sgn > 0 else pz_lo                  # deepest point of the part (boss tip)
    z_main = _main_face(bodies, sgn)(jaw_top)         # the biggest one that's in the jaws
    if z_main is None:
        z_main = tip
    d_main, d_tip = sgn * (z_main - jaw_top), sgn * (tip - jaw_top)
    try:
        copies = _copies(bodies)
        plan, sit, looked = SJ.plan_cuts(
            lambda d: _outlines(copies, jaw_top + sgn * d), d_main, d_tip,
            [sgn * (z - jaw_top) for z in _change_heights(copies)], axial, rest == REST_FLOOR, _reach(jaw_list, held), pick)
    except ValueError as ex:
        raise RuntimeError(str(ex))
    if sit is not None:
        _, d_sits, reach, biggest, missing, wall = sit
    trail.step('soft jaws: part looked at in {} heights, cutting the outline at {} deep'.format(
        looked, ', '.join('{:.4f}{}'.format(d, '' if sits else ' (+{:.4f})'.format(radial)) for d, _, sits in plan)))
    others = any(not sits for _, _, sits in plan)
    if rest != REST_FLOOR:
        notes_band = 'Pocket cut right through: the part sits on parallels.'
    else:
        notes_band = 'The part sits {} deep and locates on the walls there (green).'.format(_L(design, d_sits))
        if others:
            notes_band += ' Its other levels (blue) have {} clearance around them and {} under them.'.format(
                _L(design, radial) if radial > 0 else 'no', _L(design, axial) if axial > 0 else 'none')
        if missing:
            notes.append('⚠ The level you picked before isn\'t in the jaws any more, so the part sits on the automatic '
                         'one. To use another, pick it in Part sits and locates on.')
        if reach is not None and reach <= 0:
            notes.append('⚠ The level the part sits on doesn\'t reach over both jaws at this gap, so they can\'t hold it. '
                         'Use a smaller jaw gap, or pick another level.')
        elif pick is not None and not missing:
            if others and wall < SJ.MIN_WALL - 1e-6:
                notes.append('⚠ The level you picked has a wall only {} tall, and that is all the jaws hold.'.format(
                    _L(design, wall)))
        elif not biggest:
            notes.append('⚠ The biggest flat face in the jaws doesn\'t reach far enough over both of them, or a deeper level '
                         'is in its way, so the part sits on another level. Check that it can hold the part.')
    small_r = SJ.relief_radius(tool_d)               # the smallest relief cut
    reliefs_made = 0
    cutters = []
    cutter_sits = []                 # for each cutter: does it cut the level the part sits on?
    cusps = []
    for coll in (root.features.combineFeatures, root.features.extrudeFeatures):   # a previous run
        for f in [coll.item(i) for i in range(coll.count)]:
            if f.name.startswith(SK_PREFIX):
                try:
                    f.deleteMe()
                except Exception:
                    pass
    vol_before = _volume(jaw_list)
    tbm = adsk.fusion.TemporaryBRepManager.get()
    sheet_of = lambda d: _level_sheet(tbm, copies, jaw_top + sgn * d, 0.0)
    sits_on = None                   # the sitting level's outlines as one sheet, made when another level needs it
    seen = set()                     # (outline signature, floor) of slices already cut
    for k, (d_sec, d_floor, sits) in enumerate(plan):
        zs = jaw_top + sgn * d_sec
        wider = None                 # the outline with clearance, for a level the part doesn't sit on
        if not sits and radial > 0:
            try:
                if sits_on is None:
                    sits_on = _join(tbm, [sheet_of(d) for d, _, s in plan if s])
                level = sheet_of(d_sec)
                wider, own = _with_clearance(tbm, level, sits_on, radial), _outer_edges(level)
            except Exception as ex:
                from . import fusion_setup
                fusion_setup.clear_api_error()
                trail.step('soft jaws: no clearance at {:.4f} ({})'.format(d_sec, ex))
                notes.append('⚠ No clearance around the part\'s level {} deep: Fusion could not widen its outline, so '
                             'it was cut to size there. Widen that wall by hand.'.format(_L(design, d_sec)))
        pin = root.constructionPlanes.createInput()
        pin.setByOffset(root.xYConstructionPlane, adsk.core.ValueInput.createByReal(zs))
        plane = root.constructionPlanes.add(pin)
        plane.name = SK_PREFIX + 'plane {}'.format(k + 1)
        plane.isLightBulbOn = False
        sk = root.sketches.add(plane)
        sk.name = SK_PREFIX + 'section {}'.format(k + 1)
        curves = []
        if wider:
            down = adsk.core.Matrix3D.create()
            down.translation = adsk.core.Vector3D.create(0, 0, zs)
            for c in (c for loop in wider for c in loop):
                c.transformBy(down)
                curves += _draw(sk, [c])
        for b in bodies if not wider else ():
            try:
                ents = sk.projectCutEdges(b)
                curves.extend(ents.item(i) for i in range(ents.count))
            except Exception:
                pass
        if not curves:
            # projectCutEdges finds nothing for bodies in other components (a STEP sub-assembly
            # inside Part): slice temporary copies instead and draw the section ourselves.
            for b in bodies:
                try:
                    curves.extend(_section_into(sk, b, zs))
                except Exception as ex:
                    notes.append('Section {}: {}'.format(k + 1, ex))
        if not curves:
            notes.append('Section {} at Z {} found no part outline; the part spans Z {} to {}.'.format(
                k + 1, _L(design, zs), _L(design, pz_lo), _L(design, pz_hi)))
            sk.deleteMe()
            continue
        loops = _loops(_segments(curves))
        polys = [poly for _, poly in loops]
        outer = _outer(polys)
        holes = [i for i in range(len(polys)) if i not in outer]
        circles = []
        found = [x for i in outer for x in SJ.corner_reliefs(loops[i][0], tool_d, relief_style, corner_cl)]
        if wider:
            to_sk = sk.transform.copy()
            to_sk.invert()
            for c in (c for loop in own for c in loop):
                c.transformBy(to_sk)
            part = [x for loop in own for lp, _ in _loops(_segments(loop))
                    for x in SJ.corner_reliefs(lp, tool_d, relief_style, corner_cl)]
            found = SJ.part_corners_only(found, part, radial)
        for c, r, cps in found:
            sk.sketchCurves.sketchCircles.addByCenterRadius(adsk.core.Point3D.create(c[0], c[1], 0), r)
            circles.append((c, r))
            small_r = min(small_r, r)
            for q in cps:                                 # where the bone breaks through: fillet later
                w = sk.sketchToModelSpace(adsk.core.Point3D.create(q[0], q[1], 0))
                cusps.append((w.x, w.y))
        reliefs_made += len(circles)

        cut = adsk.core.ObjectCollection.create()
        for pi in range(sk.profiles.count):
            prof = sk.profiles.item(pi)
            try:
                cen = prof.areaProperties().centroid
                pt = (cen.x, cen.y)
            except Exception:
                continue
            # Holes in the part are filled, not left standing as bosses in the jaw.
            in_part = any(_inside(pt, polys[i]) for i in outer)
            in_relief = any(math.hypot(pt[0] - c[0], pt[1] - c[1]) < r for c, r in circles)
            if in_part or in_relief:
                cut.add(prof)
        if cut.count == 0:
            notes.append('Section {}: nothing to cut.'.format(k + 1))
            continue
        # A straight-walled part gives the same outline at every section; cutting it again only
        # stacks identical faces on top of each other, which leaves the jaw geometry fragile.
        sig = []
        for ci in range(cut.count):
            try:
                ap = cut.item(ci).areaProperties()
                sig.append((round(ap.area, 5), round(ap.centroid.x, 4), round(ap.centroid.y, 4)))
            except Exception:
                sig.append(None)
        sig = (tuple(sorted(sig, key=str)), round(d_floor, 5))
        if sig in seen:
            trail.step('soft jaws: section {} same as one already cut, skipped'.format(k + 1))
            sk.isVisible = False
            continue
        seen.add(sig)
        # The pocket as a solid cutter through the band (new body), cut from the jaws by Combine.
        ext_in = root.features.extrudeFeatures.createInput(cut, adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
        if rest == REST_FLOOR:
            depth_k = d_floor
        else:
            # Parallels: from the jaw top right through the jaws.
            depth_k = (jz_hi - jz_lo) + 1.0
        # From the jaw top, depth_k into the jaws, whichever way that is in the job.
        z_start = jaw_top if sgn > 0 else jaw_top - depth_k
        ext_in.startExtent = adsk.fusion.OffsetStartDefinition.create(
            adsk.core.ValueInput.createByReal(z_start - zs))
        ext_in.setDistanceExtent(False, adsk.core.ValueInput.createByReal(depth_k))
        try:
            feat = root.features.extrudeFeatures.add(ext_in)
            feat.name = SK_PREFIX + 'cutter {}'.format(k + 1)
            for bi in range(feat.bodies.count):
                cutters.append(feat.bodies.item(bi))
                cutter_sits.append(sits)
        except Exception as ex:
            notes.append('Section {} cutter failed: {}'.format(k + 1, ex))
        sk.isVisible = False
    # Cut each jaw inside its own component: subtract temporary copies of the cutters (moved into
    # the jaw's coordinates) from a copy of the jaw, then swap the jaw body for the result. Nothing
    # crosses components, which Fusion's Combine refused to do here.
    jaws_cut = 0
    if cutters:
        try:
            hit = SJ.hit_note(_hits(tbm, cutters, things, sgn, jaw_top, None if rest == REST_FLOOR else (
                jz_hi if sgn > 0 else jz_lo)), lambda cm: _L(design, cm))
        except Exception as ex:
            from . import fusion_setup
            fusion_setup.clear_api_error()
            trail.step('soft jaws: pocket not checked against the stack ({})'.format(ex))
            hit = ('⚠ QuickStack could not check whether the pocket runs into the bolts or the vise. Look at it '
                   'before you cut the jaws.')
        if hit:
            notes.insert(0, hit)
        tbm = adsk.fusion.TemporaryBRepManager.get()
        for jb in jaw_list:
            try:
                _cut_jaw(tbm, jb, cutters, cusps, fillet_r, small_r, notes, blank)
                jaws_cut += 1
            except Exception as ex:
                notes.append('Pocket cut into a jaw failed: {}'.format(ex))
        for i, c in enumerate(cutters):
            try:
                c.name = SK_PREFIX + 'cutter body {}'.format(i + 1)
                c.isLightBulbOn = False
            except Exception:
                pass
        jaw_list = _fresh_jaws(jaw_list)
        try:
            _colour_levels(design, jaw_list, cutters, cutter_sits if rest == REST_FLOOR else [], fillet_r)
        except Exception as ex:                       # only the colours: the jaws are cut
            from . import fusion_setup
            fusion_setup.clear_api_error()
            trail.step('soft jaws: levels not coloured ({})'.format(ex))
    vol_after = _volume(jaw_list)
    if blank is None and vol_before is not None and vol_after is not None and vol_before - vol_after < 1e-6:
        notes.append('The jaws did not lose any material (volume {:.4f} before and after). The cutters are '
                     'kept as hidden bodies named "QS softjaw cutter body".'.format(vol_before))
    if reliefs_made == 0 and not notes:
        notes.append('No sharp corners found to relieve.')
    notes.insert(0, notes_band)
    return reliefs_made, notes, jaws_cut, len(jaw_list)


def _look(design, look):
    """The job's own copy of one of Fusion's appearances."""
    name, source, rgb = look
    got = design.appearances.itemByName(name)
    if got is None:
        lib = adsk.core.Application.get().materialLibraries.itemById(FUSION_APPEARANCES)
        got = design.appearances.addByCopy(lib.appearances.itemById(source), name)
        # Fusion's own green and blue are too dark to see down in a pocket.
        colour = adsk.core.ColorProperty.cast(got.appearanceProperties.itemById('opaque_albedo'))
        if colour is not None:
            colour.value = adsk.core.Color.create(*(rgb + (255,)))
    return got


def _colour_levels(design, jaw_list, cutters, sits, fillet_r):
    """Paint the pocket: green where the part sits and locates, blue at its other levels. Colours from the cut
    before are taken off first. sits: for each cutter, whether it's the sitting level's ([]: no colours)."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    on = adsk.fusion.PointContainment.PointOnPointContainment
    solids = [(tbm.copy(c), s) for c, s in zip(cutters, sits)]
    green, blue = (_look(design, SITS_LOOK), _look(design, OTHER_LOOK)) if solids else (None, None)
    count = {True: 0, False: 0}
    for jb in jaw_list:
        for f in jb.faces:
            if f.appearance is not None and f.appearance.name in (SITS_LOOK[0], OTHER_LOOK[0]):
                f.appearance = None
        # A cut face lies on the cutter that made it. Where two levels share a wall, the part locates on it: a wall
        # is checked at a height inside each cutter, because it can go on past the one the point is in.
        level, flat = {}, set()
        for f in jb.faces:
            p, box = f.pointOnFace, f.boundingBox
            lo, hi = box.minPoint.z, box.maxPoint.z
            if hi - lo < 1e-4:
                flat.add(f.tempId)
            touch = []
            for c, s in solids:
                a, b = max(lo, c.boundingBox.minPoint.z), min(hi, c.boundingBox.maxPoint.z)
                z = (a + b) / 2.0 if b - a > 1e-3 else p.z
                if c.pointContainment(adsk.core.Point3D.create(p.x, p.y, z)) == on:
                    touch.append(s)
            if touch:
                level[f.tempId] = any(touch)
        # The small fillets beside the reliefs were added after the cut: they take the colour
        # of the wall they're on, not of the floor they meet.
        for f in jb.faces:
            g = f.geometry
            if f.tempId not in level and g.surfaceType == adsk.core.SurfaceTypes.CylinderSurfaceType and \
                    abs(g.radius - fillet_r) < 1e-4:
                near = [level[n.tempId] for e in f.edges for n in e.faces
                        if n.tempId in level and n.tempId not in flat]
                if near:
                    f.appearance = green if all(near) else blue
        for f in jb.faces:
            if f.tempId in level:
                f.appearance = green if level[f.tempId] else blue
                count[level[f.tempId]] += 1
    trail.step('soft jaws: {} green faces, {} blue'.format(count[True], count[False]))


_REPLACED = '__replaced__'


def _cut_jaw(tbm, jaw_proxy, cutters, cusps=(), fillet_r=0.0, bone_r=0.1, notes=None, blank=None):
    """Subtract the cutters from one jaw, working in the jaw's own component."""
    native = jaw_proxy.nativeObject or jaw_proxy
    comp = native.parentComponent
    occ = jaw_proxy.assemblyContext
    to_jaw = occ.transform2.copy() if occ is not None else adsk.core.Matrix3D.create()
    to_jaw.invert()                                   # world -> the jaw component's coordinates
    tool = None
    for c in cutters:
        t = tbm.copy(c)
        tbm.transform(t, to_jaw)
        if tool is None:
            tool = t
        else:
            tbm.booleanOperation(tool, t, adsk.fusion.BooleanTypes.UnionBooleanType)
    # Start from the uncut blank when we have it, so re-cutting doesn't cut into the old pocket.
    if blank is not None and not _same_box(blank, native):
        blank = None                                      # another body in the jaw file (a screw...)
    result = tbm.copy(blank) if blank is not None else tbm.copy(native)
    tbm.booleanOperation(result, tool, adsk.fusion.BooleanTypes.DifferenceBooleanType)
    name = native.name
    # Preferred: swap the geometry inside the base feature the jaw copy already lives in. Same
    # body, one feature, no Remove: the jaw stays a plain body CAM can use as a model.
    owner = _owning_base_feature(comp, native)
    trail.step('soft jaws: {} base feature: {}'.format(native.name, owner.name if owner else 'none found'))
    swapped = False
    if owner is not None:
        for f in list(comp.features.filletFeatures):      # the previous cut's fillets
            if f.name.startswith(SK_PREFIX):
                try:
                    f.deleteMe()
                except Exception:
                    pass
        shape = _shape(native)
        try:
            owner.startEdit()
            # updateBody wants the base feature's SOURCE body: per the API docs, those are what the
            # feature's `bodies` returns while it is in edit mode (sourceBodies came back empty).
            trail.step('soft jaws: {} open to edit'.format(name))
            src = None
            cands = []
            for coll in ('bodies', 'sourceBodies'):
                try:
                    c = getattr(owner, coll)
                    cands = [c.item(k) for k in range(c.count)]
                except Exception:
                    cands = []
                if cands:
                    break
            at = SJ.find_body([_shape(b) for b in cands], shape) if cands else None
            src = None if at is None else cands[at]
            if src is None:
                raise RuntimeError('no matching source body ({} in the feature)'.format(len(cands)))
            if owner.updateBody(src, result) is False:
                raise RuntimeError('Fusion refused the updated body')
            trail.step('soft jaws: {} swapped, closing the edit'.format(name))
            owner.finishEdit()
            swapped = True
            trail.step('soft jaws: {} cut in its own base feature'.format(name))
        except Exception as ex:
            try:
                owner.finishEdit()
            except Exception:
                pass
            trail.step('soft jaws: in-place cut failed ({})'.format(ex))
    if not swapped:
        # No new body + Remove fallback any more: setups point at this body, and replacing it
        # leaves them pointing at a removed body (which takes Fusion down).
        raise RuntimeError('{} could not be cut in place (it isn\'t a copied soft jaw). Run Build Job '
                           'again so the soft jaws are brought in as copies, then Soft Jaws.'.format(name))
    cut_body = native
    if cusps and fillet_r > 0:
        try:
            n = _fillet_cusps(comp, cut_body, to_jaw, cusps,
                              fillet_r, 0.6 * bone_r)
            if n == 0 and notes is not None:
                notes.append('Dog-bone edges not found on one jaw; no fillets there.')
        except Exception as ex:
            if notes is not None:
                notes.append('Dog-bone fillets failed on one jaw: {}'.format(ex))
    try:
        body = cut_body
        areas = [body.faces.item(i).area for i in range(body.faces.count)]
        tiny = sum(1 for a in areas if a < 1e-4)          # under ~0.0016 sq in
        trail.step('soft jaws: {} cut: {} faces, {} edges, smallest face {:.2e} cm2, {} tiny'.format(
            name, body.faces.count, body.edges.count, min(areas) if areas else 0, tiny))
        if tiny and notes is not None:
            notes.append('{}: {} tiny face(s) in the cut jaw; CAM may struggle with it.'.format(name, tiny))
    except Exception:
        pass


def _fillet_cusps(comp, body, to_jaw, cusps, radius, tol):
    """Fillet the straight edges along the pocket depth where the dog-bones meet the walls."""
    zc = adsk.core.Vector3D.create(0, 0, 1)
    zc.transformBy(to_jaw)
    zc.normalize()
    pts = []
    for x, y in cusps:
        p = adsk.core.Point3D.create(x, y, 0)
        p.transformBy(to_jaw)
        pts.append(p)
    edges = adsk.core.ObjectCollection.create()
    for e in body.edges:
        g = e.geometry
        if g.objectType.split('::')[-1] != 'Line3D':
            continue
        d = g.startPoint.vectorTo(g.endPoint)
        if d.length < 1e-6:
            continue
        d.normalize()
        if abs(d.dotProduct(zc)) < 0.999:
            continue                                      # only edges running down the pocket
        m = g.startPoint
        for p in pts:
            v = p.vectorTo(m)
            along = v.dotProduct(zc)
            off = math.sqrt(max(0.0, v.length ** 2 - along ** 2))
            if off < tol:
                edges.add(e)
                break
    if edges.count == 0:
        return 0
    fi = comp.features.filletFeatures.createInput()
    rad = adsk.core.ValueInput.createByReal(radius)
    try:
        fi.edgeSetInputs.addConstantRadiusEdgeSet(edges, rad, False)
    except Exception:
        fi.addConstantRadiusEdgeSet(edges, rad, False)
    f = comp.features.filletFeatures.add(fi)
    f.name = SK_PREFIX + 'bone fillets'
    return edges.count


def _owning_base_feature(comp, body):
    """The base feature a copied jaw's body came from. Fusion doesn't hand back the same object
    for the same body, so match by entity token, then by name, then 'the only base feature'."""
    feats = [f for f in comp.features.baseFeatures if not f.name.startswith(SK_PREFIX)] or \
        list(comp.features.baseFeatures)
    try:
        token = body.entityToken
    except Exception:
        token = None
    for f in feats:
        try:
            for b in f.bodies:
                if b == body or (token and b.entityToken == token):
                    return f
        except Exception:
            pass
    for f in feats:
        try:
            if any(b.name == body.name for b in f.bodies):
                return f
        except Exception:
            pass
    return feats[0] if len(feats) == 1 else None


def _shape(body):
    """What softjaw.find_body compares."""
    lo, hi = body.boundingBox.minPoint, body.boundingBox.maxPoint
    return body.name, (lo.x, lo.y, lo.z, hi.x, hi.y, hi.z), body.volume


def _same_box(a, b, tol=1e-3):
    try:
        ba, bb = a.boundingBox, b.boundingBox
        return all(abs(x - y) < tol for x, y in zip(
            (ba.minPoint.x, ba.minPoint.y, ba.minPoint.z, ba.maxPoint.x, ba.maxPoint.y, ba.maxPoint.z),
            (bb.minPoint.x, bb.minPoint.y, bb.minPoint.z, bb.maxPoint.x, bb.maxPoint.y, bb.maxPoint.z)))
    except Exception:
        return False


def _blank_jaw(lib, stack):
    """The uncut soft jaw blank (largest body of the jaw's library file), from this computer's
    offline copy or the file itself; None when it can't be had (then the jaw itself is cut)."""
    from . import fusion_stack, fusion_fixcache as fc
    try:
        urn = stack['jaws']['urn']
        entry = lib.item(urn) or {}
        got = fc.load(urn)
        if got is None:
            df = fusion_stack._find_file(urn, entry.get('name', 'jaw'))
            got = fusion_stack._fixture_copy(urn, entry.get('name', 'jaw'), df)
        bodies = [tb for _, tb in got[0]]
        return max(bodies, key=lambda b: b.volume) if bodies else None
    except Exception as ex:
        trail.step('soft jaws: no blank copy ({}), cutting the jaw as it is'.format(ex))
        return None


def _keep_uncut(jaw_list, blank, cut_before):
    """Give each jaw its hidden uncut copy (the OP2 Softjaws stock) before the pocket is cut. Jaws Build
    placed have one already; this is for jobs built before that. blank: the library's jaw. cut_before: these
    jaws may have a pocket, so without the blank there's nothing uncut to copy."""
    from . import fusion_stack
    tbm = adsk.fusion.TemporaryBRepManager.get()
    by_jaw = {}
    for jb in jaw_list:
        occ = jb.assemblyContext
        if occ is not None and not fusion_stack.uncut_bodies(occ):
            by_jaw.setdefault(occ.fullPathName, []).append(jb.nativeObject or jb)
    for bodies in by_jaw.values():
        from_blank = [blank is not None and _same_box(blank, b) for b in bodies]
        if cut_before and not any(from_blank):
            trail.step('soft jaws: no uncut copy for {} (already cut, no blank)'.format(bodies[0].name))
            continue
        fusion_stack.add_uncut(bodies[0].parentComponent,
                               [tbm.copy(blank if same else b) for b, same in zip(bodies, from_blank)])
        trail.step('soft jaws: uncut copy of {} kept as stock'.format(bodies[0].name))


def _fresh_jaws(jaw_list):
    """Jaw bodies as they are now (the cut replaced each body), for the volume check."""
    from . import fusion_stack
    occs = {jb.assemblyContext.fullPathName: jb.assemblyContext for jb in jaw_list if jb.assemblyContext is not None}
    return [b for occ in occs.values() for b in fusion_stack.split_jaw(occ.bRepBodies)[0] if b.isVisible]


def _volume(bodies):
    try:
        return sum(b.physicalProperties.volume for b in bodies)
    except Exception:
        return None


# ------------------------------------------------------------------ command

def cutting_zero(design, lib, stack):
    """(WCS choice, work offset) for the OP2 Softjaws setup: OP 2's as its setup has them now (or OP 1's, a machine
    setting)."""
    from . import fusion_setup
    from . import defaults as qd
    from .fusion_register import load_config
    machine = lib.machines.get(stack.get('machine'))
    return softjaw_zero(_job(design), machine, fusion_setup.offset_now(fusion_setup.OP1_NAME),
                        qd.op1_wcs(machine, load_config()), fusion_setup.offset_now(fusion_setup.OP2_NAME),
                        fusion_setup.op2_zero_now(design))


def touch_off(design, zero, always=True):
    """(notes, line for the OP2 Softjaws setup's notes) on setting its zero off the jaws, when it's OP 2's on the
    part. always: say it in the message even when it's what the last one said."""
    from . import fusion_setup
    text, line = fusion_setup.jaws_touch_off(design, zero) or (None, None)
    last = design.attributes.itemByName(ATTR, TOUCH_ATTR)
    if (last.value if last is not None else '') != (line or ''):
        design.attributes.add(ATTR, TOUCH_ATTR, line or '')
        always = True
    return [text] if text and always else [], line


def follow_op2(design, lib, stack):
    """An OP2 Softjaws setup that's already there gets OP 2's zero and offset, unless it uses OP 1's (its machine
    says so, and that zero is on the plate). Returns notes."""
    from . import fusion_setup
    from . import defaults as qd
    from .fusion_register import load_config
    machine = lib.machines.get(stack.get('machine'))
    if softjaw_on_op1(machine, qd.op1_wcs(machine, load_config())):
        return []
    return fusion_setup.softjaw_wcs_later(design, cutting_zero(design, lib, stack))


def zero_later(design, lib, stack, always=True):
    """follow_op2 and touch_off, once the command has closed and Manufacture is refreshed: for a zero that can't be
    checked before that (fusion_setup.zero_unchecked). Returns notes for the command's own message."""
    from . import fusion_setup

    def after():
        notes = follow_op2(design, lib, stack)
        told, line = touch_off(design, cutting_zero(design, lib, stack), always)
        notes = ['OP2 Softjaws: ' + n for n in notes + told] + fusion_setup.write_workholding(
            design, lib, {'softjaw': stack}, zero_line=line)
        trail.step('soft jaws: zero after the refresh: ' + ' | '.join(notes))
        if notes:
            _ui().messageBox('\n\n'.join(notes), 'QuickStack Soft Jaws')
    fusion_setup.queue_call(after)
    return ['OP 2\'s zero is one you picked, so it\'s read after you close this message. If the jaws use it, the next '
            'message says how to set it off them.']


class _Controller(object):
    bolt_clear = 0.0                 # Settings' Soft jaw bolt clearance, read when the dialog opens
    placed = False                   # the jaws are where they're about to be cut
    _rebuild = None                  # see _to_rebuild
    cg, pick = None, None

    def __init__(self, cmd):
        self.cmd = cmd
        self.inputs = cmd.commandInputs
        self.design = active_design()
        self.lib = open_library()
        from . import fusion_move
        job, frames, _ = fusion_move.records(self.design) if self.design else ({}, {}, {})   # with the parameters as they are now
        base = self.lib.stack(job.get('stack_op2'))
        # With the jaws picked for this job in Build Job, not just the stack's own.
        self.stack = with_shift(jc.with_jaws(base, jc.saved(job, 'op2', base)), saved_shift(job, 'op2'))
        self.jaw = self.lib.item(self.stack['jaws']['urn']) if self.stack and self.stack.get('jaws') else None
        self.held = frames.get('op2')
        self.saved = job.get('softjaw') or {}
        # Orient's Jaw gap; older jobs: the gap last cut at, then where Orient put the jaws.
        self.shift = saved_shift(job, 'op2') or (0.0, 0.0, 0.0)
        self.pick = None                              # the level picked to sit on (softjaw.Level.below); None: automatic
        self.levels = []                              # the ones in the dropdown, after Automatic
        self.part = None                              # what was measured on the part (see _part_look)
        self._filling = False
        self.gap = job.get('op2_gap') or self.saved.get('opening_cm') or _widths(self.design).get('op2') or 2.54

    def problem(self):
        if self.design is None:
            return 'Open a QuickStack job first.'
        job = _job(self.design)
        if qo.start_count(job, built=True) < 2:
            return 'This job has OP 1 only. In Build Job set Setups to 2 and pick an OP 2 stack first.'
        if qo.pose(job.get('op2_pose')) != qo.POSE_TOP:
            return ('Soft Jaws cuts the pocket for OP 2 sitting "{}" (the usual flip). This job has OP 2 '
                    'on "{}": cut these jaws by hand.'.format(qo.pose_label(qo.POSE_TOP),
                                                              qo.pose_label(job.get('op2_pose'))))
        if not self.stack:
            return 'This job has no OP 2 stack. Pick one in Build Job first.'
        if self.jaw is None or self.jaw['kind'] != nm.SOFT_JAW:
            return ('OP 2 on the stack "{}" does not use soft jaw blanks in this job. Pick them in Build Job '
                    'first.'.format(self.stack['name']))
        if not self.held:
            return 'Run Build Job once with this OP 2 stack, then Soft Jaws.'
        return None

    def build(self):
        i = self.inputs
        err = self.problem()
        if err:
            _fit_rows(i.addTextBoxCommandInput('err', '', err, 3, True), err, INFO_CHARS)
            self.cmd.isOKButtonVisible = False
            return
        units = self.design.unitsManager.defaultLengthUnits
        V = lambda key, label, cm: i.addValueInput(key, label, units, adsk.core.ValueInput.createByReal(cm))
        past = 0.0
        if _part_bodies(self.design):
            main, z_hi = self._part_look()[:2]
            past = z_hi - (z_hi if main() is None else main())
        depth, self.pick = SJ.start_depth(self.saved, past)
        V('depth', 'Part depth in the jaws', depth).tooltip = (
            'How far the part goes into the jaws: from the jaw top down to the part\'s lowest point, steps and bosses '
            'included.')
        from . import defaults as qd
        from .fusion_register import load_config
        rest = i.addDropDownCommandInput('rest', 'Part rests', adsk.core.DropDownStyles.TextListDropDownStyle)
        for lab in (REST_FLOOR, REST_PARALLELS):
            rest.listItems.add(lab, lab == self.saved.get('rest', REST_FLOOR))
        self.bolt_clear = qd.get(load_config())['bolt_clear_cm']
        i.addDropDownCommandInput('sits_on', 'Part sits and locates on',
                                  adsk.core.DropDownStyles.TextListDropDownStyle).tooltip = (
            'The one level cut to the part\'s exact size: green on the part now, and in the jaws after the cut. Its other '
            'levels are blue and get the clearances below.\nAutomatic: the biggest flat face in the jaws, if it reaches far enough '
            'over both jaws.\nNot used on parallels.')
        V('tool', 'Corner relief end mill', self.saved.get('tool_cm') or qd.get(load_config())['relief_tool_cm'])
        style = i.addDropDownCommandInput('relief_style', 'Relief style', adsk.core.DropDownStyles.TextListDropDownStyle)
        now = SJ.start_style(self.saved, qd.get(load_config())['relief_style'])
        for key, lab in SJ.RELIEF_LABELS:
            style.listItems.add(lab, key == now)
        style.tooltip = RELIEF_TIP
        V('corner_cl', 'Relief clearance past part corners', self.saved.get('corner_cl_cm', 0.0254))
        old = self.saved.get('level_cl_cm', SJ.LEVEL_CLEAR)
        V('radial', 'Radial clearance, other levels', self.saved.get('radial_cm', old)).tooltip = (
            'Room around the levels the part doesn\'t sit on, on every side.\nNot used on parallels.')
        V('axial', 'Axial clearance, other levels', self.saved.get('axial_cm', old)).tooltip = (
            'Room under the levels the part doesn\'t sit on.\nNot used on parallels.')
        V('fillet', 'Fillet where reliefs meet walls', self.saved.get('fillet_cm', 0.0254))
        V('opening', 'Jaw gap when cutting', self.gap).tooltip = (
            'How far apart the jaws sit when the pocket is cut. Starts at Build Job\'s Jaw gap; a change here is '
            'saved there too.')
        info = ('Stack: {} · jaws: {}. Zero clearance at the level the part sits on; reliefs at its sharp corners.'
                .format(self.stack['name'], self.jaw['name']))
        _fit_rows(i.addTextBoxCommandInput('info', '', info, 3, True), info, INFO_CHARS)
        self._fill_levels()
        if self.bolt_clear > 0:
            i.addTextBoxCommandInput('bolts', '', '', 4, True)
            self.show_bolts()
        self.cmd.setDialogInitialSize(500, 500 if self.bolt_clear > 0 else 430)

    # -------------------------------------------------------------- the levels, in the dialog

    def _part_look(self):
        """(finder of the biggest flat face, deepest z, heights where the shape changes, outlines at a z). The part
        doesn't move while the dialog is open, so it's measured once."""
        if self.part is None:
            bodies = _part_bodies(self.design)
            copies, seen = _copies(bodies), {}

            def outlines(z):
                k = round(z, 6)
                if k not in seen:
                    seen[k] = _outlines(copies, z)
                return seen[k]

            self.part = (_main_face(bodies, +1), _z_range(bodies)[1], _change_heights(copies), outlines)
        return self.part

    def _levels_now(self):
        """The levels in the jaws at the depth and gap typed now, as the cut will find them."""
        depth, opening = self.inputs.itemById('depth').value, self.inputs.itemById('opening').value
        main, z_hi, heights, outlines = self._part_look()
        top = z_hi - (depth - self.shift[2])           # the jaw top, with the part raised as in Build Job
        z_main = main(top)
        if z_main is None:
            z_main = z_hi
        plan = SJ.levels(z_main - top, z_hi - top, 1, changes=[z - top for z in heights])
        y = (self.held[0][1], self.held[1][1])
        mid = self.held[0][3] * y[0] + self.held[1][3] * y[1]
        half = opening / 2.0 + abs(self.shift[1])
        return top, SJ.level_list(plan, [outlines(top + d) for d, _ in plan], z_main - top, z_hi - top,
                                  lambda polys: SJ.reach_into(polys, y, (mid - half, mid + half)))

    def _level_text(self, v):
        um = self.design.unitsManager
        num = lambda cm: '{:.3f}'.format(um.convert(cm, 'cm', um.defaultLengthUnits)).rstrip('0').rstrip('.')
        spans = []
        for c in (0, 1):                               # along the jaws, and across them
            at = [p[0] * self.held[0][c] + p[1] * self.held[1][c] for q in v.outlines for p in q]
            spans.append(max(at) - min(at))
        size = [num(w) for w in sorted(spans, reverse=True)]
        return '{} deep ({} x {}){}'.format(_L(self.design, v.depth), size[0], size[1],
                                            ', not over both jaws' if v.reach is not None and v.reach <= 0 else '')

    def _fill_levels(self):
        """The dropdown for the depth and gap typed now. The level picked stays picked while it's in the jaws."""
        i = self.inputs
        floor = i.itemById('rest').selectedItem.name == REST_FLOOR
        for key in ('sits_on', 'radial', 'axial'):
            i.itemById(key).isEnabled = floor
        try:
            self.top, self.levels = self._levels_now()
        except Exception as ex:                       # a depth being typed: the cut says what's wrong
            trail.step('soft jaws: levels not listed ({})'.format(ex))
            self.levels = []
        at = SJ.find_level([v.below for v in self.levels], self.pick)
        auto = next((v for v in self.levels if v.sits), None)
        self._filling = True
        try:
            box = i.itemById('sits_on')
            box.listItems.clear()
            box.listItems.add(AUTO_LEVEL if auto is None else '{}: {} deep'.format(AUTO_LEVEL, _L(self.design, auto.depth)),
                              at is None)
            for k, v in enumerate(self.levels):
                box.listItems.add(self._level_text(v), k == at)
        finally:
            self._filling = False

    def changed(self, inp):
        if inp is None or self._filling:
            return
        if inp.id == 'sits_on' and inp.selectedItem is not None:
            k = inp.selectedItem.index - 1
            self.pick = self.levels[k].below if 0 <= k < len(self.levels) else None
        elif inp.id in ('depth', 'opening', 'rest'):
            self._fill_levels()
        if inp.id not in ('fillet', 'bolts'):
            self.show_bolts()

    def clear_preview(self):
        if self.cg is not None:
            try:
                self.cg.deleteMe()
            except Exception:
                pass
            self.cg = None

    def preview(self):
        """Each level's outline on the part, over everything else: green where it sits, blue for the others."""
        self.clear_preview()
        if not self.levels or self.inputs.itemById('rest').selectedItem.name != REST_FLOOR:
            return
        at = SJ.find_level([v.below for v in self.levels], self.pick)
        self.cg = self.design.rootComponent.customGraphicsGroups.add()
        self.cg.depthPriority = 1
        for k, v in enumerate(self.levels):
            sits = v.sits if at is None else k == at
            colour = adsk.fusion.CustomGraphicsSolidColorEffect.create(
                adsk.core.Color.create(*((SITS_LOOK if sits else OTHER_LOOK)[2] + (255,))))
            for poly in v.outlines:
                xyz = [c for p in list(poly) + [poly[0]] for c in (p[0], p[1], self.top + v.depth)]
                line = self.cg.addLines(adsk.fusion.CustomGraphicsCoordinates.create(xyz), [], True, [])
                line.color, line.weight, line.depthPriority = colour, (5 if sits else 3), 1

    def _to_rebuild(self):
        """True when OK has to bring this stack in again: its bolts can only be measured then."""
        from . import fusion_stack
        if self._rebuild is None:
            self._rebuild = (not fusion_stack.jaws_are_copies(self.design, 'op2')
                             or fusion_stack.placed_pieces(self.design, self.lib, self.stack, 'op2') is None)
        return self._rebuild

    def _jaws_at(self, depth, opening):
        """[(OP 2 jaw, 4x4 move from where it is to where it's cut)], worked out the way the stack is moved."""
        from . import fusion_setup, fusion_stack, xform
        if self.placed:
            group = fusion_stack._group(self.design, create=False, key='op2')
            return [(occ, xform.ident()) for occ in fusion_setup._jaws_and_rest(group)[0]]
        got = fusion_stack._layout_placed(self.design, self.lib, self.stack, opening, depth, 'op2',
                                          _measured_held(self.design, self.held))
        if got is None:
            raise RuntimeError('the OP 2 stack could not be laid out')
        res, _, px = got
        return [(occ, xform.mul(res['occ'][role], xform.inv(fusion_stack._m4(occ.transform2))))
                for role, occ in px.items() if role.startswith('jaw')]

    def _jaws_look(self, depth, opening):
        """(jaw top, jaw height, gap across the jaws, the bolts as softjaw.round_shape gives them), with the jaws
        where they're cut. The bolts are [] when none are modelled."""
        from . import fusion_setup, fusion_stack, xform
        y = (self.held[0][1], self.held[1][1])
        spans, heights, bolts = [], [], []
        for occ, move in self._jaws_at(depth, opening):
            at = lambda pts: [xform.apply(move, p) for p in pts]
            jaw, loose = fusion_stack.split_jaw(fusion_setup._bodies(occ))    # not only what shows: the stack may be hidden
            pts = at([p for b in jaw for p in _edge_points(b)])
            if not pts:
                continue
            across = [p[0] * y[0] + p[1] * y[1] for p in pts]
            spans.append((min(across), max(across)))
            heights += [p[2] for p in pts]
            for b in loose:
                lo, hi = (getattr(b.preciseBoundingBox, k) for k in ('minPoint', 'maxPoint'))
                mid, half = [[(getattr(hi, c) + sign * getattr(lo, c)) / 2.0 for c in 'xyz'] for sign in (1, -1)]
                bolts.append((at(_edge_points(b)), at([mid])[0], half))
        if not heights:
            raise RuntimeError('the OP 2 jaws were not found')
        top = min(heights)
        down = lambda p: (p[0], p[1], p[2] - top)
        return (top, max(heights) - top, SJ.jaw_gap(spans),
                [SJ.round_shape([down(p) for p in pts], down(mid), half) for pts, mid, half in bolts])

    def bolt_room(self):
        """softjaw.bolt_room for what the dialog says now. None: no bolts are modelled in the jaws."""
        i = self.inputs
        cm = lambda key: max(0.0, i.itemById(key).value)
        top, tall, gap, bolts = self._jaws_look(i.itemById('depth').value, i.itemById('opening').value)
        if not bolts:
            return None
        main, z_hi, heights, outlines = self._part_look()
        z_main = main(top)
        d_tip = z_hi - top
        d_main = d_tip if z_main is None else z_main - top
        y = (self.held[0][1], self.held[1][1])
        plan, _, _ = SJ.plan_cuts(lambda d: outlines(top + d), d_main, d_tip, [z - top for z in heights], cm('axial'),
                                  i.itemById('rest').selectedItem.name == REST_FLOOR,
                                  None if gap is None else lambda polys: SJ.reach_into(polys, y, gap), self.pick)
        style = self._style()
        pieces = _pocket(_copies(_part_bodies(self.design)), plan, top, tall, i.itemById('tool').value, style,
                         cm('corner_cl'), cm('radial'))
        return SJ.bolt_room(pieces, bolts, style == SJ.RELIEF_DRILLED)

    def _style(self):
        return {lab: key for key, lab in SJ.RELIEF_LABELS}[self.inputs.itemById('relief_style').selectedItem.name]

    def bolt_check(self):
        """(why the jaws can't be cut, or None; a line about the bolts). Nothing is checked with no clearance set."""
        if self.bolt_clear <= 0:
            return None, None
        fmt = lambda cm: _L(self.design, cm)
        try:
            if not self.placed and self._to_rebuild():
                return None, ('The OP 2 stack has to be placed again first. The room to its bolts is checked after that, '
                              'before the jaws are cut.')
            room = self.bolt_room()
        except Exception as ex:
            from . import fusion_setup
            fusion_setup.clear_api_error()
            trail.step('soft jaws: bolt clearance not checked ({})'.format(ex))
            why = ('The room to the soft jaw bolts could not be checked ({}). To cut without the check, set Soft jaw bolt '
                   'clearance to 0 in Settings > Defaults.'.format(ex))
            return why, why
        if room is None:
            return None, 'No bolts are modelled in these jaws, so the room to them isn\'t checked.'
        trail.step('soft jaws: {:.4f} to the nearest bolt ({}), at least {:.4f} wanted'.format(
            room[0], room[1].lower(), self.bolt_clear))
        why = SJ.bolt_problem(room, self.bolt_clear, fmt)
        return why, why or 'Nearest soft jaw bolt: {} away (at least {}).'.format(fmt(room[0]), fmt(self.bolt_clear))

    def show_bolts(self):
        box = self.inputs.itemById('bolts')
        if box is not None:
            why, line = self.bolt_check()
            box.text = ('⚠ Won\'t be cut: ' if why else '') + line

    def _zero(self):
        return cutting_zero(self.design, self.lib, self.stack)

    def _link(self, opening, held, shift):
        """OP 2 back on its parameters after its jaws were set. Returns notes."""
        from . import fusion_move, fusion_stack
        now = fusion_move.now(self.design)             # the other ops stay linked meanwhile
        try:
            turn = fusion_stack.held_turn(self.design, self.lib, self.stack, opening, 'op2', held)
        except Exception as ex:
            trail.step('parameters: op2 not read ({})'.format(ex))
            turn = None
        if not turn:
            return []
        jaws = fusion_stack.jaw_slides(self.design, self.lib, self.stack, opening, 'op2')
        return fusion_move.link_one(self.design, 'op2', shift, turn, now, jaws)

    def _left_uncut(self, opening):
        """The jaws are in place but don't get cut. The job knows their gap, and when they're new ones the setups go
        onto them. Returns what to tell the user."""
        from . import fusion_setup, fusion_templates as ft
        job = _job(self.design)
        if self.rebuilt:
            job.pop('softjaw', None)                  # nothing is cut in these jaws
        job['op2_gap'], job['op2_gap_set'] = opening, True
        self.design.attributes.add(ATTR, 'extra_widths', json.dumps(dict(_widths(self.design), op2=opening)))
        self.design.attributes.add(ATTR, 'job', json.dumps(job))
        if not self.rebuilt:
            return ('The soft jaws were moved, but not cut. A pocket they already have doesn\'t fit the part where it is '
                    'now, so run Soft Jaws again before you use OP 2 or OP2 Softjaws.')
        said = 'The soft jaws were not cut. The OP 2 stack had to be placed again first, so its jaws are new and uncut now.'
        app = adsk.core.Application.get()
        if fusion_setup.has_setups(app):
            fusion_setup.queue_fixtures(fusion_setup.OP2_NAME, 'op2')
            kept = fusion_setup.find_setup(fusion_setup._cam(app), ft.SOFTJAW_SETUP)
            if kept is not None:
                old = kept.allOperations.count
                fusion_setup.softjaw_setup_after_build(self.design, True, self._zero())
                if old:
                    said += (' OP2 Softjaws goes onto them after you close this message. Its toolpaths are still for the '
                             'old pocket: don\'t use them until these jaws are cut and you\'ve generated them again.')
        return said

    def execute(self):
        from . import fusion_stack
        self.clear_preview()
        i = self.inputs
        depth, tool = i.itemById('depth').value, i.itemById('tool').value
        opening = i.itemById('opening').value
        rest = i.itemById('rest').selectedItem.name
        um = self.design.unitsManager
        err, gap_warning = 'Enter a jaw gap bigger than 0.', None
        if opening > 0:
            range_note = self.lib.range_note(self.stack)
            err, gap_warning = SJ.check_gap(opening, _width_across(self.design, self.held),
                                            self.lib.clamp_range(self.stack), auto=False,
                                            unsure=range_note is not None,
                                            fmt=lambda cm: um.formatInternalValue(cm, um.defaultLengthUnits, True))
        if err:
            _ui().messageBox('Nothing was cut. ' + err[0].upper() + err[1:], 'QuickStack Soft Jaws')
            return
        trail.start('Soft Jaws')
        too_close, bolt_line = self.bolt_check()
        if too_close:                                 # before anything moves, so the job stays as it is
            trail.step('soft jaws: not cut: ' + too_close)
            _ui().messageBox('The soft jaws were not cut, and nothing in the job was changed.\n\n' + too_close,
                             'QuickStack Soft Jaws')
            return
        held = _measured_held(self.design, self.held)
        from . import fusion_setup
        trail.step('soft jaws: placing OP 2 jaws at {:.4f} cm opening, depth {:.4f}'.format(opening, depth))
        # Preferred: move the OP 2 stack that's already there and re-cut the same jaw bodies, so
        # OP 2 (and OP2 Softjaws) keep pointing at bodies that exist. Rebuilding it left OP 2
        # pointing at deleted jaws, which Fusion can't recover from.
        moved, failed = None, False
        from . import fusion_move
        fusion_move.unlink(self.design, ('op2',), keep=True)      # still on its joints: moved by their numbers
        if fusion_stack.jaws_are_copies(self.design, 'op2'):
            try:
                moved = fusion_stack.reposition_stack(self.design, self.lib, self.stack, opening, depth,
                                                      key='op2', held=held)
            except Exception as ex:
                failed = True
                trail.step('soft jaws: moving the stack failed ({}), rebuilding'.format(ex))
        else:
            trail.step('soft jaws: jaws are not separate copies (older job), rebuilding the OP 2 stack')
        if moved is None:
            # It has to be built again: check its fixtures BEFORE the old stack is taken out.
            problem = fusion_stack.stack_problem(self.lib, self.stack)
            if problem:
                fusion_move.release(self.design, 'op2')
                fusion_move.forget(self.design, 'op2')
                _ui().messageBox('The soft jaws were not cut: the OP 2 stack "{}" has to be placed again, and it '
                                 'can\'t be right now. The old one was not taken out.\n\n{}{}'.format(
                                     self.stack['name'], problem,
                                     '\n\nQuickStack tried to move the old one first, so press Undo (Ctrl/Cmd+Z) '
                                     'to be sure it is back in place.' if failed else ''), 'QuickStack Soft Jaws')
                return
        self.rebuilt = moved is None
        self.retired_old = False
        if self.rebuilt:
            if fusion_setup.has_setups(adsk.core.Application.get()):
                # The old stack is hidden, not deleted: OP 2 / OP2 Softjaws may still point at it.
                self.retired_old = fusion_stack.retire_stack(self.design, 'op2')
            else:
                fusion_stack.remove_stack(self.design, 'op2')
            fusion_stack.place_stack(self.design, self.lib, self.stack, opening, depth, key='op2', held=held)
        self.held, self.placed = held, True
        shift = saved_shift(_job(self.design), 'op2')

        from . import defaults as qd
        from .fusion_register import load_config
        fusion_stack.show_op(self.design, 'op2', only=qd.show_first_op(load_config()))
        group = fusion_stack._group(self.design, create=False, key='op2')
        jaws = adsk.core.ObjectCollection.create()
        for occ in list(group.component.occurrences):
            a = occ.attributes.itemByName(ATTR, fusion_stack.ROLE_ATTR)
            if a and a.value.startswith('jaw'):
                trail.step('soft jaws: making {} local'.format(a.value))
                try:
                    occ.breakLink()
                except Exception:
                    pass
                proxy = occ.createForAssemblyContext(group)
                for b in fusion_stack.split_jaw(proxy.bRepBodies)[0]:
                    jaws.add(b)
        if jaws.count == 0:
            fusion_move.release(self.design, 'op2')
            fusion_move.forget(self.design, 'op2')
            _ui().messageBox('No soft jaws found in the OP 2 stack.', 'QuickStack Soft Jaws')
            return
        by_occ = {}
        for k in range(jaws.count):
            occ = jaws.item(k).assemblyContext
            if occ is not None:
                by_occ[occ.fullPathName] = occ.component.entityToken
        if len(set(by_occ.values())) < len(by_occ):
            # Both jaws share one component: cutting one would cut (or overwrite) the other.
            fusion_move.release(self.design, 'op2')
            fusion_move.forget(self.design, 'op2')
            _ui().messageBox('Both soft jaws are the same component here, so they can\'t be cut separately. '
                             'Run Build Job again (the jaws are then brought in as separate copies), then '
                             'Soft Jaws.', 'QuickStack Soft Jaws')
            return
        trail.step('soft jaws: cutting the pocket')
        fillet = max(0.0, i.itemById('fillet').value)
        corner_cl = max(0.0, i.itemById('corner_cl').value)
        radial, axial = (max(0.0, i.itemById(k).value) for k in ('radial', 'axial'))
        style = self._style()
        blank = _blank_jaw(self.lib, self.stack)
        try:
            _keep_uncut([jaws.item(k) for k in range(jaws.count)], blank,
                        cut_before=bool(self.saved.get('opening_cm')) and not self.rebuilt)
        except Exception as ex:                       # the setup says so: its stock is a box then
            fusion_setup.clear_api_error()
            trail.step('soft jaws: uncut copies not made ({})'.format(ex))
        too_close, bolt_line = self.bolt_check()      # again, with the jaws where they really are
        if too_close:
            said = self._left_uncut(opening)
            if self.rebuilt:
                fusion_move.release(self.design, 'op2')
                fusion_move.forget(self.design, 'op2')
            else:
                self._link(opening, held, shift)
            trail.step('soft jaws: not cut: ' + too_close)
            _ui().messageBox(said + '\n\n' + too_close, 'QuickStack Soft Jaws')
            return
        made, notes, jaws_cut, jaw_total = cut_jaws(self.design, jaws, self.held, depth, rest, tool,
                                                    fillet, corner_cl, blank=blank, relief_style=style,
                                                    radial=radial, axial=axial, pick=self.pick, things=_in_the_way(group))
        if bolt_line and bolt_line.startswith('No bolts'):
            notes.insert(0, '⚠ ' + bolt_line)
        link_notes = self._link(opening, held, shift)
        replaced = any(n.startswith(_REPLACED) for n in notes)
        notes = link_notes + [n for n in notes if not n.startswith(_REPLACED)]
        if gap_warning:
            notes.append(gap_warning)
            if range_note:
                notes.append(range_note)

        job = _job(self.design)
        job['softjaw'] = {'tip_depth_cm': depth, 'rest': rest, 'tool_cm': tool, 'opening_cm': opening,
                          'fillet_cm': fillet, 'corner_cl_cm': corner_cl, 'relief_style': style,
                          'radial_cm': radial, 'axial_cm': axial, 'sits_below_cm': self.pick,
                          'cut_shift': list(shift or (0.0, 0.0, 0.0))}
        # Orient must see the gap the jaws are really at, or its next run would move them off their cut.
        job['op2_gap'], job['op2_gap_set'] = opening, True
        self.design.attributes.add(ATTR, 'extra_widths', json.dumps(dict(_widths(self.design), op2=opening)))
        self.design.attributes.add(ATTR, 'job', json.dumps(job))
        if fusion_setup.has_setups(adsk.core.Application.get()) and self.rebuilt:
            # New stack (the old one is hidden): OP 2 gets it as its fixtures after this closes.
            fusion_setup.queue_fixtures(fusion_setup.OP2_NAME, 'op2')
            if self.retired_old:
                notes.append('The OP 2 stack had to be rebuilt. The old one is deleted after you close this message.')
        zero_line = None
        try:
            # A NEW setup, made inside the command like Orient's new setups (which have always
            # worked); generating from the after-close step took Fusion down.
            zero = self._zero()
            unchecked = fusion_setup.zero_unchecked(zero)
            made = fusion_setup.build_softjaw_setup(self.design, zero, cut=jaws_cut > 0)
            if unchecked:
                made += zero_later(self.design, self.lib, self.stack)
            else:
                made += follow_op2(self.design, self.lib, self.stack)
                told, zero_line = touch_off(self.design, self._zero())
                made += told
            notes += ['OP2 Softjaws: ' + n for n in made]
        except Exception as ex:
            notes.append('OP2 Softjaws setup not made: {}'.format(ex))
        try:
            notes += fusion_setup.name_programs(self.design, 'softjaw')
        except Exception as ex:
            notes.append('Program number not filled in: {}'.format(ex))
        try:
            notes += fusion_setup.write_workholding(self.design, self.lib, {'op2': self.stack, 'softjaw': self.stack},
                                                    zero_line=zero_line)
        except Exception as ex:
            notes.append('⚠ Workholding not written in the setup notes: {}'.format(ex))
        try:
            from .fusion_job import _save
            try:
                from .fusion_job import _center_view, _hide_rigging
                _hide_rigging(self.design)        # the re-placed OP 2 stack brings its origins back
                fusion_setup.activate_op('softjaw')
                _center_view(self.design)
            except Exception:
                pass
            trail.step('soft jaws: saving')
            where = _save(self.design, 'QuickStack: soft jaws')
            if 'NOT SAVED' in where or 'refused' in where:
                notes.append(where.strip())
        except Exception as ex:
            notes.append('The job was NOT saved: {}. Save it yourself.'.format(ex))
        trail.step('soft jaws: done')
        um = self.design.unitsManager
        f = lambda cm: um.formatInternalValue(cm, um.defaultLengthUnits, True)
        if jaws_cut == 0:
            msg = ('✖ The soft jaws were NOT cut (0 of {} jaws). See below, fix it and run Soft Jaws again.'
                   .format(jaw_total))
        elif jaws_cut < jaw_total:
            msg = ('⚠ Only {} of {} jaws were cut: {} deep, {} relief corner(s) for a {} end mill. See below.'
                   .format(jaws_cut, jaw_total, f(depth), made, f(tool)))
        else:
            msg = 'Soft jaws cut: {} deep, {} relief corner(s) for a {} end mill, jaws at {} opening.'.format(
                f(depth), made, f(tool), f(opening))
            if style == SJ.RELIEF_DRILLED and made:
                msg += ' Drilled reliefs: {} at a square corner.'.format(f(round(SJ.square_drill(tool, corner_cl), 3)))
        if notes:
            msg += '\n\nCheck:\n' + '\n'.join(notes)
        trail.step('soft jaws: message: ' + msg.replace('\n', ' | '))
        _ui().messageBox(msg, 'QuickStack Soft Jaws')


class _Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            ctl = _Controller(args.command)
            ctl.build()

            class Execute(adsk.core.CommandEventHandler):
                def notify(self, a):
                    from . import fusion_setup
                    try:
                        with fusion_setup.executing():
                            ctl.execute()
                    except Exception:
                        _ui().messageBox('Soft Jaws failed:\n' + traceback.format_exc(), 'QuickStack')

            class Changed(adsk.core.InputChangedEventHandler):
                def notify(self, a):
                    try:
                        ctl.changed(a.input)
                    except Exception:
                        _ui().messageBox(traceback.format_exc(), 'QuickStack')

            class Preview(adsk.core.CommandEventHandler):
                def notify(self, a):
                    try:
                        ctl.preview()
                    except Exception as ex:            # only the colours on the part
                        trail.step('soft jaws: no preview ({})'.format(ex))
                    a.isValidResult = False            # nothing is cut until OK

            class Destroy(adsk.core.CommandEventHandler):
                def notify(self, a):
                    ctl.clear_preview()

            ok = ctl.problem() is None
            pairs = [(args.command.execute, Execute())]
            if ok:
                pairs += [(args.command.inputChanged, Changed()), (args.command.executePreview, Preview()),
                          (args.command.destroy, Destroy())]
            for ev, h in pairs:
                ev.add(h)
                _handlers.append(h)
        except Exception:
            _ui().messageBox(traceback.format_exc(), 'QuickStack')


def start(panel, resources):
    ui = _ui()
    from .fusion_ui import clear_command
    clear_command(ui, CMD_ID)
    cd = ui.commandDefinitions.itemById(CMD_ID) or ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'Soft Jaws', 'Cut the OP 2 soft jaws to hold the part: zero clearance at one level, relief corners.',
        os.path.join(resources, 'softjaws'))
    h = _Created()
    cd.commandCreated.add(h)
    _handlers.append(h)
    ctrl = panel.controls.itemById(CMD_ID) or panel.controls.addCommand(cd)
    ctrl.isPromoted = True


def stop(panel):
    ui = _ui()
    if panel:
        c = panel.controls.itemById(CMD_ID)
        if c:
            c.deleteMe()
    cd = ui.commandDefinitions.itemById(CMD_ID)
    if cd:
        cd.deleteMe()
    _handlers.clear()
