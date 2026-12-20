"""Rig: turn the user's picks into FM_ joint origin frames. No Fusion dependency.

Every origin gets Z = the picked "up" direction and an X from the picked X edge (projected flat),
except where the convention fixes X: vise seats point X toward the vise centre, and a jaw's bolt
and grip point X from the bolt toward the grip.
"""

from . import orient as om
from . import names as nm


class RigError(ValueError):
    pass


def _unit(v):
    return om.unit(v)


def flat(v, up):
    """v with its component along up removed, normalised."""
    p = om.sub(v, om.scale(up, om.dot(v, up)))
    if om.length(p) < 1e-9:
        raise RigError('The X direction runs straight up and down. Pick an edge that lies flat.')
    return _unit(p)


def frame(point, x, up):
    """(origin, x, z) for an FM_ origin."""
    return (tuple(point), flat(x, up), _unit(up))


def toward(src, dst, up, fallback_x):
    """X from src toward dst, flattened; fallback_x if they coincide in plan."""
    d = om.sub(dst, src)
    d = om.sub(d, om.scale(up, om.dot(d, up)))
    if om.length(d) < 1e-6:
        return flat(fallback_x, up)
    return _unit(d)


def plane_line(p1, n1, p2, n2):
    """Line where two planes meet: (point, direction)."""
    d = om.cross(n1, n2)
    if om.length(d) < 1e-9:
        raise RigError('Those two faces are parallel, so they never meet.')
    d = _unit(d)
    # Point on both planes: solve with the third equation d . x = 0.
    a, b = om.dot(n1, p1), om.dot(n2, p2)
    n1n2 = om.dot(n1, n2)
    det = 1.0 - n1n2 * n1n2
    c1 = (a - b * n1n2) / det
    c2 = (b - a * n1n2) / det
    point = tuple(c1 * n1[k] + c2 * n2[k] for k in range(3))
    return point, d


def closest_on_line(point, line_point, line_dir):
    t = om.dot(om.sub(point, line_point), line_dir)
    return tuple(line_point[k] + line_dir[k] * t for k in range(3))


def grip_from_faces(top, flank):
    """Dovetail grip: where the jaw top plane meets the 45-degree face, at the middle of the face.

    top, flank: (centroid, outward normal)."""
    line_p, line_d = plane_line(top[0], top[1], flank[0], flank[1])
    return closest_on_line(flank[0], line_p, line_d)


def position_names(points, x_dir, up):
    """Receiver names by position along X: Center / Left, Right / Left, Center, Right / P1..Pn."""
    x = flat(x_dir, up)
    order = sorted(range(len(points)), key=lambda k: om.dot(points[k], x))
    n = len(points)
    if n == 1:
        labels = ['Center']
    elif n == 2:
        labels = ['Left', 'Right']
    elif n == 3:
        labels = ['Left', 'Center', 'Right']
    else:
        labels = ['P{}'.format(k + 1) for k in range(n)]
    names = [None] * n
    for rank, k in enumerate(order):
        names[k] = labels[rank]
    return names


def receivers_from_holes(points, pattern, x_dir, up, tol=0.05):
    """Group picked holes into receivers: every 4 holes forming a pattern-size square (96 or 52 mm)
    square to X become one receiver at the square's centre. Returns centres, or None if the picks
    contain no such square (then they are taken as receiver centres)."""
    try:
        side = float(pattern) / 10.0          # mm -> cm
    except ValueError:
        return None
    x = flat(x_dir, up)
    y = om.cross(_unit(up), x)
    uv = [(om.dot(p, x), om.dot(p, y)) for p in points]

    def find(a, b):
        for k, (pu, pv) in enumerate(uv):
            if abs(pu - a) < tol and abs(pv - b) < tol:
                return k
        return None

    centres = []
    for k, (a, b) in enumerate(uv):
        others = [find(a + side, b), find(a, b + side), find(a + side, b + side)]
        if None not in others:
            quad = [points[k]] + [points[j] for j in others]
            centres.append(tuple(sum(q[i] for q in quad) / 4.0 for i in range(3)))
    return centres or None


def receivers(points, pattern, x_dir, up):
    """Receiver centres from the picks: grouped holes when they form patterns, else as picked."""
    return receivers_from_holes(points, pattern, x_dir, up) or list(points)


def _along(x_dir, target, origin, up):
    """The vise's square axis (X along, or the one square to it) that points most nearly from
    origin toward target. Works whichever straight edge of the body was picked for X along, and
    an off-centre target can't tip the result diagonally."""
    a = flat(x_dir, up)
    b = om.cross(_unit(up), a)
    d = om.sub(target, origin)
    axis_ = a if abs(om.dot(d, a)) >= abs(om.dot(d, b)) else b
    return axis_ if om.dot(d, axis_) >= 0 else om.neg(axis_)


def _on_line(point, line_point, x_dir, up):
    """point moved sideways onto the line through line_point along x_dir: keeps the point's
    height (along up) and its place along x_dir, takes line_point's sideways position."""
    x = flat(x_dir, up)
    u = _unit(up)
    d = om.sub(point, line_point)
    return tuple(line_point[k] + x[k] * om.dot(d, x) + u[k] * om.dot(d, u) for k in range(3))


