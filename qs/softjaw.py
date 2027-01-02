"""Soft jaw pocket rules. No Fusion dependency.

The pocket is the part's outline with zero clearance at the one level the part sits and locates on
(one_level); the part's other levels get clearance around and under them. Besides that, the only
extra material removed is a relief circle at every sharp corner of the part that pushes into the jaw (a convex corner of the part's
outline), so an end mill of the relief size can reach the corner tip: the circle has the tool's
radius and its centre sits on the corner's bisector, outside the part, one radius from the tip.
RELIEF_DRILLED sizes the circle to the corner instead: see drilled_circle().

Loops are lists of segments (start, end, tangent_at_start, tangent_at_end) in 2D, tangents
pointing in the direction of travel from start to end.
"""

import collections
import math

TOL = 1e-5            # cm, endpoint matching
SHARP_DEG = 5.0       # corners turning less than this are treated as smooth (tangent)


RELIEF_MILL, RELIEF_DRILLED = 'mill', 'drilled'
RELIEF_LABELS = ((RELIEF_MILL, 'End mill size'), (RELIEF_DRILLED, 'Drilled, sized to the corner'))
DRILL_MIN_DEG = 30.0  # a part corner sharper than this would need a huge drill: it gets RELIEF_MILL's circle

# A hidden copy of each soft jaw from before it was cut, in the jaw's own component so it moves with it:
# the stock of the OP2 Softjaws setup. Never a jaw to cut, a model or a fixture.
UNCUT_BODY = 'Uncut jaw (stock)'
UNCUT_FEATURE = 'QS softjaw uncut'

MIN_BITE = 0.254      # cm (.100"): least jaw under each side of the part before Orient warns


def is_uncut(name):
    """Is this body the uncut copy? (Fusion may number a second one: 'Uncut jaw (stock) (1)'.)"""
    return (name or '').startswith(UNCUT_BODY)


def jaw_parts(volumes):
    """Indexes of the bodies in a soft jaw's file that are the jaw itself. A much smaller one is a bolt or a pin."""
    return [k for k, v in enumerate(volumes) if v >= max(volumes) / 4.0]


def hit_note(hits, fmt):
    """The warning for what the pocket runs into, or None. hits: [(what, how far below the jaw top)]."""
    first = {}
    for what, depth in hits:
        first[what] = min(depth, first.get(what, depth))
    if not first:
        return None
    return ('⚠ The pocket runs into {}. Don\'t cut the jaws like this: the cutter would hit. Use less part depth, or '
            'move what\'s in the way.'.format(' and '.join('{} ({} below the jaw top)'.format(what, fmt(first[what]))
                                                          for what in sorted(first, key=first.get))))


# One part of the pocket, seen from the jaw top. outline: its points. circles: the corner reliefs [(centre, radius)].
# floor: how deep both go.
Piece = collections.namedtuple('Piece', 'outline circles floor')
DRILL_POINT = math.radians(118.0)
ROOM_POCKET, ROOM_RELIEF, ROOM_POINT = 'The pocket', 'A corner relief', 'The drill point of a corner relief'


def drill_tip(radius):
    """How far a 118 degree drill's point goes past the full-size depth of its hole."""
    return radius / math.tan(DRILL_POINT / 2.0)


def round_shape(points, mid, half):
    """(centre, radius, top) of a bolt or pin standing in a jaw, taken as round and as wide as its widest part all
    the way down. points: (x, y, depth below the jaw top) on its edges. mid, half: the middle of the box around it
    and half its size. A domed top or a ball has no edge at its highest or widest, so the box counts too."""
    return (tuple(mid[:2]), max([half[0], half[1]] + [_len(_sub(p, mid)) for p in points]),
            min([mid[2] - half[2]] + [p[2] for p in points]))


def _to_outline(pt, poly):
    """Distance from a point to an outline, 0 inside it."""
    if inside(pt, poly):
        return 0.0
    best = float('inf')
    for k in range(len(poly)):
        a, b = poly[k - 1], poly[k]
        d = _sub(b, a)
        n = d[0] * d[0] + d[1] * d[1]
        t = 0.0 if n < 1e-18 else max(0.0, min(1.0, ((pt[0] - a[0]) * d[0] + (pt[1] - a[1]) * d[1]) / n))
        best = min(best, _len((pt[0] - a[0] - t * d[0], pt[1] - a[1] - t * d[1])))
    return best


