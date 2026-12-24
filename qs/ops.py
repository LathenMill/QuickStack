"""How many ops (setups) a job has, and how the part sits in OP 2 and later. No Fusion dependency.

OP 1 holds the stock. Every later op holds the part as OP 1 left it, sitting on one of its sides:
the side that sits down on the jaws is picked per op (OP 1's top face down is the usual flip). The
stack for that op is placed around the part where it already is in the job, turned so the part
sits on it that way (the part never moves between setups, so "from preceding setup" stock works).
"""

MAX_OPS = 6                       # one work offset each, G54-G59
NEW_JOB_OPS = 1                   # a new job starts with OP 1 only, unless Settings says more
OLD_JOB_OPS = 2                   # jobs from before the count was saved always had OP 2

# Which side of the part (named as it sits in OP 1) sits down on the jaws.
POSE_TOP, POSE_BOTTOM = 'top', 'bottom'
POSE_FRONT, POSE_BACK, POSE_LEFT, POSE_RIGHT = 'front', 'back', 'left', 'right'
POSE_FACE = 'face'                # a face picked on the part (any flat face, angled ones too)
POSES = ((POSE_TOP, 'OP 1 top down (flip)'),
         (POSE_BOTTOM, 'OP 1 bottom down'),
         (POSE_FRONT, 'Front side down'),
         (POSE_BACK, 'Back side down'),
         (POSE_LEFT, 'Left end down'),
         (POSE_RIGHT, 'Right end down'),
         (POSE_FACE, 'Face I pick'))
POSE_DEFAULT = POSE_TOP

# Outward normal of the side that sits down, in OP 1's stock axes (front = -Y, left = -X).
_DOWN = {POSE_TOP: (0, 0, 1), POSE_BOTTOM: (0, 0, -1),
         POSE_FRONT: (0, -1, 0), POSE_BACK: (0, 1, 0),
         POSE_LEFT: (-1, 0, 0), POSE_RIGHT: (1, 0, 0)}
# The part direction the jaws grip across (the held frame's Y), before any Turn.
_ACROSS = {POSE_TOP: (0, 1, 0), POSE_BOTTOM: (0, 1, 0),
           POSE_FRONT: (0, 0, 1), POSE_BACK: (0, 0, 1),
           POSE_LEFT: (0, 1, 0), POSE_RIGHT: (0, 1, 0)}


def key(n):
    """Setup key for op n: 'op1', 'op2', ..."""
    return 'op{}'.format(n)


def name(n):
    """Setup name for op n: 'OP 1', 'OP 2', ..."""
    return 'OP {}'.format(n)


def number(setup_key):
    """Op number for a key like 'op3', or None."""
    if isinstance(setup_key, str) and setup_key.startswith('op') and setup_key[2:].isdigit():
        n = int(setup_key[2:])
        return n if 1 <= n <= MAX_OPS else None
    return None


def later_keys(count=MAX_OPS):
    """Keys of OP 2 .. OP count."""
    return [key(n) for n in range(2, clamp_count(count) + 1)]


def all_later_keys():
    return later_keys(MAX_OPS)


def clamp_count(value, fallback=NEW_JOB_OPS):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return fallback
    return min(MAX_OPS, max(1, n))


def start_count(rec, built, new=NEW_JOB_OPS):
    """How many ops Orient starts with: the job's (or New From Job parent's) saved count; a job
    oriented before the count was saved had OP 2, so 2 (its record, or a seed copied from it, has
    a 'stack_op2' entry even when empty); a new job `new` (Settings > Defaults > Setups)."""
    rec = rec or {}
    if rec.get('op_count') is not None:
        return clamp_count(rec['op_count'])
    if built or 'stack_op2' in rec:
        return OLD_JOB_OPS
    return clamp_count(new)


def default_offset(n):
    """Work offset number for op n (1 = G54): OP 2 G55, OP 3 G56 ..."""
    return min(6, max(1, n))


def pose(value):
    return value if value in _DOWN or value == POSE_FACE else POSE_DEFAULT


def pose_label(value):
    return dict(POSES)[pose(value)]


def pose_from_label(label):
    return next((k for k, lab in POSES if lab == label), POSE_DEFAULT)


TURNS = (0, 90, 180, 270)          # Turn: degrees about the op's Z, counter-clockwise from above


def quarter_turns(value):
    """Quarter turns (0-3) from a saved Turn: degrees, or True / False from before Turn had
    four choices (Turn 90 ticked = 1)."""
    if value is True:
        return 1
    if value in (None, False):
        return 0
    try:
        return (int(round(float(value) / 90.0))) % 4
    except (TypeError, ValueError):
        return 0