def plan(kind, picks, pattern='96', reversible=False):
    """FM_ origins to create: {name: (origin, x, z)}.

    picks: 'up' (vector), 'x' (vector) and, by kind,
      plate:   mount, wcs, receivers [points]
      adapter: mount, wcs, spots [points] (none: one Center spot at the top-face centre)
      vise:    stud, center, seat1, seat2
      jaw:     bolt, grip, grip_rev (optional)
      carrier: bolt (position A), face_normal, bolt_b (optional, position B), slide (optional)
      fixture: mount, stud (optional)
    """
    up, x = _unit(picks['up']), picks.get('x') or picks.get('face_normal')
    out = {}
    # pattern None: a vise / fixture that only bolts down gets FM_Bottom instead of a stud.
    bottom = nm.BOTTOM if pattern is None else nm.stud_name(pattern)
    if pattern is None and kind in (nm.PLATE, nm.RISER):
        raise RigError('A zero-point plate or riser needs its stud pattern (96 or 52).')
    if kind == nm.PLATE:
        out[nm.PLATE_MOUNT] = frame(picks['mount'], x, up)
        out[nm.PLATE_WCS] = frame(picks['wcs'], x, up)
        recv = receivers(picks.get('receivers') or [], pattern, x, up)
        if not recv:
            raise RigError('Pick at least one receiver.')
        for name, p in zip(position_names(recv, x, up), recv):
            out[nm.receiver_name(name, pattern)] = frame(p, x, up)
    elif kind == nm.ADAPTER:
        out[nm.PLATE_MOUNT] = frame(picks['mount'], x, up)
        out[nm.PLATE_WCS] = frame(picks['wcs'], x, up)
        spots = list(picks.get('spots') or []) or [picks['wcs']]
        for name, p in zip(position_names(spots, x, up), spots):
            out[nm.spot_name(name)] = frame(p, x, up)
    elif kind == nm.VISE:
        out[bottom] = frame(picks['stud'], x, up)
        out[nm.CENTER] = frame(picks['center'], x, up)
        seats = ((1, 'seat1'),) if picks.get('ways') is not None else ((1, 'seat1'), (2, 'seat2'))
        for n, key in seats:
            p = picks[key]
            # Along the jaw travel (X along), pointed toward the vise centre: the centre only
            # picks the direction, so an off-centre click can't tip the seats sideways.
            xs = _along(x, picks['center'], p, up)
            out[nm.seat_name('A', n)] = (tuple(p), xs, up)
            if reversible:
                out[nm.seat_name('R', n)] = (tuple(p), xs, up)
        if picks.get('ways') is not None:
            # Separate carriage: the ways it slides on. X runs along the jaw travel (X along),
            # pointed at the fixed jaw; never the diagonal from a side rail to the jaw. The point
            # is moved onto the centre line through the fixed jaw's screws, keeping only the
            # ways' height and its place along the travel, so either rail can be picked.
            xw = _along(x, picks['seat1'], picks['ways'], up)
            out[nm.SLIDE] = (_on_line(picks['ways'], picks['seat1'], xw, up), xw, up)
    elif kind == nm.HARD_JAW or kind == nm.SOFT_JAW:
        xj = toward(picks['bolt'], picks['grip'], up, x)
        out[nm.BOLT] = (tuple(picks['bolt']), xj, up)
        out[nm.GRIP] = (tuple(picks['grip']), xj, up)
        if picks.get('grip_rev') is not None:
            out[nm.GRIP_REV] = (tuple(picks['grip_rev']), om.neg(xj), up)
    elif kind == nm.RISER:
        out[nm.stud_name(pattern)] = frame(picks['stud'], x, up)
        recv = receivers(picks.get('receivers') or [], pattern, x, up)
        if not recv:
            raise RigError('Pick at least one receiver on top.')
        for name, p in zip(position_names(recv, x, up), recv):
            out[nm.receiver_name(name, pattern)] = frame(p, x, up)
    elif kind == nm.CARRIAGE:
        # X points out of the jaw face (toward the fixed jaw / the part), like a vise seat.
        xc = flat(picks['face_normal'], up)
        out[nm.BOLT] = (tuple(picks['bolt']), xc, up)
        if picks.get('bolt_b') is not None:
            # Second jaw position on the carrier: same facing, other screw holes.
            out[nm.carrier_bolt_name('B')] = (tuple(picks['bolt_b']), xc, up)
        if picks.get('slide') is not None:
            # Bottom of the carriage, lined up under its own jaw screws (same centre line).
            out[nm.SLIDE] = (_on_line(picks['slide'], picks['bolt'], xc, up), xc, up)
    elif kind == nm.FIXTURE:
        out[nm.MOUNT] = frame(picks['mount'], x, up)
        if picks.get('stud') is not None:
            out[bottom] = frame(picks['stud'], x, up)
    else:
        raise RigError('Rig does not handle "{}" yet.'.format(kind))
    keys = list(out)
    errs = nm.validate(kind, keys)
    if errs:
        raise RigError('\n'.join(errs))
    return out