def bolt_room(pieces, bolts, drilled, steps=100):
    """(distance, what comes that close) from the pocket to the nearest bolt, or None without bolts. 0: it runs into
    one. bolts: from round_shape. drilled: the reliefs are holes with a drill point below their floor."""
    if bolts and not pieces:
        raise ValueError('the part has no outline in the jaws')
    best = None
    for centre, radius, top in bolts:
        for p in pieces:
            near = [(math.hypot(max(0.0, _to_outline(centre, p.outline) - radius), max(0.0, top - p.floor)), ROOM_POCKET)]
            for c, r in p.circles:
                off = _len(_sub(c, centre)) - radius
                near.append((math.hypot(max(0.0, off - r), max(0.0, top - p.floor)), ROOM_RELIEF))
                tip = drill_tip(r) if drilled else 0.0
                for k in range(1, steps + 1 if drilled else 0):
                    s = k / float(steps)
                    near.append((math.hypot(max(0.0, off - r * (1.0 - s)), max(0.0, top - p.floor - s * tip)), ROOM_POINT))
            for got in near:
                if best is None or got[0] < best[0] - 1e-9:
                    best = got
    return best


def bolt_problem(room, limit, fmt):
    """Why the jaws can't be cut with this much room to the bolts, or None."""
    if room is None or room[0] >= limit - 1e-4:
        return None
    how = 'runs into a soft jaw bolt' if room[0] <= 1e-6 else 'comes within {} of a soft jaw bolt'.format(fmt(room[0]))
    return ('{} {}. Settings asks for at least {}. Use less part depth or a bigger jaw gap, or change Soft jaw bolt '
            'clearance in Settings > Defaults.'.format(room[1], how, fmt(limit)))


def find_body(bodies, want, tol=1e-3):
    """Index of `want` among the same bodies read another way, or None. Each is (name, box as 6 numbers, volume).
    By shape: with Manufacture open Fusion can show a body under another one's name while its base feature is
    edited, so a name is only used when no shape matches, and only one body has it."""
    if len(bodies) == 1:
        return 0
    name, box, volume = want
    near = [k for k, b in enumerate(bodies) if all(abs(p - q) < tol for p, q in zip(b[1], box))]
    if near:
        return min(near, key=lambda k: abs(bodies[k][2] - volume))
    named = [k for k, b in enumerate(bodies) if b[0] == name]
    return named[0] if len(named) == 1 else None


def auto_gap(width, clamp=None, step=0.127, unsure=False):
    """Jaw gap (cm) to cut soft jaws at, for a part `width` across the jaws: about half the part,
    rounded down to `step`, so each jaw reaches a quarter of the way under it. Kept inside the
    vise's clamping range, 1 mm off its ends when there is room (so the jaws can still tighten).
    unsure: the range may not be right for these jaws (check_gap), so it can't rule the part out."""
    g = math.floor(width / 2.0 / step + 1e-9) * step or width / 2.0
    if clamp and not (unsure and clamp[0] >= width - 1e-9):
        lo, hi = clamp
        room = 0.1 if hi - lo > 0.2 else 0.0
        if g < lo + room:
            g = lo + room
            if width - g < 2.0 * MIN_BITE:            # narrow part: every bit of jaw counts
                g = lo
        g = min(g, hi - room)
    return g


def check_gap(gap, width=None, clamp=None, fmt=None, auto=True, unsure=False):
    """(error, warning) for a jaw gap, each None when fine. width: the part across the jaws.
    auto: typing 0 lets QuickStack pick the gap (Build Job, not Soft Jaws).
    unsure: the range may not be right for these jaws (library.range_note), so a gap outside it is a
    warning: jaws already cut at that gap must still build."""
    fmt = fmt or (lambda cm: '{:.1f} mm'.format(cm * 10))
    or_auto = ', or 0 to let QuickStack pick it.' if auto else '.'
    outside = None
    if unsure and clamp:
        if not (clamp[0] - 1e-6 <= gap <= clamp[1] + 1e-6):
            outside = ('Jaw gap {} is outside the vise\'s clamping range ({} to {}), but that range may be wrong for '
                       'these jaws. Check that they really open to it.'.format(fmt(gap), fmt(clamp[0]), fmt(clamp[1])))
        clamp = None
    if width is not None and clamp and clamp[0] >= width - 1e-9:
        return ('the part is {} across the jaws, but this stack\'s jaws only close to {}, so there is no jaw to '
                'cut into. Pick another stack, or turn the part.'.format(fmt(width), fmt(clamp[0])), None)
    if clamp and not (clamp[0] - 1e-6 <= gap <= clamp[1] + 1e-6):
        return ('Jaw gap {} is outside what this stack\'s jaws open to ({} to {}). Type a gap in that range'
                '{}'.format(fmt(gap), fmt(clamp[0]), fmt(clamp[1]), or_auto), None)
    if width is not None and gap >= width - 1e-6:
        return ('Jaw gap {} is as wide as the part ({} across the jaws), so there is no jaw to cut into. Type a '
                'smaller gap{}'.format(fmt(gap), fmt(width), or_auto), None)
    if width is not None and (width - gap) / 2.0 < MIN_BITE - 1e-6:
        thin = 'Jaw gap {} leaves only {} of jaw under each side of the part.'.format(
            fmt(gap), fmt((width - gap) / 2.0))
        return None, '{} {}'.format(outside, thin) if outside else thin
    return None, outside


