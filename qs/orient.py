"""Part orientation and stock sizing. No Fusion dependency, so it is unit-tested outside Fusion.

All lengths are in cm (Fusion's internal unit). Vectors are 3-tuples in the part's own
(as-imported) coordinates unless noted.

An orientation is a right-handed frame expressed in part coordinates:
    x_p : the part direction that ends up along machine/world +X
    y_p : the part direction that ends up along world +Y (across the jaws)
    z_p : the part direction that ends up along world +Z (up, toward the spindle)
The rotation that maps part coords to world coords has these as its rows.
"""

import math

EPS = 1e-9
PARALLEL_TOL = 1e-6


class OrientationError(ValueError):
    pass


# ---------------------------------------------------------------- vectors

def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def neg(a):
    return (-a[0], -a[1], -a[2])


def length(a):
    return math.sqrt(dot(a, a))


def unit(a):
    n = length(a)
    if n < EPS:
        raise OrientationError('Zero-length direction.')
    return scale(a, 1.0 / n)


def _clean(v):
    """Snap values within 1e-12 of 0 or ±1 so imported-STEP noise doesn't leak into results."""
    out = []
    for c in v:
        for target in (0.0, 1.0, -1.0):
            if abs(c - target) < 1e-12:
                c = target
        out.append(c)
    return tuple(out)


# ---------------------------------------------------------------- orientation

class Orientation(object):
    """Rows of the part->world rotation. Build with from_picks()."""

    def __init__(self, x_p, y_p, z_p):
        self.x_p, self.y_p, self.z_p = _clean(x_p), _clean(y_p), _clean(z_p)

    @property
    def rows(self):
        return (self.x_p, self.y_p, self.z_p)

    def apply(self, v):
        """Rotate a part-space vector/point into world orientation (no translation)."""
        return _clean((dot(self.x_p, v), dot(self.y_p, v), dot(self.z_p, v)))

    def turned(self, quarter_turns):
        """Spin the part about world Z by 90° steps, counter-clockwise seen from above."""
        x, y = self.x_p, self.y_p
        for _ in range(quarter_turns % 4):
            # After a CCW quarter turn, the part direction now along +X is the one that was along -Y.
            x, y = neg(y), x
        return Orientation(x, y, self.z_p)

    def flipped(self):
        """Turn the part upside down about world X (top becomes bottom, Y reverses)."""
        return Orientation(self.x_p, neg(self.y_p), neg(self.z_p))

    def is_identity(self):
        return self.rows == ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))

    def matrix16(self, translation=(0.0, 0.0, 0.0)):
        """Row-major 4x4 for adsk.core.Matrix3D.setWithArray (world = R * part + t)."""
        r = self.rows
        t = translation
        return [r[0][0], r[0][1], r[0][2], t[0],
                r[1][0], r[1][1], r[1][2], t[1],
                r[2][0], r[2][1], r[2][2], t[2],
                0.0, 0.0, 0.0, 1.0]

    def __repr__(self):
        return 'Orientation(x={}, y={}, z={})'.format(self.x_p, self.y_p, self.z_p)


def from_picks(down=None, up=None, x_dir=None, fallback_x=(1.0, 0.0, 0.0)):
    """Build an orientation from what the programmer picked.

    down  : outward normal of the face that sits on the fixture (it will point to world -Z)
    up    : outward normal of the face that faces the spindle (world +Z). Give down OR up.
    x_dir : a direction (edge, axis, or two points) that should run along world +X. It is
            projected onto the horizontal plane, so it only needs to be roughly in-plane.
            If omitted, fallback_x (then part Y) is projected instead.
    """
    if (down is None) == (up is None):
        raise OrientationError('Pick exactly one face: the one that goes down or the one that faces up.')
    z = unit(neg(down)) if down is not None else unit(up)

    candidates = [x_dir] if x_dir is not None else [fallback_x, (0.0, 1.0, 0.0)]
    for cand in candidates:
        proj = sub(cand, scale(z, dot(cand, z)))
        if length(proj) > PARALLEL_TOL * max(1.0, length(cand)):
            x = unit(proj)
            break
    else:
        raise OrientationError('The X direction runs straight up and down. Pick an edge that lies '
                               'across the part, not one along the up direction.')
    y = cross(z, x)
    return Orientation(x, y, z)


