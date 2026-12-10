"""Joint-origin naming conventions for workholding files. No Fusion dependency.

Every library file is an ordinary (non-configured) Fusion design rigged with joint origins named
FM_*. All joint origins have Z up unless noted. Names are matched case-insensitively, and a
name found inside a child component is reported as "Child:FM_Name"; leaf() strips that.

Kinds and their required joint origins:
  plate     FM_PlateMount (sits on the machine), FM_WCS (work offset, top center),
            receivers FM_ZP_<position>_<pattern>   e.g. FM_ZP_Center_96, FM_ZP_A_52
  vise      FM_Center, FM_JawSeat_<pos><n> (X toward center), optional FM_BaseTop,
            studs FM_ZP_<pattern> on the underside if it mounts on a plate
  chuck     FM_Center, ONE FM_JawSeat_A1, studs FM_ZP_<pattern>; jaw counts set at register
  hard_jaw  FM_Bolt, FM_Grip, optional FM_GripRev, FM_Grip2/3, FM_GripRev2/3
  soft_jaw  FM_Bolt, FM_Grip
  fixture   FM_Mount (bottom center of the stock), studs FM_ZP_<pattern> if on a plate
"""

import re

PLATE = 'plate'
VISE = 'vise'
CHUCK = 'chuck'
HARD_JAW = 'hard_jaw'
SOFT_JAW = 'soft_jaw'
FIXTURE = 'fixture'
RISER = 'riser'
CARRIAGE = 'carriage'
KINDS = (PLATE, RISER, VISE, CHUCK, HARD_JAW, SOFT_JAW, FIXTURE, CARRIAGE)
JAWED = (VISE, CHUCK)
JAWS = (HARD_JAW, SOFT_JAW)
MOUNTABLE = (VISE, CHUCK, FIXTURE)
KIND_LABELS = {
    PLATE: 'Zero-point plate',
    VISE: 'Vise (takes jaws)',
    CHUCK: 'Centering chuck',
    HARD_JAW: 'Hard jaw',
    SOFT_JAW: 'Soft jaw blank',
    FIXTURE: 'Fixture (holds the stock in one fixed spot)',
    RISER: 'Riser (zero-point on a zero-point)',
    CARRIAGE: 'Sliding carrier (a jaw rides on it)',
}

PLATE_MOUNT = 'FM_PlateMount'
PLATE_WCS = 'FM_WCS'
CENTER = 'FM_Center'
BASE_TOP = 'FM_BaseTop'
BOLT = 'FM_Bolt'
GRIP = 'FM_Grip'
GRIP_REV = 'FM_GripRev'
MOUNT = 'FM_Mount'
SLIDE = 'FM_Slide'          # vise ways / carriage bottom: where a separate carriage rides
STOCK = 'FM_Stock'          # in the job: bottom center of the stock, Z up

ROTATIONS = (0, 90, 180, 270)

# Jaw grip types. A dovetail jaw clamps a dovetail cut in the stock bottom (5th Axis vise prep):
# the stock sits on the jaw top at the dovetail shoulders, so the jaws close on the dovetail
# width, not the stock width, and the stock extends `depth` below the jaw top.
GRIP_FLAT = 'flat'
GRIP_DOVETAIL = 'dovetail'
DOVETAIL_5TH_AXIS = {'type': GRIP_DOVETAIL, 'depth_cm': 0.2032, 'min_flat_cm': 0.635,
                     'ratio': 0.75, 'label': '5th Axis vise dovetail (.080 deep)'}
GRIP_LABELS = {GRIP_FLAT: 'Flat / step (grips the stock sides)',
               GRIP_DOVETAIL: DOVETAIL_5TH_AXIS['label']}


def grip_of(jaw_entry):
    """The jaw's grip dict ({'type': 'flat'} if none recorded)."""
    g = (jaw_entry or {}).get('grip') or {}
    return g if g.get('type') == GRIP_DOVETAIL else {'type': GRIP_FLAT}

# Where the part sits.
SEAT_STEP, SEAT_STEP2, SEAT_STEP3, SEAT_BASE_TOP = 'step', 'step2', 'step3', 'base_top'
SEAT_LABELS = {SEAT_STEP: 'Jaw step', SEAT_STEP2: 'Jaw step 2', SEAT_STEP3: 'Jaw step 3',
               SEAT_BASE_TOP: 'Top of jaw base'}