def start_gap(rec, key, built):
    """The gap a job already has for an op, or None to let QuickStack pick it: one typed in Orient
    or used by Soft Jaws, incl. jobs cut before Orient had the gap (saved with Soft Jaws only)."""
    rec = rec or {}
    if not built:
        return None                                   # New From Job: another part, another gap
    if key + '_gap' in rec:
        return rec[key + '_gap'] if rec.get(key + '_gap_set') else None
    return (rec.get('softjaw') or {}).get('opening_cm') if key == 'op2' else None


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _len(a):
    return math.hypot(a[0], a[1])


def _unit(a):
    n = _len(a)
    return (a[0] / n, a[1] / n) if n > 1e-12 else (0.0, 0.0)


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _rev(seg):
    s, e, ts, te = seg
    return (e, s, (-te[0], -te[1]), (-ts[0], -ts[1]))


def chain(segments):
    """Order segments head to tail (reversing any that run backwards) into one closed loop."""
    segs = list(segments)
    if not segs:
        return []
    out = [segs.pop(0)]
    while segs:
        tail = out[-1][1]
        for k, sg in enumerate(segs):
            if _len(_sub(sg[0], tail)) < TOL:
                out.append(segs.pop(k))
                break
            if _len(_sub(sg[1], tail)) < TOL:
                out.append(_rev(segs.pop(k)))
                break
        else:
            raise ValueError('Profile loop is not closed.')
    return out


def _bulge_area(seg):
    """Signed area between a segment's chord and the segment itself, treating a curved segment as
    a circular arc fitted to its end tangents (0 for a straight line). Positive when the segment
    bows out to the right of its chord, which is outward on a counter-clockwise loop."""
    s, e, ts, _ = seg
    chord = _sub(e, s)
    c = _len(chord)
    t = _unit(ts)
    if c < TOL or _len(t) < 1e-12:
        return 0.0
    theta = 2.0 * math.atan2(_cross(t, chord), t[0] * chord[0] + t[1] * chord[1])
    if abs(theta) < 1e-9:
        return 0.0
    r = c / (2.0 * math.sin(abs(theta) / 2.0))
    return 0.5 * r * r * (theta - math.sin(theta))


def signed_area(loop, samples=8):
    """Signed area of the loop (positive = counter-clockwise): the polygon through the segment
    ends plus each curved segment's bulge, so outlines made mostly of arcs (a D, a slot) get the
    right winding. (samples is unused; kept for callers.)"""
    pts = [sg[0] for sg in loop]
    a = 0.0
    for k in range(len(pts)):
        x0, y0 = pts[k]
        x1, y1 = pts[(k + 1) % len(pts)]
        a += x0 * y1 - x1 * y0
    return a / 2.0 + sum(_bulge_area(sg) for sg in loop)


def chain_points(segments):
    """chain() for segments that carry sample points: (start, end, t0, t1, points).
    Returns (chained 4-tuples, the outline's points in travel order). The points follow the
    outline itself, so concave shapes (L, U, notches) come out right."""
    segs = list(segments)
    if not segs:
        return [], []

    def rev5(sg):
        return _rev(sg[:4]) + (list(reversed(sg[4])),)

    out = [segs.pop(0)]
    while segs:
        tail = out[-1][1]
        for k, sg in enumerate(segs):
            if _len(_sub(sg[0], tail)) < TOL:
                out.append(segs.pop(k))
                break
            if _len(_sub(sg[1], tail)) < TOL:
                out.append(rev5(segs.pop(k)))
                break
        else:
            raise ValueError('Profile loop is not closed.')
    pts = []
    for sg in out:
        for q in sg[4]:
            if not pts or _len(_sub(q, pts[-1])) > TOL:
                pts.append(tuple(q))
    if len(pts) > 1 and _len(_sub(pts[0], pts[-1])) < TOL:
        pts.pop()
    return [sg[:4] for sg in out], pts


