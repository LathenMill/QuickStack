"""Soft jaw pocket rules. No Fusion dependency.

The pocket is the part's outline with zero clearance. The only extra material removed is a relief
circle at every sharp corner of the part that pushes into the jaw (a convex corner of the part's
outline), so an end mill of the relief size can reach the corner tip: the circle has the tool's
radius and its centre sits on the corner's bisector, outside the part, one radius from the tip.

Loops are lists of segments (start, end, tangent_at_start, tangent_at_end) in 2D, tangents
pointing in the direction of travel from start to end.
"""

import math

TOL = 1e-5            # cm, endpoint matching
SHARP_DEG = 5.0       # corners turning less than this are treated as smooth (tangent)


MIN_BITE = 0.254      # cm (.100"): least jaw under each side of the part before Orient warns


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
    auto: typing 0 lets QuickStack pick the gap (Orient Part, not Soft Jaws).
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


def relief_details(loop, radius, part_inside=True, clearance=0.0):
    """Dog-bones with the points where each one breaks through the pocket walls (the cusps to
    fillet): [(centre, [cusp, cusp])]. Sharp corners as in reliefs(); rounded corners of the part
    whose radius is smaller than the tool's are treated as sharp, at their virtual tip."""
    out = []
    if len(loop) < 1:
        return out
    ccw = signed_area(loop) > 0

    def bone(tip, w_in, w_out):
        # w_in: direction back along the incoming wall (away from the tip); w_out: along the outgoing.
        in_dir = _unit((w_in[0] + w_out[0], w_in[1] + w_out[1]))
        if _len(in_dir) < 1e-9:
            in_dir = _unit((-w_in[1], w_in[0])) if ccw else _unit((w_in[1], -w_in[0]))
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


def levels(d_main, d_tip, slices, boss_slices=None, clearance=0.0254):
    """Pocket levels in depth from the jaw top (cm, positive into the jaw).

    d_main: the part's main resting face; d_tip: the deepest point of the part (a boss on its
    bottom), equal to d_main when there is none. Returns [(d_section, d_floor)]: cut the outline
    found at d_section from the jaw top down to d_floor. The main band floors exactly on the
    resting face (zero clearance); a boss gets a second, deeper level with `clearance` under it."""
    if d_main <= 1e-6:
        raise ValueError('The part does not reach into the jaws.')
    out = []
    n = max(1, slices)
    for k in range(n):
        a, b = d_main * k / n, d_main * (k + 1) / n
        out.append(((a + b) / 2.0, d_main))
    if d_tip - d_main > 1e-4:
        m = max(1, boss_slices or n)
        for k in range(m):
            a = d_main + (d_tip - d_main) * k / m
            b = d_main + (d_tip - d_main) * (k + 1) / m
            out.append(((a + b) / 2.0, b + (clearance if k == m - 1 else 0.0)))
    return out