_RECEIVER_RE = re.compile(r'^FM_ZP_([A-Za-z0-9]+)_(\d+)$', re.IGNORECASE)
_STUD_RE = re.compile(r'^FM_ZP_(\d+)$', re.IGNORECASE)
_SEAT_RE = re.compile(r'^FM_JawSeat_([A-Za-z]+)_?(\d+)$', re.IGNORECASE)


def leaf(key):
    return key.rsplit(':', 1)[-1]


def has(keys, name):
    return find(keys, name) is not None


def child_only(keys):
    """FM_ joint origins that exist only inside a child component ('Child:FM_X' with no top-level
    FM_X). Placement uses the file's top-level joint origins, so these can't be used."""
    top = {leaf(k).lower() for k in keys if ':' not in k}
    return sorted({k for k in keys if ':' in k and leaf(k).upper().startswith('FM_')
                   and leaf(k).lower() not in top})


def find(keys, name):
    """The full key (possibly 'Child:FM_X') whose leaf matches name, preferring top level."""
    lname = name.lower()
    hits = [k for k in keys if leaf(k).lower() == lname]
    hits.sort(key=lambda k: (k.count(':'), k))
    return hits[0] if hits else None


def plate_receivers(keys):
    """{position: [patterns]} from FM_ZP_<position>_<pattern> names."""
    out = {}
    for k in keys:
        m = _RECEIVER_RE.match(leaf(k))
        if m:
            out.setdefault(m.group(1), [])
            if m.group(2) not in out[m.group(1)]:
                out[m.group(1)].append(m.group(2))
    for v in out.values():
        v.sort(key=int)
    return out


def receiver_name(position, pattern):
    return 'FM_ZP_{}_{}'.format(position, pattern)


def studs(keys):
    """Stud patterns ['52', '96'] from FM_ZP_<pattern> names."""
    pats = {_STUD_RE.match(leaf(k)).group(1) for k in keys if _STUD_RE.match(leaf(k))}
    return sorted(pats, key=int)


def stud_name(pattern):
    return 'FM_ZP_{}'.format(pattern)


def jaw_seats(keys):
    """{position: [seat numbers]} from FM_JawSeat_<pos><n>, e.g. {'A': [1, 2], 'B': [1, 2]}."""
    out = {}
    for k in keys:
        m = _SEAT_RE.match(leaf(k))
        if m:
            out.setdefault(m.group(1).upper(), []).append(int(m.group(2)))
    for v in out.values():
        v.sort()
    return out


def seat_name(position, n):
    return 'FM_JawSeat_{}{}'.format(position, n)


def grip_name(reversed_=False, seat=SEAT_STEP):
    base = GRIP_REV if reversed_ else GRIP
    suffix = {SEAT_STEP: '', SEAT_STEP2: '2', SEAT_STEP3: '3'}.get(seat)
    if suffix is None:
        raise ValueError('Seat "{}" is not on a jaw grip.'.format(seat))
    return base + suffix


def jaw_seat_options(jaw_keys):
    """Which grip steps a jaw offers: [SEAT_STEP, SEAT_STEP2, ...]."""
    out = [SEAT_STEP]
    for seat in (SEAT_STEP2, SEAT_STEP3):
        if has(jaw_keys, grip_name(False, seat)):
            out.append(seat)
    return out


def is_reversible(jaw_keys):
    return has(jaw_keys, GRIP_REV)


def jaw_angles(count):
    """Seat angles in degrees for a centering chuck running `count` jaws."""
    if count < 2:
        raise ValueError('A chuck needs at least 2 jaws.')
    return [round(360.0 * i / count, 9) for i in range(count)]


def parse_jaw_counts(text):
    """'3, 6' -> [3, 6]."""
    counts = sorted({int(t) for t in re.split(r'[,\s]+', text.strip()) if t})
    if not counts or any(c < 2 for c in counts):
        raise ValueError('Enter jaw counts of 2 or more, e.g. "3, 6".')
    return counts