def inside(pt, poly):
    """Even-odd test: is pt inside the polygon (points in outline order)?"""
    x, y = pt
    result = False
    for k in range(len(poly)):
        x0, y0 = poly[k - 1]
        x1, y1 = poly[k]
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            result = not result
    return result


def reliefs(loop, radius, part_inside=True):
    """Relief circle centres for the sharp convex corners of a part outline.

    loop: chained segments. part_inside: the part is inside this loop (an outer outline). For a
    hole in the part (inner loop) the part is outside, and its corners push into the jaw the other
    way; holes are normally not cut at all, so callers pass only outer loops."""
    if len(loop) < 2:
        return []
    ccw = signed_area(loop) > 0
    out = []
    for k in range(len(loop)):
        a, b = loop[k - 1], loop[k]
        corner = b[0]
        t_in, t_out = _unit(a[3]), _unit(b[2])
        turn = _cross(t_in, t_out)
        angle = math.degrees(math.asin(max(-1.0, min(1.0, abs(turn)))))
        dot = t_in[0] * t_out[0] + t_in[1] * t_out[1]
        if dot > 0 and angle < SHARP_DEG:
            continue                                    # smooth / tangent: nothing to relieve
        # Convex for the part when the outline turns toward the part (left on a CCW loop).
        convex = (turn > 0) == ccw if part_inside else (turn > 0) != ccw
        if not convex:
            continue
        # Dog-bone: the tool centre sits on the bisector INSIDE the pocket, one radius from the tip,
        # so the tool's edge reaches the very tip and undercuts both walls near the corner.
        in_dir = _unit((-t_in[0] + t_out[0], -t_in[1] + t_out[1]))
        if _len(in_dir) < 1e-9:                         # 180-degree turn: point straight in
            in_dir = _unit((-t_in[1], t_in[0])) if ccw else _unit((t_in[1], -t_in[0]))
        out.append((corner[0] + in_dir[0] * radius, corner[1] + in_dir[1] * radius))
    return out


def _line_hit(p, u, q, v):
    """Intersection of the lines p + t u and q + s v (None if parallel)."""
    den = _cross(u, v)
    if abs(den) < 1e-12:
        return None
    t = _cross(_sub(q, p), v) / den
    return (p[0] + u[0] * t, p[1] + u[1] * t)


def drilled_circle(half, mill_r, past):
    """(centre's distance in from the corner tip, radius, reach along each wall) of a drilled relief.

    half: half the part corner's angle (radians). An end mill of radius mill_r stops where it touches both
    walls, mill_r / tan(half) from the tip. The circle passes `past` beyond that point on each wall and
    `past` beyond the tip, so the mill never runs into the corner and the walls keep more length."""
    reach = mill_r / math.tan(half) + past
    s = (reach * reach - past * past) / (2.0 * (past + reach * math.cos(half)))
    return s, s + past, reach


def square_drill(tool_d, past):
    """Diameter of the drilled relief at a square corner."""
    return 2.0 * drilled_circle(math.pi / 4.0, tool_d / 2.0, past)[1]


def start_depth(saved, past, default=0.635):
    """(depth, level picked) Soft Jaws opens with. The depth is to the part's lowest point, and a level picked is
    told by how far above that it ends (Level.below). past: how far the part goes on below its biggest flat face:
    jaws cut before 0.59.3 had both measured from that face ('depth_cm'), and keep the part where it was."""
    saved = saved or {}
    pick = saved.get('sits_below_cm')
    if 'tip_depth_cm' in saved:
        return saved['tip_depth_cm'], pick
    return saved.get('depth_cm', default) + past, None if pick is None else pick - past


def start_style(saved, default):
    """The relief style Soft Jaws opens with: this job's, else the default. Jaws cut before there was a
    choice were cut with RELIEF_MILL and keep it."""
    style = saved.get('relief_style') or (RELIEF_MILL if saved else default)
    return style if style in dict(RELIEF_LABELS) else RELIEF_MILL


def corner_reliefs(loop, tool_d, style=RELIEF_MILL, clearance=0.0):
    """[(centre, radius, [cusp, cusp])] for a part outline, for a relief end mill of diameter tool_d."""
    if style == RELIEF_DRILLED:
        # Each corner has its own radius: the circle goes through its own cusps.
        return [(c, _len(_sub(cusps[0], c)), cusps)
                for c, cusps in relief_details(loop, tool_d / 2.0, clearance=clearance, drilled=True)]
    r = relief_radius(tool_d)
    return [(c, r, cusps) for c, cusps in relief_details(loop, r, clearance=clearance)]


