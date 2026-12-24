"""Joint-origin naming conventions for workholding files. No Fusion dependency.

Every library file is an ordinary (non-configured) Fusion design rigged with joint origins named
FM_*. All joint origins have Z up unless noted. Names are matched case-insensitively, and a
name found inside a child component is reported as "Child:FM_Name"; leaf() strips that.

Kinds and their required joint origins:
  plate     FM_PlateMount (sits on the machine), FM_WCS (work offset, top center),
            receivers FM_ZP_<position>_<pattern>   e.g. FM_ZP_Center_96, FM_ZP_A_52
  adapter   FM_PlateMount (sits on the machine pallet), FM_WCS (top center), mounting spots
            FM_AP_<position> (e.g. FM_AP_Center) where a vise, fixture or zero-point plate bolts on
  vise      FM_Center, FM_JawSeat_<pos><n> (X toward center), optional FM_BaseTop,
            studs FM_ZP_<pattern> on the underside if it mounts on a plate, or FM_Bottom
            (bottom center) if it only bolts down
  chuck     FM_Center, ONE FM_JawSeat_A1, studs FM_ZP_<pattern>; jaw counts set at register
  hard_jaw  FM_Bolt, FM_Grip, optional FM_GripRev, FM_Grip2/3, FM_GripRev2/3
  soft_jaw  FM_Bolt, FM_Grip
  fixture   FM_Mount (bottom center of the stock), studs FM_ZP_<pattern> if on a plate, or
            FM_Bottom if it only bolts down

On an adapter plate's spot a vise / fixture sits by its bottom point: FM_Bottom, else its stud
origin (FM_ZP_<pattern>, which is the bottom center too). A zero-point plate sits by FM_PlateMount.
  carriage  FM_Bolt (jaw position A), optional FM_Bolt_<pos> for more jaw positions on the
            carrier (e.g. FM_Bolt_B), optional FM_Slide (its bottom, on the vise ways)
"""

import re