def turn_label(q):
    return '{}°'.format(TURNS[q % 4])


def turn_from_label(label):
    return next((k for k, t in enumerate(TURNS) if turn_label(k) == label), 0)


def _turned(x, y, z, q):
    """(x, y) turned q quarter turns about z: each turn takes x to y and y to -x."""
    for _ in range(q % 4):
        x, y = y, tuple(-c for c in x)
    return x, y, z


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def held_pose(lo, hi, which=POSE_DEFAULT, turn=0):
    """Where an op's stack holds the part, in OP 1's stock coordinates.

    lo, hi: the part's box corners in the stock frame. Returns (point, x, y, z, width):
    point = center of the side that sits down; z = from the jaws up into the part (toward the
    spindle in that op); y = across the jaws; x = y cross z; width = the part's size across the
    jaws. OP 1 top down, no turn, is the classic flip: X and Z reversed, Y unchanged. turn:
    quarter turns about z (True = 1)."""
    which = pose(which)
    if which == POSE_FACE:
        raise ValueError('held_pose is for the box sides; a picked face uses face_axes and held_point.')
    d = _DOWN[which]
    z = tuple(-c for c in d)
    y = _ACROSS[which]
    x, y, z = _turned(_cross(y, z), y, z, quarter_turns(turn))
    mid = [(lo[k] + hi[k]) / 2.0 for k in range(3)]
    point = tuple(hi[k] if d[k] > 0 else lo[k] if d[k] < 0 else mid[k] for k in range(3))
    width = sum(abs(y[k]) * (hi[k] - lo[k]) for k in range(3))
    return point, x, y, z, width


def _dot(a, b):
    return sum(p * q for p, q in zip(a, b))


def _unit(v):
    n = _dot(v, v) ** 0.5
    if n < 1e-9:
        raise ValueError('zero-length direction')
    return tuple(c / n for c in v)


def face_axes(down, turn=0, x_along=None):
    """Held-frame axes (x, y, z) for a part sitting on a side, in OP 1's stock axes.

    down: the outward normal of the side that sits down (it points down onto the jaws). z = into
    the part. x_along (optional, an X along edge): X runs along it, laid flat on the jaws;
    ValueError when it runs straight up and down. Without it, across the jaws (y) runs the way
    OP 1's Y lies in the face, or OP 1's Z when the face is square to Y, the same as the named
    sides give: a picked box side matches its named pose. Then turn quarter turns about z."""
    z = tuple(-c for c in _unit(down))

    def flat(v):                      # v with its z part taken out
        k = _dot(v, z)
        return tuple(v[i] - k * z[i] for i in range(3))
    if x_along is not None:
        fx = flat(x_along)
        if _dot(fx, fx) < 0.0025 * _dot(x_along, x_along):     # within ~3 degrees of z
            raise ValueError('the X along edge runs straight up from the jaws')
        x = _unit(fx)
        y = _cross(z, x)
    else:
        py, pz = flat((0.0, 1.0, 0.0)), flat((0.0, 0.0, 1.0))
        y = _unit(py if _dot(py, py) >= _dot(pz, pz) - 1e-9 else pz)
        x = _cross(y, z)
    return _turned(x, y, z, quarter_turns(turn))


def held_point(x, y, z, lo, hi):
    """Where the stack holds the part, given the part's tight extents (lo, hi) measured along
    x, y, z (each a unit direction, in the same space as the result): the middle across x and y,
    on the side that sits down (lowest z). Returns (point, width across the jaws)."""
    c = ((lo[0] + hi[0]) / 2.0, (lo[1] + hi[1]) / 2.0, lo[2])
    point = tuple(x[i] * c[0] + y[i] * c[1] + z[i] * c[2] for i in range(3))
    return point, hi[1] - lo[1]


def _rounded(v):
    return tuple(round(float(c), 4) for c in v) if v else None


def pose_signature(which, quarters, face_n=None, x_dir=None):
    """What decides how an op's part sits: Sits on, Turn (quarter turns), the picked face (Face I
    pick only) and the X along edge, rounded so a re-read pick compares equal."""
    which = pose(which)
    return (which, int(quarters or 0) % 4, _rounded(face_n) if which == POSE_FACE else None, _rounded(x_dir))


def saved_signature(rec, key):
    """pose_signature as saved with a job (a job from before these were saved: the plain flip)."""
    rec = rec or {}
    return pose_signature(rec.get(key + '_pose'), quarter_turns(rec.get(key + '_turn')), rec.get(key + '_face_n'),
                          rec.get(key + '_x_dir'))