def relief_details(loop, radius, part_inside=True, clearance=0.0, drilled=False):
    """Dog-bones with the points where each one breaks through the pocket walls (the cusps to
    fillet): [(centre, [cusp, cusp])]. Sharp corners as in reliefs(); rounded corners of the part
    whose radius is smaller than the tool's are treated as sharp, at their virtual tip.
    drilled: circles sized by drilled_circle() instead of `radius`."""
    out = []
    if len(loop) < 1:
        return out
    ccw = signed_area(loop) > 0

    def bone(tip, w_in, w_out):
        # w_in: direction back along the incoming wall (away from the tip); w_out: along the outgoing.
        in_dir = _unit((w_in[0] + w_out[0], w_in[1] + w_out[1]))
        if _len(in_dir) < 1e-9:
            in_dir = _unit((-w_in[1], w_in[0])) if ccw else _unit((w_in[1], -w_in[0]))
        half = math.acos(max(-1.0, min(1.0, w_in[0] * w_out[0] + w_in[1] * w_out[1]))) / 2.0
        if drilled and math.degrees(2.0 * half) >= DRILL_MIN_DEG:
            s, _, reach = drilled_circle(half, radius, clearance)
            out.append(((tip[0] + in_dir[0] * s, tip[1] + in_dir[1] * s),
                        [(tip[0] + w[0] * reach, tip[1] + w[1] * reach) for w in (w_in, w_out)]))
            return
        # The relief clears the part's corner by `clearance`: its edge passes beyond the tip.
        dist = max(radius - clearance, 0.25 * radius)
        c = (tip[0] + in_dir[0] * dist, tip[1] + in_dir[1] * dist)
        cusps = []
        cd = (c[0] - tip[0], c[1] - tip[1])
        for w in (w_in, w_out):
            # Where the relief circle crosses the wall running from the tip along w.
            b = w[0] * cd[0] + w[1] * cd[1]
            disc = b * b - (cd[0] ** 2 + cd[1] ** 2) + radius * radius
            d = b + math.sqrt(max(0.0, disc))
            cusps.append((tip[0] + w[0] * d, tip[1] + w[1] * d))
        out.append((c, cusps))

    def convex(turn):
        return (turn > 0) == ccw if part_inside else (turn > 0) != ccw

    # Sharp corners between segments.
    for k in range(len(loop)):
        a, b = loop[k - 1], loop[k]
        t_in, t_out = _unit(a[3]), _unit(b[2])
        turn = _cross(t_in, t_out)
        dot = t_in[0] * t_out[0] + t_in[1] * t_out[1]
        angle = math.degrees(math.asin(max(-1.0, min(1.0, abs(turn)))))
        if (dot > 0 and angle < SHARP_DEG) or not convex(turn):
            continue
        bone(b[0], (-t_in[0], -t_in[1]), t_out)
    # Rounded corners tighter than the tool: one segment that turns, with a small radius.
    for sg in loop:
        s0, e0 = sg[0], sg[1]
        ts, te = _unit(sg[2]), _unit(sg[3])
        turn = _cross(ts, te)
        theta = math.atan2(turn, ts[0] * te[0] + ts[1] * te[1])
        if abs(math.degrees(theta)) < SHARP_DEG or not convex(turn):
            continue
        chord = _len(_sub(e0, s0))
        if chord < 1e-9:
            continue
        rho = chord / (2.0 * math.sin(abs(theta) / 2.0))
        if rho >= radius:
            continue                                     # the tool fits this radius as it is
        tip = _line_hit(s0, ts, e0, te)
        if tip is None:
            continue
        bone(tip, (-ts[0], -ts[1]), te)
    return out


def relief_radius(tool_d, room=0.0102):
    """Relief circle radius for a tool: half the tool plus a little room (.004" total by default)
    so the tool fits the relief without rubbing."""
    return (tool_d + room) / 2.0


LEVEL_CLEAR = 0.0254  # cm (.010"): room around and under the levels the part doesn't sit on
MIN_WALL = 0.254      # cm (.100"): a sitting level with a shorter wall than this can't hold the part by itself
LEDGE = 0.0127        # cm (.005"): a step narrower than this doesn't start a new level (a chamfer, a fillet)
EDGE = 0.001          # cm: how far inside a change of shape the part is sliced (right on it is ambiguous)
LOOKS = 3             # evenly spaced looks at the part besides every change of shape, for free-form walls that bulge
FIT = 0.0005          # cm: an outline this close to another one's wall counts as on it