IDENTITY = Orientation((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


# ---------------------------------------------------------------- extents

def extents(points):
    """Axis-aligned (min, max) of a point list."""
    pts = list(points)
    if not pts:
        raise ValueError('No points.')
    lo = tuple(min(p[i] for p in pts) for i in range(3))
    hi = tuple(max(p[i] for p in pts) for i in range(3))
    return lo, hi


def box_corners(lo, hi):
    return [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]


# ---------------------------------------------------------------- stock

class StockRule(object):
    """How a machine sizes raw stock around an oriented part (all cm).

    xy      : material added on each side in X and Y
    top     : material on top (faced off in OP 1)
    bottom  : material below the part (what OP 2 faces off / what sits in the jaws)
    round_to: stock sizes are rounded up to this increment (0 = no rounding). In X/Y the
              rounding extra is split evenly; in Z it goes to the bottom so the top facing
              depth stays what you asked for.
    """

    def __init__(self, xy=0.0, top=0.0, bottom=0.0, round_to=0.0):
        for name, v in (('xy', xy), ('top', top), ('bottom', bottom), ('round_to', round_to)):
            if v < 0:
                raise ValueError('Stock {} cannot be negative.'.format(name))
        self.xy, self.top, self.bottom, self.round_to = xy, top, bottom, round_to

    def to_dict(self):
        return {'xy_cm': self.xy, 'top_cm': self.top, 'bottom_cm': self.bottom,
                'round_cm': self.round_to}

    @classmethod
    def from_dict(cls, d):
        d = d or {}
        return cls(d.get('xy_cm', 0.0), d.get('top_cm', 0.0), d.get('bottom_cm', 0.0),
                   d.get('round_cm', 0.0))


def _round_up(value, step):
    if step <= 0:
        return value
    n = math.ceil(value / step - 1e-9)  # tolerate float noise just above an exact size
    return n * step


class StockPlan(object):
    """Result of sizing stock: size, and where the part sits relative to FM_Stock.

    size        : (StockX, StockY, StockZ)
    part_offset : vector from FM_Stock (bottom center of the stock) to the part's
                  world-oriented bounding-box min corner. Translate the oriented part by
                  (FM_Stock + part_offset - part_min) to seat it in the stock.
    face_top    : material actually left on top
    face_bottom : material actually left under the part (after rounding)
    """

    def __init__(self, size, part_offset, face_top, face_bottom):
        self.size = size
        self.part_offset = part_offset
        self.face_top = face_top
        self.face_bottom = face_bottom

    def __repr__(self):
        return 'StockPlan(size={}, part_offset={})'.format(self.size, self.part_offset)


def plan_stock(part_lo, part_hi, rule):
    """Size stock around a part already rotated into world orientation."""
    dims = [part_hi[i] - part_lo[i] for i in range(3)]
    if min(dims) <= 0:
        raise ValueError('The part has no thickness in one direction.')
    sx = _round_up(dims[0] + 2 * rule.xy, rule.round_to)
    sy = _round_up(dims[1] + 2 * rule.xy, rule.round_to)
    sz = _round_up(dims[2] + rule.top + rule.bottom, rule.round_to)
    face_bottom = sz - dims[2] - rule.top
    # FM_Stock is the bottom center; the part is centered in X/Y.
    offset = (-dims[0] / 2.0, -dims[1] / 2.0, face_bottom)
    return StockPlan((sx, sy, sz), offset, rule.top, face_bottom)


def seat_translation(part_lo, plan, stock_origin=(0.0, 0.0, 0.0)):
    """Translation that moves the oriented part (world min corner part_lo) into the stock."""
    target = tuple(stock_origin[i] + plan.part_offset[i] for i in range(3))
    return sub(target, part_lo)


# ---------------------------------------------------------------- dovetail

class Dovetail(object):
    """Dovetail cut in the stock bottom for a dovetail vise (all cm).

    width : dovetail width at the shoulders (what the jaws close on)
    depth : cut depth below the shoulders (stock extends this far below the jaw top)
    flat  : flat length each side, stock edge to dovetail (5th Axis "B", min .250")
    """

    def __init__(self, stock_w, depth, width, flat, warnings):
        self.stock_w, self.depth, self.width, self.flat = stock_w, depth, width, flat
        self.warnings = warnings

    def profile(self, height):
        """Closed stock cross-section [(y, z), ...], bottom of the dovetail at z 0.

        Flanks lean out 45 deg going down, so the bottom of the dovetail is depth wider each side."""
        a, w, c = self.stock_w / 2.0, self.width / 2.0, self.depth
        return [(-a, c), (-a, height), (a, height), (a, c), (w, c), (w + c, 0.0),
                (-(w + c), 0.0), (-w, c)]


def size_dovetail(stock_w, grip, ratio=None, clamp=None):
    """Dovetail width for a stock width, following the 5th Axis rules:
    width >= ratio (75%) of the stock, and flats >= min_flat each side.

    clamp = (min, max) the vise can close to. The vise wins over the 75% guideline: a dovetail
    wider than max is cut down to max (bigger flats); one narrower than min is widened if the
    flats allow it, otherwise ValueError."""
    depth = grip['depth_cm']
    min_flat = grip['min_flat_cm']
    ratio = grip.get('ratio', 0.75) if ratio is None else ratio
    warnings = []
    width = stock_w * ratio
    if (stock_w - width) / 2.0 < min_flat:
        width = stock_w - 2 * min_flat
        warnings.append('Stock is too narrow for {:.0%} with the minimum flats; '
                        'dovetail is {:.0%} of the stock.'.format(ratio, width / stock_w))
    if width <= 0:
        raise ValueError('Stock is too narrow for a dovetail (needs more than 2 x the minimum flat).')
    if clamp:
        lo, hi = clamp
        if width > hi:
            width = hi
            warnings = [w for w in warnings if '75%' not in w]
            warnings.append('Dovetail sized to the vise max opening ({:.1f} mm), {:.0%} of the stock: '
                            'under the 75% guideline.'.format(hi * 10, hi / stock_w))
        elif width < lo:
            if (stock_w - lo) / 2.0 < min_flat:
                raise ValueError('This stock needs a {:.1f} mm dovetail, but this stack\'s jaws close no '
                                 'smaller than {:.1f} mm.'.format(width * 10, lo * 10))
            width = lo
            warnings.append('Dovetail widened to the vise min opening ({:.1f} mm).'.format(lo * 10))
    if (stock_w - width) / 2.0 < depth:
        raise ValueError('Flats are shallower than the dovetail depth; the flanks would break out.')
    if width < 0.75 * stock_w - 1e-9 and not any('vise max' in w for w in warnings):
        narrow = [w for w in warnings if w.startswith('Stock is too narrow for')]
        if narrow:
            # One line for cause and effect, not two.
            warnings.remove(narrow[0])
            warnings.append('Dovetail is {:.0%} of the stock, not {:.0%} (stock too narrow for the minimum '
                            'flats): check support for the finished part.'.format(width / stock_w, ratio))
        else:
            warnings.append('Dovetail under 75% of the stock width: check support for the finished part.')
    return Dovetail(stock_w, depth, width, (stock_w - width) / 2.0, warnings)


def check_flat_clamp(stock_w, clamp):
    """Raise ValueError if flat jaws can't close on stock_w."""
    if clamp and not (clamp[0] - 1e-9 <= stock_w <= clamp[1] + 1e-9):
        raise ValueError('This stock is {:.1f} mm wide; this stack\'s jaws clamp {:.1f} to {:.1f} mm.'.format(
            stock_w * 10, clamp[0] * 10, clamp[1] * 10))


# ---------------------------------------------------------------- stock modes

MODE_REL_BOX, MODE_FIX_BOX = 'relbox', 'fixbox'
MODE_REL_CYL, MODE_FIX_CYL = 'relcyl', 'fixcyl'
MODE_SOLID = 'solid'
MODE_LABELS = [(MODE_REL_BOX, 'Relative size box'), (MODE_FIX_BOX, 'Fixed size box'),
               (MODE_REL_CYL, 'Relative size cylinder'), (MODE_FIX_CYL, 'Fixed size cylinder'),
               (MODE_SOLID, 'From solid')]
AXIS_X, AXIS_Z = 'x', 'z'          # cylinder lying along X in the jaws / standing on Z


class StockShape(StockPlan):
    """StockPlan plus what the Stock body looks like.

    shape: 'box', 'cyl' or 'solid'. For 'cyl': axis, diameter, length. size is always the
    stock's bounding box (X, Y, Z), so size[1] is what flat jaws close on."""

    def __init__(self, size, part_offset, face_top, face_bottom, shape='box', axis=None,
                 diameter=None, length=None):
        StockPlan.__init__(self, size, part_offset, face_top, face_bottom)
        self.shape, self.axis, self.diameter, self.length = shape, axis, diameter, length


def _fits(part_dims, size, what):
    names = ('X', 'Y', 'Z')
    short = [names[i] for i in range(3) if size[i] + 1e-9 < part_dims[i]]
    if short:
        raise ValueError('The part does not fit in that {} (too small in {}).'.format(what, ', '.join(short)))


def plan_fixed_box(part_lo, part_hi, size, top):
    """Exact stock size; part centred in X/Y with `top` of stock above it."""
    dims = [part_hi[i] - part_lo[i] for i in range(3)]
    _fits(dims, (size[0], size[1], size[2] - top), 'stock')
    bottom = size[2] - dims[2] - top
    return StockShape(tuple(size), (-dims[0] / 2.0, -dims[1] / 2.0, bottom), top, bottom)


FIXED_KEYS = {MODE_FIX_BOX: ('fx', 'fy', 'fz'), MODE_FIX_CYL: ('cdia', 'clen')}


def fixed_start(part_lo, part_hi, mode, axis=AXIS_X, top=0.0, under=0.0, round_to=0.0):
    """Starting sizes for Fixed size box / cylinder: the part's outer size rounded up to round_to.

    Box: {'fx', 'fy', 'fz'}; Z also holds `top` (stock on top) and `under` (what must be below the
    part, e.g. the dovetail depth), so the start always fits. Cylinder: {'cdia', 'clen'}, the bar
    that just holds the part (standing: plus `top`). Other modes: {}."""
    dims = [part_hi[i] - part_lo[i] for i in range(3)]
    r = lambda v: _round_up(v, round_to)
    if mode == MODE_FIX_BOX:
        return {'fx': r(dims[0]), 'fy': r(dims[1]), 'fz': r(dims[2] + top + under)}
    if mode == MODE_FIX_CYL:
        if axis == AXIS_X:
            return {'cdia': r(math.hypot(dims[1], dims[2])), 'clen': r(dims[0])}
        return {'cdia': r(math.hypot(dims[0], dims[1])), 'clen': r(dims[2] + top)}
    return {}


def plan_cylinder(part_lo, part_hi, axis, radial=0.0, ends=0.0, top=0.0, bottom=0.0, round_to=0.0,
                  diameter=None, length=None):
    """Round bar around the part. Relative when diameter/length are None, fixed when given.

    axis X: bar lying along X across the jaws; ends = stock past each end of the part.
    axis Z: bar standing up; top/bottom = stock above and below the part."""
    dims = [part_hi[i] - part_lo[i] for i in range(3)]
    if axis == AXIS_X:
        need_d = math.hypot(dims[1], dims[2])
        need_l = dims[0]
    else:
        need_d = math.hypot(dims[0], dims[1])
        need_l = dims[2]
    if diameter is None:
        diameter = _round_up(need_d + 2 * radial, round_to)
    if length is None:
        length = _round_up(need_l + (2 * ends if axis == AXIS_X else top + bottom), round_to)
    if diameter + 1e-9 < need_d:
        raise ValueError('The part does not fit in a {:.3f} cm diameter bar (needs {:.3f}).'.format(
            diameter, need_d))
    if axis == AXIS_X:
        if length + 1e-9 < need_l:
            raise ValueError('The bar is shorter than the part.')
        size = (length, diameter, diameter)
        off_z = diameter / 2.0 - dims[2] / 2.0           # part centred on the bar axis
        plan = StockShape(size, (-dims[0] / 2.0, -dims[1] / 2.0, off_z), diameter - off_z - dims[2],
                          off_z, 'cyl', AXIS_X, diameter, length)
    else:
        if length + 1e-9 < need_l + top:
            raise ValueError('The bar is shorter than the part plus the stock on top.')
        size = (diameter, diameter, length)
        off_z = length - dims[2] - top
        plan = StockShape(size, (-dims[0] / 2.0, -dims[1] / 2.0, off_z), top, off_z,
                          'cyl', AXIS_Z, diameter, length)
    return plan


def plan_solid(part_lo, part_hi, solid_lo, solid_hi):
    """A picked body as the stock: both are already oriented and rigid together. FM_Stock goes at
    the bottom centre of the solid's box; the part keeps its place inside it."""
    for i in range(3):
        if part_lo[i] < solid_lo[i] - 1e-6 or part_hi[i] > solid_hi[i] + 1e-6:
            raise ValueError('The part sticks out of that solid; pick the body the part is cut from.')
    size = tuple(solid_hi[i] - solid_lo[i] for i in range(3))
    origin = ((solid_lo[0] + solid_hi[0]) / 2.0, (solid_lo[1] + solid_hi[1]) / 2.0, solid_lo[2])
    offset = tuple(part_lo[i] - origin[i] for i in range(3))
    return StockShape(size, offset, solid_hi[2] - part_hi[2], part_lo[2] - solid_lo[2], 'solid')
