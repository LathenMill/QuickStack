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


def on_face(point, face_point, up):
    """point moved straight up or down (along up) to the height of a level face: the face a
    jaw sits on fixes the mount's height, whatever edges were clicked for its position."""
    u = _unit(up)
    dh = om.dot(om.sub(face_point, point), u)
    return tuple(point[k] + u[k] * dh for k in range(3))


def rest_up(rest, flips=False):
    """Up from a 'sits on' face: (face point, outward normal). A jaw's bottom face points down,
    so its up is the other way (flips=True). The face must be level."""
    n = _unit(rest[1])
    return om.neg(n) if flips else n


def _rest(picks, up):
    """The 'sits on' face as (point, normal) checked level with up, or None."""
    rest = picks.get('rest')
    if rest is None:
        return None
    if abs(om.dot(_unit(rest[1]), up)) < 0.999:
        raise RigError('The face it sits on must be flat and level (square to Up). Pick the flat face '
                       'the jaw rests on, not a side or a chamfer.')
    return rest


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


# Rig's Jaws mount on choices for a vise (saved on the design as QuickStack / jaws_on).
ON_VISE, ON_CARRIER2, ON_CARRIERS = 'vise', 'carrier2', 'carriers'


def carrier_warnings(jaws_on, has_carrier, centering):
    """Register warnings when a vise's Sliding carrier / Both jaws move don't fit how it was rigged."""
    if jaws_on != ON_CARRIERS:
        return []
    out = []
    if not has_carrier:
        out.append('Rigged with both jaws on separate carriers: pick the carrier as Sliding carrier '
                   '(register the carrier first), or stacks show the jaws with nothing under them.')
    if not centering:
        out.append('Rigged with both jaws on separate carriers (self-centering): tick Both jaws move, '
                   'or jaw 1 and its carrier stay put while only jaw 2 closes.')
    return out


def vise_origin_rig_makes(name):
    """True for the vise origins Rig itself creates and may remove on a re-rig: the A and R jaw
    seats 1 and 2, and the slide surface. Seats for other positions (e.g. B, added by hand) are
    never Rig's to remove."""
    if name == nm.SLIDE:
        return True
    seats = nm.jaw_seats([name])
    return bool(seats) and set(seats) <= {'A', 'R'} and all(n in (1, 2) for v in seats.values() for n in v)


# Seats made for a vise whose jaws both ride on carrier files: this far either side of FM_Center.
CARRIER_SEAT_CM = 2.5


def carrier_seats(center, x_dir, travel, up):
    """Jaw 1 and jaw 2 mount points for a vise whose jaws both ride on carrier files: either side
    of center (already at the jaws' height) along the jaw travel. The travel is X along, or the
    vise axis square to it when the travel edge runs across X along. Jaw 1 is on the + side of
    that axis in the vise's own frame, so it doesn't depend on which way an edge was drawn."""
    a = flat(x_dir, up)
    b = om.cross(_unit(up), a)
    axis_ = a
    if travel is not None:
        t = flat(travel, up)
        axis_ = a if abs(om.dot(t, a)) >= abs(om.dot(t, b)) else b
    return [tuple(center[k] + sgn * CARRIER_SEAT_CM * axis_[k] for k in range(3)) for sgn in (1.0, -1.0)]


def plan(kind, picks, pattern='96', reversible=False):
    """FM_ origins to create: {name: (origin, x, z)}.

    picks: 'up' (vector), 'x' (vector) and, by kind,
      plate:   mount, wcs, receivers [points]
      adapter: mount, wcs, spots [points] (none: one Center spot at the top-face centre)
      vise:    stud, center, seat1, seat2, rest (optional); or seat1 + ways (jaw 2 on a carrier
               file); or carriers=True + rest, travel (optional) (both jaws on carrier
               files: no seat picks)
      jaw:     bolt, grip, grip_rev (optional), rest (optional)
      carrier: bolt (position A), face_normal, bolt_b (optional, position B), slide (optional),
               rest (optional)

    rest: (point, outward normal) of the level face where the jaw and what it bolts to touch: the
    vise's jaw seat face, the carrier's top face, the jaw's bottom face. When given, every jaw mount
    (seats, carrier mounting points, the jaw's bolt) is moved up or down onto that face, so all
    three files meet at the same height however the screw holes or key edges were clicked.
      fixture: mount, stud (optional)
    """
    up, x = _unit(picks['up']), picks.get('x') or picks.get('face_normal')
    out = {}
    rest = _rest(picks, up) if kind in (nm.VISE, nm.HARD_JAW, nm.SOFT_JAW, nm.CARRIAGE) else None
    on_rest = (lambda p: on_face(p, rest[0], up)) if rest is not None else (lambda p: tuple(p))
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
        if picks.get('carriers'):
            # Both jaws ride on separate carrier files (self-centering): the seats go on the centre
            # line through FM_Center at the height of the face the jaws sit on. Where they sit along
            # the travel doesn't matter: a self-centering stack slides each jaw to the stock width
            # measured from the centre, and the carriers follow the jaws.
            if rest is None:
                raise RigError('Pick the face the jaws sit on (Jaws sit on): with both jaws on separate '
                               'carriers it sets the jaws\' height.')
            seats = [(n, p) for n, p in zip((1, 2), carrier_seats(on_rest(picks['center']), x,
                                                                 picks.get('travel'), up))]
        else:
            keys = ((1, 'seat1'),) if picks.get('ways') is not None else ((1, 'seat1'), (2, 'seat2'))
            seats = [(n, on_rest(picks[key])) for n, key in keys]
        for n, p in seats:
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
        out[nm.BOLT] = (on_rest(picks['bolt']), xj, up)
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
        out[nm.BOLT] = (on_rest(picks['bolt']), xc, up)
        if picks.get('bolt_b') is not None:
            # Second jaw position on the carrier: same facing, other screw holes.
            out[nm.carrier_bolt_name('B')] = (on_rest(picks['bolt_b']), xc, up)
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