def _stops(a, b, n, changes):
    """Depths to slice the part at between a and b: just inside both ends of every stretch between
    two changes of shape (so a thin flange can't be missed, and a sloped wall is seen at its
    widest), plus the middles of n even bands for curved walls."""
    ends = [a]
    for c in sorted(changes):
        if ends[-1] + 4 * EDGE < c < b - 4 * EDGE:
            ends.append(c)
    ends.append(b)
    out = []
    for lo, hi in zip(ends, ends[1:]):
        out += [lo + EDGE, hi - EDGE] if hi - lo > 4 * EDGE else [(lo + hi) / 2.0]
    for k in range(n):
        d = a + (b - a) * (k + 0.5) / n
        if all(abs(d - e) > EDGE for e in ends):          # not right on a change
            out.append(d)
    out.sort()
    return [d for k, d in enumerate(out) if k == 0 or d - out[k - 1] > 1e-9], ends


def levels(d_main, d_tip, slices, boss_slices=None, clearance=0.0254, changes=()):
    """Pocket levels in depth from the jaw top (cm, positive into the jaw).

    d_main: the part's main resting face; d_tip: the deepest point of the part (a boss on its
    bottom), equal to d_main when there is none. changes: depths where the part's shape changes.
    Returns [(d_section, d_floor)]: cut the outline found at d_section from the jaw top down to
    d_floor. The main band floors exactly on the resting face (zero clearance); a boss goes deeper:
    each outline down to where the next one takes over, with `clearance` under its steps and tip."""
    if d_main <= 1e-6:
        raise ValueError('The part does not reach into the jaws.')
    out = [(d, d_main) for d in _stops(0.0, d_main, max(1, slices), changes)[0]]
    if d_tip - d_main > 1e-4:
        stops, ends = _stops(d_main, d_tip, max(1, boss_slices or slices), changes)
        for k, d in enumerate(stops):
            step = min(e for e in ends if e > d)
            nxt = stops[k + 1] if k + 1 < len(stops) else step
            out.append((d, nxt if nxt < step else step + clearance))
    return out


def _off(pt, poly):
    """Distance from pt to the polygon's outline."""
    best = float('inf')
    for k in range(len(poly)):
        a, b = poly[k - 1], poly[k]
        d = _sub(b, a)
        n = d[0] * d[0] + d[1] * d[1]
        t = 0.0 if n < 1e-18 else max(0.0, min(1.0, ((pt[0] - a[0]) * d[0] + (pt[1] - a[1]) * d[1]) / n))
        best = min(best, math.hypot(a[0] + t * d[0] - pt[0], a[1] + t * d[1] - pt[1]))
    return best


def covers(big, small, tol=FIT):
    """Is the outline `small` nowhere outside the outline `big` (both point lists)?"""
    for k in (0, 1):
        if (min(p[k] for p in small) < min(p[k] for p in big) - tol or
                max(p[k] for p in small) > max(p[k] for p in big) + tol):
            return False
    if not all(inside(p, big) or _off(p, big) <= tol for p in small):
        return False
    # A notch in big narrower than small's points are apart shows as big's own points inside small.
    return not any(inside(p, small) and _off(p, small) > tol for p in big)


def needed(sections):
    """Which sections have to be cut. sections: [(outer outlines, floor)], outlines as point lists.
    One whose outlines all lie inside others cut at least as deep adds nothing but needless corner
    reliefs in the pocket's walls. A section without outlines couldn't be judged: it's kept.
    Returns their indexes, in order."""
    def size(poly):
        return abs(sum(_cross(poly[k - 1], poly[k]) for k in range(len(poly)))) / 2.0

    order = sorted(range(len(sections)), key=lambda i: (-sections[i][1], -sum(size(q) for q in sections[i][0]), i))
    keep, cut = [], []                                  # cut: outlines already in, deepest first
    for i in order:
        polys = sections[i][0]
        if polys and all(any(covers(b, q) for b in cut) for q in polys):
            continue
        keep.append(i)
        cut += polys
    return sorted(keep)


def _part_levels(plan, polys, d_tip):
    """The part's levels, from the jaw top down: [(first section, last section, depth it ends at)].
    A new one starts where something sticks out and stops (a ledge facing into the jaws). Getting wider
    further down, a chamfer and a sloped wall all stay in the same level: nothing can rest there."""
    out, first = [], 0
    for k in range(len(plan) - 1):
        d, nxt = plan[k][0], plan[k + 1][0]
        if nxt - d > 2.5 * EDGE:
            continue                                    # the same stretch: no ledge in between
        if not all(any(covers(b, q, LEDGE) for b in polys[k + 1]) for q in polys[k]):
            out.append((first, k, (d + nxt) / 2.0))
            first = k + 1
    out.append((first, len(plan) - 1, d_tip))
    return out


