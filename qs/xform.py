"""Rigid transforms and the stack layout. No Fusion dependency.

A frame is a 4x4 row-major list [[...4], ...] with column vectors: columns 0-2 are the X, Y, Z
axes and column 3 the origin, so world = M * p. Units are cm (Fusion's internal unit).

layout() works out where every piece of a stack goes, from the joint-origin frames read out of
the library files (each in its own file's coordinates):

  adapter FM_PlateMount at the world origin, axes = world (optional: an adapter plate on the
          pallet, under everything else)
  plate   FM_PlateMount at the world origin, or on the adapter's spot (FM_AP_<position>)
  holder  its FM_ZP_<pattern> stud on the plate receiver, turned by the stack rotation; with no
          plate, its bottom point (FM_Bottom or a stud) on the adapter spot or the world origin
  jaws    FM_Bolt on the seats, slid along seat X so the grips are StockY apart
  stock   FM_Stock on jaw 1's grip, centred between the jaws, Y across the jaws, Z up
"""

import math

from . import names as nm


def ident():
    return [[1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]


def frame(origin, x, y, z):
    return [[x[0], y[0], z[0], origin[0]],
            [x[1], y[1], z[1], origin[1]],
            [x[2], y[2], z[2], origin[2]],
            [0.0, 0.0, 0.0, 1.0]]


def mul(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def inv(a):
    """Inverse of a rigid transform."""
    rt = [[a[c][r] for c in range(3)] for r in range(3)]
    t = [a[r][3] for r in range(3)]
    nt = [-sum(rt[r][k] * t[k] for k in range(3)) for r in range(3)]
    return [rt[0] + [nt[0]], rt[1] + [nt[1]], rt[2] + [nt[2]], [0.0, 0.0, 0.0, 1.0]]


def trans(v):
    m = ident()
    m[0][3], m[1][3], m[2][3] = v
    return m


def rotz(deg):
    a = math.radians(deg)
    c, s = round(math.cos(a), 12), round(math.sin(a), 12)
    m = ident()
    m[0][0], m[0][1], m[1][0], m[1][1] = c, -s, s, c
    return m


def origin(m):
    return (m[0][3], m[1][3], m[2][3])


def axis(m, i):
    return (m[0][i], m[1][i], m[2][i])


def apply(m, p):
    return tuple(sum(m[r][k] * p[k] for k in range(3)) + m[r][3] for r in range(3))


def close(a, b, tol=1e-4):
    return all(abs(a[r][c] - b[r][c]) < tol for r in range(3) for c in range(4))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


class LayoutError(ValueError):
    pass


def is_turned(jaws):
    """Reversed jaws: the Reversed checkbox, or jaw position R (5th Axis 'jaws reversed')."""
    return bool(jaws.get('reversed')) or jaws.get('position') == 'R'


def carriage_bolt(position, carriage_frames):
    """The carrier's mounting point for a jaw position: FM_Bolt_<pos> when the carrier has it,
    else FM_Bolt (A, R, and vises whose own seats give the position)."""
    name = nm.carrier_bolt_name(position)
    if carriage_frames is not None and nm.find(list(carriage_frames), name) is None:
        return nm.BOLT
    return name


def vise_seat_position(position, holder_frames, carriage_frames):
    """Which of the vise's seats a jaw position uses. Its own when the vise has them; a position
    only the carrier has (FM_Bolt_B) uses the vise's A seats: the jaws are slid onto the stock
    from the seat anyway, so the position only changes where the carrier sits under the jaw."""
    if nm.find(list(holder_frames), nm.seat_name(position, 1)) is not None or carriage_frames is None:
        return position
    if nm.find(list(carriage_frames), nm.carrier_bolt_name(position)) is None:
        return position
    return nm.base_position(list(holder_frames))


def _get(frames, name, what):
    key = nm.find(list(frames), name)
    if key is None:
        raise LayoutError('{} has no joint origin {}.'.format(what, name))
    return frames[key]


def layout(stack, plate_frames, holder, holder_frames, jaw, jaw_frames, stock_w, drop=0.0,
           riser_frames=None, carriage_frames=None, adapter_frames=None):
    """Desired world transforms.

    Returns {'occ': {role: occurrence transform}, 'targets': {role: (fm_name, world frame of
    that FM origin)}, 'slide': jaw slide in cm}. Roles: adapter, plate, riser, holder, jaw1, jaw2,
    carriage1, carriage2, stock.

    stock_w is what the jaws close on (stock width, or the dovetail width for dovetail jaws);
    drop is how far the stock bottom sits below the grip (the dovetail depth, else 0).
    """
    occ, targets = {}, {}
    plate = stack.get('plate')
    off = stack.get('offsets') or {}

    # --- adapter plate: on the pallet; whatever comes next sits on its spot
    base = ident()                                      # where the next piece's bottom goes
    adapter = stack.get('adapter')
    if adapter:
        if adapter_frames is None:
            raise LayoutError('The stack has an adapter plate but its file was not read.')
        mount = _get(adapter_frames, nm.PLATE_MOUNT, 'The adapter plate')
        occ['adapter'] = inv(mount)                     # FM_PlateMount -> world origin
        targets['adapter'] = (nm.PLATE_MOUNT, ident())
        spot = mul(occ['adapter'], _get(adapter_frames, nm.spot_name(adapter.get('position')),
                                        'The adapter plate'))
        base = mul(spot, rotz(adapter.get('rotation', 0)))

    # --- plate and holder
    if plate_frames is not None:
        mount = _get(plate_frames, nm.PLATE_MOUNT, 'The plate')
        occ['plate'] = mul(base, inv(mount))            # FM_PlateMount -> world origin / adapter spot
        targets['plate'] = (nm.PLATE_MOUNT, base)
        recv_name = nm.receiver_name(plate['position'], plate['pattern'])
        recv = mul(occ['plate'], _get(plate_frames, recv_name, 'The plate'))
        stud_world = mul(recv, rotz(plate.get('rotation', 0)))
        riser = stack.get('riser')
        if riser:
            if riser_frames is None:
                raise LayoutError('The stack has a riser but its file was not read.')
            r_stud = nm.stud_name(plate['pattern'])
            occ['riser'] = mul(stud_world, inv(_get(riser_frames, r_stud, 'The riser')))
            targets['riser'] = (r_stud, stud_world)
            top = _get(riser_frames, nm.receiver_name(riser['position'], riser['pattern']), 'The riser')
            # The vise sits on the riser's receiver, turned by its own rotation on the riser.
            stud_world = mul(mul(occ['riser'], top), rotz(riser.get('rotation', 0)))
            stud_name = nm.stud_name(riser['pattern'])
        else:
            stud_name = nm.stud_name(plate['pattern'])
        occ['holder'] = mul(stud_world, inv(_get(holder_frames, stud_name, holder['name'])))
        targets['holder'] = (stud_name, stud_world)
    else:
        # No zero-point plate: the vise / fixture bolts down by its bottom point (FM_Bottom or its
        # stud origin) on the adapter's spot, or on the machine origin like a plate's FM_PlateMount.
        bottom = nm.bottom_point(list(holder_frames))
        if bottom is not None:
            occ['holder'] = mul(base, inv(holder_frames[bottom]))
            targets['holder'] = (nm.leaf(bottom), base)
        elif adapter:
            raise LayoutError('{} has no bottom point to bolt onto the adapter plate. Rig it again '
                              '(pattern "None (bolts down)" if it has no zero-point studs).'.format(
                                  holder['name']))
        else:
            occ['holder'] = ident()
            targets['holder'] = (None, ident())
    H = occ['holder']

    # --- single-mount fixture: the stock goes straight onto FM_Mount
    if holder['kind'] == nm.FIXTURE:
        mount_name = stack.get('mount') or nm.MOUNT
        stock = mul(H, _get(holder_frames, mount_name, holder['name']))
        stock = mul(stock, mul(trans((off.get('x_cm', 0), off.get('y_cm', 0), off.get('z_cm', 0))),
                               rotz(off.get('rot_deg', 0))))
        occ['stock'] = stock
        targets['stock'] = (nm.STOCK, stock)
        return {'occ': occ, 'targets': targets, 'slide': 0.0}

    if holder['kind'] != nm.VISE:
        raise LayoutError('Only vises and single-mount fixtures are supported so far.')

    # --- jaws
    jaws = stack['jaws']
    pos = jaws['position']
    c_bolt_name = carriage_bolt(pos, carriage_frames)
    vpos = vise_seat_position(pos, holder_frames, carriage_frames)
    seat1 = mul(H, _get(holder_frames, nm.seat_name(vpos, 1), holder['name']))
    if nm.find(list(holder_frames), nm.seat_name(vpos, 2)) is None and carriage_frames is not None:
        # Jaw 2 rides on a separate carriage: carriage FM_Slide on the vise ways, and the seat is
        # where the carriage's mounting point for this position ends up (facing the fixed jaw).
        ways = mul(H, _get(holder_frames, nm.SLIDE, holder['name']))
        c_slide = _get(carriage_frames, nm.SLIDE, 'The carriage')
        c_bolt = _get(carriage_frames, c_bolt_name, 'The carriage')
        seat2 = mul(mul(ways, inv(c_slide)), c_bolt)
    else:
        seat2 = mul(H, _get(holder_frames, nm.seat_name(vpos, 2), holder['name']))
    center = apply(H, origin(_get(holder_frames, nm.CENTER, holder['name'])))
    bolt = _get(jaw_frames, nm.BOLT, jaw['name'])
    seat_mode = jaws.get('seat', nm.SEAT_STEP)
    turned = is_turned(jaws)
    grip_name = nm.grip_name(turned, nm.SEAT_STEP if seat_mode == nm.SEAT_BASE_TOP else seat_mode)
    grip = _get(jaw_frames, grip_name, jaw['name'])
    if turned:
        # Reversed: the jaw is turned 180 deg about its bolt/pin and grips with its other side.
        bolt = mul(bolt, rotz(180))

    g_in_bolt = apply(inv(bolt), origin(grip))[0]     # bolt -> grip, along bolt X
    if holder.get('centering', True):
        # Self-centering: each jaw's grip ends half the width from the centre. Worked out per jaw,
        # so seats that aren't the same distance from FM_Center (lead-screw ends, a carrier) still
        # close on the stock width; for an even vise both slides are the same, as before.
        slides = {}
        for role, seat in (('jaw1', seat1), ('jaw2', seat2)):
            c_in_seat = apply(inv(seat), center)[0]   # seat -> centre, along seat X
            slides[role] = c_in_seat - g_in_bolt - stock_w / 2.0   # + closes, - opens
        slide = slides['jaw1']
    else:
        # Fixed jaw 1 (Kurt-style): jaw 1 stays on its seat; jaw 2 travels the whole way.
        # Grip points along each seat's X at slide 0, and how far apart they are.
        g1 = apply(seat1, (g_in_bolt, 0.0, 0.0))
        g2_0 = apply(seat2, (g_in_bolt, 0.0, 0.0))
        u1 = axis(seat1, 0)
        apart0 = abs(sum((g2_0[k] - g1[k]) * u1[k] for k in range(3)))
        slide = apart0 - stock_w                       # jaw 2: + closes, - opens
        slides = {'jaw1': 0.0, 'jaw2': slide}

    bolts = {}
    for role, seat in (('jaw1', seat1), ('jaw2', seat2)):
        bolt_world = mul(seat, trans((slides[role], 0.0, 0.0)))
        bolts[role] = bolt_world
        occ[role] = mul(bolt_world, inv(bolt))
        targets[role] = (nm.BOLT, bolt_world)

    # Moving carriages ride with their jaws: jaw 2 only on a fixed-jaw vise, both when centering.
    # A carrier with more than one jaw position is placed by the mounting point of the stack's
    # position, so it sits where it really is under the jaw (the jaw lands the same either way).
    if carriage_frames is not None:
        cb = _get(carriage_frames, c_bolt_name, 'The carriage')
        movers = ('jaw1', 'jaw2') if holder.get('centering', True) else ('jaw2',)
        for j in movers:
            role = 'carriage' + j[-1]
            occ[role] = mul(bolts[j], inv(cb))
            targets[role] = (c_bolt_name, bolts[j])

    # --- stock on jaw 1's grip
    grip_w = mul(occ['jaw1'], grip)
    grip_2 = origin(mul(occ['jaw2'], grip))
    u1 = axis(seat1, 0)
    gap = abs(sum((grip_2[k] - origin(grip_w)[k]) * u1[k] for k in range(3)))
    u = axis(seat1, 0)                                 # toward the centre
    z = axis(grip_w, 2)
    o = tuple(origin(grip_w)[k] + u[k] * stock_w / 2.0 for k in range(3))
    if seat_mode == nm.SEAT_BASE_TOP:
        base = apply(H, origin(_get(holder_frames, nm.BASE_TOP, holder['name'])))
        dz = sum((base[k] - o[k]) * z[k] for k in range(3))
        o = tuple(o[k] + z[k] * dz for k in range(3))
    o = tuple(o[k] - z[k] * drop for k in range(3))
    y = (-u[0], -u[1], -u[2])     # so stock X comes out along +X with no rotation
    x = _cross(y, z)
    stock = frame(o, x, y, z)
    stock = mul(stock, mul(trans((off.get('x_cm', 0), off.get('y_cm', 0), off.get('z_cm', 0))),
                           rotz(off.get('rot_deg', 0))))
    occ['stock'] = stock
    targets['stock'] = (nm.STOCK, stock)
    return {'occ': occ, 'targets': targets, 'slide': slide, 'gap': gap}


def layout_stack(stack, plate_frames, holder, holder_frames, jaw, jaw_frames, stock_w, drop=0.0,
                 riser_frames=None, carriage_frames=None, adapter_frames=None):
    """layout() for one vise, or both vises of a two-vise stack (stack['plate2'])."""
    if not stack.get('plate2'):
        res = layout(stack, plate_frames, holder, holder_frames, jaw, jaw_frames, stock_w, drop,
                     riser_frames, carriage_frames, adapter_frames)
        res['span'] = 0.0
        return res
    if plate_frames is None:
        raise LayoutError('A two-vise stack needs a zero point plate.')
    a = layout(stack, plate_frames, holder, holder_frames, jaw, jaw_frames, stock_w, drop, riser_frames,
               carriage_frames, adapter_frames)
    p2 = stack['plate2']
    s2 = dict(stack)
    s2['plate'] = dict(stack['plate'], position=p2['position'],
                       rotation=p2.get('rotation', stack['plate'].get('rotation', 0)))
    b = layout(s2, plate_frames, holder, holder_frames, jaw, jaw_frames, stock_w, drop, riser_frames,
               carriage_frames, adapter_frames)

    sa, sb = a['occ']['stock'], b['occ']['stock']
    xa, ya, za = axis(sa, 0), axis(sa, 1), axis(sa, 2)
    dot = lambda u, v: sum(u[k] * v[k] for k in range(3))
    if dot(za, axis(sb, 2)) < 0.9999:
        raise LayoutError('The two vises don\'t hold the stock at the same angle.')
    if abs(dot(ya, axis(sb, 1))) < 0.9999:
        raise LayoutError('The two vises\' jaws grip in different directions. Set both rotations so the '
                          'jaws open the same way (across the stock).')
    d = tuple(origin(sb)[k] - origin(sa)[k] for k in range(3))
    if abs(dot(d, za)) > 1e-3:
        raise LayoutError('The two vises grip at different heights ({:.3f} cm apart).'.format(dot(d, za)))
    if abs(dot(d, ya)) > 1e-3:
        raise LayoutError('The two vises are not in line: the stock would sit {:.3f} cm off between them. '
                          'Use positions in line along the stock.'.format(dot(d, ya)))
    mid = tuple((origin(sa)[k] + origin(sb)[k]) / 2.0 for k in range(3))
    stock = frame(mid, xa, ya, za)

    occ = dict(a['occ'])
    targets = dict(a['targets'])
    for role in ('riser', 'holder', 'jaw1', 'jaw2', 'carriage1', 'carriage2'):
        if role in b['occ']:
            occ[role + '_b'] = b['occ'][role]
            targets[role + '_b'] = b['targets'][role]
    occ['stock'] = stock
    targets['stock'] = (targets['stock'][0], stock)
    return {'occ': occ, 'targets': targets, 'slide': a['slide'], 'span': abs(dot(d, xa))}


def place_held(res, held):
    """Move a whole laid-out stack so its held object (the 'stock' frame of the layout) lands on
    `held`, the frame of something already in place (the part for OP 2, the raw block for Prep).
    Returns the same shape of result without the stock entries."""
    T = mul(held, inv(res['occ']['stock']))
    occ = {k: mul(T, v) for k, v in res['occ'].items() if k != 'stock'}
    targets = {k: (name, mul(T, w)) for k, (name, w) in res['targets'].items() if k != 'stock'}
    out = dict(res, occ=occ, targets=targets)
    out['held'] = held
    return out


def flipped_frame(stock_frame, point_in_stock):
    """Frame for a held object turned left over right (about the stock's Y): origin at a point
    given in stock coordinates, X and Z reversed, Y unchanged."""
    return held_frame(stock_frame, point_in_stock, (-1, 0, 0), (0, 1, 0), (0, 0, -1))


def held_frame(stock_frame, point_in_stock, x, y, z):
    """Frame for a held object: origin at a point and axes given in stock coordinates (e.g. from
    ops.held_pose), mapped into the job."""
    o = apply(stock_frame, point_in_stock)
    sx, sy, sz = axis(stock_frame, 0), axis(stock_frame, 1), axis(stock_frame, 2)

    def to_job(v):
        return tuple(v[0] * sx[k] + v[1] * sy[k] + v[2] * sz[k] for k in range(3))
    return frame(o, to_job(x), to_job(y), to_job(z))