def suggest_kind(keys):
    """Best guess at a file's kind from its joint origins."""
    if plate_receivers(keys) and studs(keys) and not has(keys, PLATE_MOUNT):
        return RISER
    if has(keys, PLATE_MOUNT) or plate_receivers(keys):
        return PLATE
    if has(keys, BOLT):
        return HARD_JAW
    if has(keys, CENTER) and jaw_seats(keys):
        seats = jaw_seats(keys)
        if len(seats) == 1 and seats.get('A') == [1]:
            return CHUCK
        return VISE
    return FIXTURE


def validate(kind, keys):
    """List of problems with a file's joint origins for `kind` (empty when it's usable)."""
    if kind not in KINDS:
        return ['Unknown kind "{}".'.format(kind)]
    errs = []

    def need(name):
        if not has(keys, name):
            errs.append('Missing joint origin {}.'.format(name))

    if kind == PLATE:
        need(PLATE_MOUNT)
        need(PLATE_WCS)
        if not plate_receivers(keys):
            errs.append('No receivers. Name them FM_ZP_<position>_<pattern>, e.g. FM_ZP_Center_96.')
    elif kind == VISE:
        need(CENTER)
        seats = jaw_seats(keys)
        if not seats:
            errs.append('No jaw seats. Name them FM_JawSeat_A1, FM_JawSeat_A2, ...')
        ways = has(keys, SLIDE)
        for pos, nums in sorted(seats.items()):
            if nums == [1] and ways:
                continue            # jaw 2 rides on a separate carriage, located by FM_Slide
            if nums != [1, 2]:
                errs.append('Jaw position {} needs exactly seats 1 and 2 (found {}).'.format(
                    pos, ', '.join(str(n) for n in nums)))
    elif kind == CHUCK:
        need(CENTER)
        if jaw_seats(keys) != {'A': [1]}:
            errs.append('A chuck has exactly one jaw seat, FM_JawSeat_A1.')
    elif kind in JAWS:
        need(BOLT)
        need(GRIP)
    elif kind == FIXTURE:
        need(MOUNT)
    elif kind == CARRIAGE:
        need(BOLT)
    elif kind == RISER:
        if not studs(keys):
            errs.append('No stud underneath. Name it FM_ZP_<pattern>, e.g. FM_ZP_96.')
        if not plate_receivers(keys):
            errs.append('No receiver on top. Name it FM_ZP_<position>_<pattern>, e.g. FM_ZP_Center_96.')
    return errs


_RANGE_RE = re.compile(r'([A-Za-z]+)\s*:?\s*([\d.]+)\s*(?:-|–|to)\s*([\d.]+)')


def parse_ranges(text):
    """'A 8.3-78, R 60.3-128' (mm) -> {'A': (0.83, 7.8), 'R': (6.03, 12.8)} in cm."""
    out = {}
    for pos, lo, hi in _RANGE_RE.findall(text or ''):
        lo, hi = float(lo) / 10.0, float(hi) / 10.0
        if lo >= hi:
            raise ValueError('Range for {} goes {} to {}: the min must be smaller.'.format(pos, lo * 10, hi * 10))
        out[pos.upper()] = (lo, hi)
    if (text or '').strip() and not out:
        raise ValueError('Write ranges like "A 8.3-78, R 60.3-128" (mm, one per jaw position).')
    return out


def format_ranges(ranges_cm):
    return ', '.join('{} {:g}-{:g}'.format(k, round(v[0] * 10, 3), round(v[1] * 10, 3))
                     for k, v in sorted((ranges_cm or {}).items()))


_RESERVED = {'CON', 'PRN', 'AUX', 'NUL'} | {'COM%d' % k for k in range(1, 10)} | {'LPT%d' % k for k in range(1, 10)}


def safe_file_name(name, fallback='QuickStack Job', limit=80):
    """A name Windows and macOS both accept as a file name (no extension): no \\ / : * ? " < > |,
    no control characters, no trailing dots or spaces, not a reserved device name, not too long."""
    s = ' '.join((name or '').split())          # tabs/newlines/runs of spaces -> one space
    s = ''.join('_' if (c in '\\/:*?"<>|' or ord(c) < 32) else c for c in s)
    s = s[:limit].rstrip(' .')
    if not s or s.upper().split('.')[0] in _RESERVED:
        s = fallback if not s else '_' + s
    return s