# What one_level decided. plan: [(d_section, d_floor, sits)]. depth: how deep the part sits. reach: how far that
# level goes into the jaw it reaches least (None: not known). biggest: it's the level of the biggest flat face in the jaws.
# missing: the level picked isn't there any more, so this is the automatic one. wall: height of the wall it locates on.
Sits = collections.namedtuple('Sits', 'plan depth reach biggest missing wall')
# A level the part can sit on. below: where it ends, from the part's lowest point (0, or negative: above it), which
# stays the same when the depth changes. outlines: at its end. sits: it's the automatic one.
Level = collections.namedtuple('Level', 'depth below reach outlines sits')


def _holding(plan, polys, d_main, d_tip, reach):
    """(levels from _part_levels, index of d_main's, {index: reach} of those the part can sit on, the automatic one)."""
    found = _part_levels(plan, polys, d_tip)
    main = next((i for i, lv in enumerate(found) if lv[2] >= d_main - 2 * EDGE), len(found) - 1)
    holds = {}
    for i, (_, last, _) in enumerate(found):
        deeper = [b for q in polys[last + 1:] for b in q]
        left = [q for q in polys[last] if not any(covers(b, q, LEDGE) for b in deeper)]
        if left:                                        # else deeper levels cut all of it away
            holds[i] = reach(left) if reach else float('inf')
    near = sorted(holds, key=lambda i: (abs(i - main), -i))
    auto = next((i for i in near if holds[i] >= MIN_BITE), None)
    return found, main, holds, max(near, key=lambda i: holds[i]) if auto is None else auto


def level_list(plan, polys, d_main, d_tip, reach=None):
    """The levels the part can sit on, from the jaw top down, to pick from."""
    found, _, holds, auto = _holding(plan, polys, d_main, d_tip, reach)
    return [Level(found[i][2], found[i][2] - d_tip, holds[i] if reach else None, polys[found[i][1]], i == auto)
            for i in sorted(holds)]


def find_level(belows, pick):
    """Index of the level picked before (its `below`), or None when there isn't one there."""
    near = [k for k, b in enumerate(belows) if pick is not None and abs(b - pick) <= LEDGE]
    return min(near, key=lambda k: abs(belows[k] - pick)) if near else None


def one_level(plan, polys, d_main, d_tip, clearance=LEVEL_CLEAR, reach=None, pick=None):
    """Let the part sit and locate on one level only. plan: from levels(), polys: each section's outlines.

    Automatic: the level that ends at the resting face d_main (or goes on past it: the rim around a
    hollow underside). One that deeper levels cut away, or that doesn't reach MIN_BITE into both jaws,
    can't hold the part: then it's the nearest level that can. When its wall is shorter than MIN_WALL
    the level above it locates too. reach(outlines): how far they go into the jaw they reach least.
    pick: the `below` of the level the user picked. That one is used as it is, and by itself.
    The sitting level's outlines go down to exactly where it ends; the others `clearance` past their end.
    Returns a Sits."""
    found, main, holds, sit = _holding(plan, polys, d_main, d_tip, reach)
    usable = sorted(holds)
    k = find_level([found[i][2] - d_tip for i in usable], pick)
    picked = k is not None
    if picked:
        sit = usable[k]
    end, top = found[sit][2], sit                       # top: the first level that is cut to size
    wall = lambda: end - (found[top - 1][2] if top else 0.0)
    while top > 0 and not picked and wall() < MIN_WALL - 1e-6:
        top -= 1
    out = []
    for i, (a, b, stop) in enumerate(found):
        for d, floor in plan[a:b + 1]:
            if top <= i <= sit:
                floor = end
            elif i < top:
                floor = min(stop + clearance, end)
            elif d < d_main:
                floor = stop + clearance
            out.append((d, floor, top <= i <= sit))
    return Sits(out, end, holds[sit] if reach else None, sit == main, pick is not None and not picked, wall())


def plan_cuts(outlines, d_main, d_tip, changes, axial, on_floor, reach=None, pick=None):
    """(plan, Sits, heights looked at): what the pocket is cut from, [(d_section, d_floor, sits)]. outlines(d): the
    part's outlines at a depth. on_floor: False on parallels, where every section is cut right through (Sits is None)."""
    plan = levels(d_main, d_tip, LOOKS, clearance=axial, changes=changes)
    looked = len(plan)
    polys = [outlines(d) for d, _ in plan]
    sits = None
    if on_floor:
        sits = one_level(plan, polys, d_main, d_tip, axial, reach, pick)
        plan = sits.plan
    else:
        # Whatever a section's floor is: the widest outline locates.
        plan = [(d, 0.0, True) for d, _ in plan]
    return [plan[i] for i in needed([(p, f) for p, (_, f, _) in zip(polys, plan)])], sits, looked