PLATE = 'plate'
ADAPTER = 'adapter'
VISE = 'vise'
CHUCK = 'chuck'
HARD_JAW = 'hard_jaw'
SOFT_JAW = 'soft_jaw'
FIXTURE = 'fixture'
RISER = 'riser'
CARRIAGE = 'carriage'
KINDS = (PLATE, ADAPTER, RISER, VISE, CHUCK, HARD_JAW, SOFT_JAW, FIXTURE, CARRIAGE)
MACHINE_PLATES = (PLATE, ADAPTER)    # what a machine lists as living on its table / pallet
JAWED = (VISE, CHUCK)
JAWS = (HARD_JAW, SOFT_JAW)
MOUNTABLE = (VISE, CHUCK, FIXTURE)
KIND_LABELS = {
    PLATE: 'Zero-point plate',
    ADAPTER: 'Adapter plate (bolts to the pallet; things bolt to it)',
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
BOTTOM = 'FM_Bottom'        # bottom center of a vise / fixture that bolts down (no zero-point studs)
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
_CARRIER_BOLT_RE = re.compile(r'^FM_Bolt_([A-Za-z]+)$', re.IGNORECASE)
_SPOT_RE = re.compile(r'^FM_AP_([A-Za-z0-9]+)$', re.IGNORECASE)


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


def adapter_spots(keys):
    """Mounting spot positions on an adapter plate, ['Center', 'Left', ...], from FM_AP_<position>."""
    out = []
    for k in keys:
        m = _SPOT_RE.match(leaf(k))
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return sorted(out, key=lambda p: (p.lower() != 'center', p.lower()))


def spot_name(position):
    return 'FM_AP_{}'.format(position)


def bottom_point(keys):
    """The joint origin a vise / fixture bolts down by (on an adapter spot or the table):
    FM_Bottom, else its first stud origin FM_ZP_<pattern>. None when it has neither."""
    key = find(keys, BOTTOM)
    if key is not None:
        return key
    pats = studs(keys)
    return find(keys, stud_name(pats[0])) if pats else None


def stack_base(pieces):
    """Where a placed stack sits on the machine: (role, joint origin key) or None.

    pieces: {role: [joint origin names]} for the stack's pieces ('adapter', 'plate', 'holder', ...).
    The bottom piece is the adapter plate, else the zero-point plate (both by FM_PlateMount), else
    a vise / fixture bolted to the table (FM_Bottom, else its stud origin)."""
    for role in ('adapter', 'plate'):
        if role in pieces:
            key = find(pieces[role], PLATE_MOUNT)
            return (role, key) if key else None
    if 'holder' in pieces:
        key = bottom_point(pieces['holder'])
        return ('holder', key) if key else None
    return None


def square_axis(v, tol=1e-3):
    """(index 0/1/2, sign +1/-1) when unit vector v lies along a world axis, else (None, None)."""
    for i, c in enumerate(v):
        if abs(abs(c) - 1.0) < tol and all(abs(o) < tol for k, o in enumerate(v) if k != i):
            return i, (1 if c > 0 else -1)
    return None, None


def is_base_point(name):
    """True for a joint origin a stack sits on the machine by (FM_PlateMount, FM_Bottom, FM_ZP_<n>)."""
    n = leaf(name)
    return n.lower() in (PLATE_MOUNT.lower(), BOTTOM.lower()) or _STUD_RE.match(n) is not None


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


def carrier_bolt_name(position):
    """A sliding carrier's mounting point for a jaw position: FM_Bolt for A (and R, which is A
    with the jaws reversed), FM_Bolt_<pos> for the carrier's other positions."""
    pos = (position or 'A').upper()
    return BOLT if pos in ('A', 'R') else '{}_{}'.format(BOLT, pos)


def carrier_positions(keys):
    """Jaw positions a sliding carrier offers: ['A'] for FM_Bolt, plus 'B' for FM_Bolt_B, ..."""
    out = {'A'} if has(keys, BOLT) else set()
    for k in keys:
        m = _CARRIER_BOLT_RE.match(leaf(k))
        if m:
            out.add(m.group(1).upper())
    return sorted(out)


def vise_positions(vise_keys, carrier_keys=None):
    """Jaw positions a stack can pick on a vise: its own seat positions, plus the positions of
    the sliding carrier it is registered with (those use the vise's A seats: see base_position)."""
    out = set(jaw_seats(vise_keys))
    if carrier_keys:
        out |= set(carrier_positions(carrier_keys))
    return sorted(out)


def base_position(vise_keys):
    """The vise seats a carrier-only position uses: A, or the first forward position it has."""
    seats = jaw_seats(vise_keys)
    if 'A' in seats:
        return 'A'
    fwd = sorted(p for p in seats if p != 'R')
    return fwd[0] if fwd else 'A'


def range_keys(positions):
    """Clamping-range names allowed for these jaw positions: each position (jaws forward) and
    <pos>R (jaws reversed on that position), e.g. A, AR, B, BR. R alone is position R."""
    out = []
    for p in positions:
        out.append(p)
        if p != 'R':
            out.append(p + 'R')
    return out


def range_key(position, turned, ranges):
    """Which of a vise's clamping ranges applies. Forward jaws: the position's own. Reversed jaws:
    <pos>R when given, else R (the older single reversed range)."""
    pos = (position or 'A').upper()
    if not turned or pos == 'R':
        return pos
    if pos + 'R' in (ranges or {}):
        return pos + 'R'
    return 'R'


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
    if adapter_spots(keys):
        return ADAPTER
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
    elif kind == ADAPTER:
        need(PLATE_MOUNT)
        need(PLATE_WCS)
        if not adapter_spots(keys):
            errs.append('No mounting spots. Name them FM_AP_<position>, e.g. FM_AP_Center.')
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
    """'A 8.3-78, R 60.3-128' (mm) -> {'A': (0.83, 7.8), 'R': (6.03, 12.8)} in cm. A position
    followed by R is that position with the jaws reversed: 'A 0-60, AR 50-110, B 40-100, BR 90-150'."""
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


def ranges_by_jaw_text(rows):
    """Library.ranges_by_jaw as lines for Register: 'Soft jaw: A 0-31.5, B 31.3-70.9'."""
    def one(key, r):
        if r is None:
            return '{} not known'.format(key)
        if r[1] - r[0] < 1e-6:
            return '{} no (the jaws touch first)'.format(key)
        return '{} {:g}-{:g}'.format(key, *(round(v * 10, 1) for v in r))
    return '\n'.join('{}: {}'.format(name, 'not known, a jaw isn\'t measured yet (see Check)' if got is None
                                     else ', '.join(one(k, r) for k, r in sorted(got.items())) or 'no range typed')
                     for name, got in rows)


def range_text(rng):
    """One clamping range (cm) for a dialog: '0 to 31.5 mm'."""
    return '{:g} to {:g} mm'.format(*(round(v * 10, 1) for v in rng))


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