def jaw_gap(spans):
    """(lo, hi): the open space between the jaws, from each jaw's (start, end) across them. None when
    they aren't on two sides of it."""
    if len(spans) < 2:
        return None
    mid = (min(a for a, _ in spans) + max(b for _, b in spans)) / 2.0
    near = [b for a, b in spans if (a + b) / 2.0 < mid]
    far = [a for a, b in spans if (a + b) / 2.0 > mid]
    if not near or not far or max(near) > min(far) + 1e-6:
        return None
    return max(near), min(far)


def reach_into(polys, axis, gap):
    """How far the outlines go over the jaw they reach least (negative: they stop short of it).
    axis: the direction across the jaws, gap: from jaw_gap()."""
    at = [p[0] * axis[0] + p[1] * axis[1] for q in polys for p in q]
    return min(gap[0] - min(at), max(at) - gap[1])


def box_point(centers, sizes, axes, top):
    """The top (or bottom) center of several boxes together, as a point in the job. centers: each box's center,
    sizes: its size along each of axes (X, Y, Z)."""
    dot = lambda a, b: sum(p * q for p, q in zip(a, b))
    lo = [min(dot(c, a) - s[k] / 2.0 for c, s in zip(centers, sizes)) for k, a in enumerate(axes)]
    hi = [max(dot(c, a) + s[k] / 2.0 for c, s in zip(centers, sizes)) for k, a in enumerate(axes)]
    at = ((lo[0] + hi[0]) / 2.0, (lo[1] + hi[1]) / 2.0, hi[2] if top else lo[2])
    return tuple(sum(v * a[k] for v, a in zip(at, axes)) for k in range(3))


def jaws_in_wcs(origin, x, z, boxes):
    """(X, Y, Z) a zero reads at the middle of the jaws and the top of them: what to enter when touching off the
    jaws. origin, x, z: the zero and its axes, boxes: each jaw's (min, max) corners. All in the job, cm."""
    y = (z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0])
    at = [[sum((p[k] - origin[k]) * axis[k] for k in range(3)) for p in
           ((a[0], b[1], c[2]) for lo, hi in boxes for a in (lo, hi) for b in (lo, hi) for c in (lo, hi))]
          for axis in (x, y, z)]
    return (min(at[0]) + max(at[0])) / 2.0, (min(at[1]) + max(at[1])) / 2.0, max(at[2])


def touch_off(offset, at, unit, per_cm):
    """(text for the message, line for the setup's notes) on setting OP 2's zero off the jaws. offset: 'G55',
    at: from jaws_in_wcs(), per_cm: how many of `unit` in a cm."""
    places = 3 if unit == 'mm' else 4
    x, y, z = ('{:.{}f}'.format(round(v * per_cm, places) + 0.0, places) for v in at)
    where = 'level with' if float(z) == 0 else '{} {} {}'.format(z.lstrip('-'), unit, 'above' if float(z) < 0 else 'BELOW')
    return ('⚠ its zero is the same point as OP 2\'s ({}): {} the top of the jaws. Set {} once for both. Off the jaws: '
            'top of the jaws = Z{}, middle of both jaws = X{} Y{}.'.format(offset, where, offset, z, x, y),
            '{} AS OP 2. JAW TOPS Z{}, JAW MIDDLE X{} Y{} {}'.format(offset, z, x, y, unit.upper()))


def part_corners_only(circles, part_circles, clearance):
    """Of a widened outline's reliefs, those at a corner of the part. Where a widened outline meets the wall
    the part locates on it has a small step of its own, and no part corner goes there. part_circles: the
    reliefs of the outline before it was widened."""
    far = 4.0 * clearance + 0.005
    return [c for c in circles if any(_len(_sub(c[0], o[0])) <= far for o in part_circles)]


def resting_face(faces, exposed):
    """The face the part rests on: the one with the most area that can touch the pocket floor.
    faces: [(area, z)]; exposed(k): the share (0..1) of face k with no part deeper below it, which
    is slow to find, so only asked while it can matter. Returns z, or None."""
    best, z = 0.0, None
    for k in sorted(range(len(faces)), key=lambda k: -faces[k][0]):
        if faces[k][0] <= best:
            break
        a = faces[k][0] * exposed(k)
        if a > best:
            best, z = a, faces[k][1]
    return z
