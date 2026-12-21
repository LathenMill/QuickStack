"""Check fit: sort the overlaps found between a stack's parts into likely rig errors and the
overlaps vendor models normally have, and word the report. No Fusion here (see fusion_preview).

An overlap comes in as lumps, each (volume cm^3, (dx, dy, dz) bounding-box size cm in stack
coordinates, Z up). A bolt, screw or pin modelled in its hole or nut overlaps as a round, hollow
tube (tapped holes are usually drawn at tap-drill size, so the thread overlaps them): two sides
of its box the same and the box mostly empty. That's normal. Anything else is a part running into
another: a thin slab (a jaw a little too low, carriers just touching) or a chunk (a part in the
wrong place). Those are rig, range or stack errors.
"""

SINKS, CLASH, OVERLAPS = 'sinks', 'clash', 'overlaps'
ERRORS = (SINKS, CLASH)
THIN_CM = 0.2            # a slab no thicker than 2 mm ...
THIN_RATIO = 0.25        # ... and under a quarter of its next-smallest side
ROUND = 0.15             # a tube: two sides within 15% of each other ...
HOLLOW = 0.5             # ... and filling under half its box (the KSC3 bolts fill 23%, its screw 14%)
BOLT_MAX_CM = 6.0        # ... and no longer than 60 mm: bigger is a part, whatever its shape


def classify(size, volume=None):
    """(kind, axis, thickness cm). SINKS: a thin slab, with its thin axis (0 X, 1 Y, 2 Z) and
    thickness. OVERLAPS: bolt-like (round and hollow). CLASH: anything else. Without a volume a
    lump can't be told hollow, so only the slab test applies (else OVERLAPS)."""
    order = sorted(range(3), key=lambda k: size[k])
    a, b, c = (size[k] for k in order)
    if a <= THIN_CM and a <= THIN_RATIO * b:
        return SINKS, order[0], a
    if volume is None:
        return OVERLAPS, None, None
    box = size[0] * size[1] * size[2]
    pairs = ((a, b), (b, c), (a, c))
    round_ = any(abs(p - q) <= ROUND * max(p, q) for p, q in pairs)
    if round_ and box > 0 and volume / box < HOLLOW and c <= BOLT_MAX_CM:
        return OVERLAPS, None, None
    return CLASH, None, None


def diameter(size):
    """The round size of a bolt-like overlap: the mean of its two closest sides."""
    p = sorted(((abs(size[i] - size[j]), (size[i] + size[j]) / 2.0) for i, j in ((0, 1), (1, 2), (0, 2))))
    return p[0][1]


def length(cm, units):
    """A length in the user's units: mm to 2 places, inches to 3."""
    if units in ('in', 'ft'):
        return '{:.3f} in'.format(cm / 2.54)
    return '{:.2f} mm'.format(cm * 10.0)


def _size(size, units):
    if units in ('in', 'ft'):
        return ' x '.join('{:.3f}'.format(s / 2.54) for s in size) + ' in'
    return ' x '.join('{:.1f}'.format(s * 10.0) for s in size) + ' mm'


def findings(pairs):
    """pairs: [(part a, part b, [lumps])] -> [(kind, text)], rig errors first.
    Lumps of one pair are reported together: the same kind and size counts as one line."""
    out = []
    for a, b, lumps in pairs:
        groups = {}
        for vol, size in lumps:
            kind, axis, t = classify(size, vol)
            key = (kind, axis, round(t, 3) if t else None, tuple(round(s, 2) for s in size))
            groups.setdefault(key, []).append(size)
        for (kind, axis, t, _), sizes in groups.items():
            out.append((kind, a, b, axis, t, sizes[0], len(sizes)))
    out.sort(key=lambda f: (f[0] not in ERRORS, f[1], f[2]))
    return out


def describe(finding, units):
    kind, a, b, axis, t, size, n = finding
    where = '' if n == 1 else ' ({} places)'.format(n)
    if kind == SINKS:
        if axis == 2:
            return '{} sits {} into {}{}: one of them is at the wrong height.'.format(
                a, length(t, units), b, where)
        return '{} and {} run {} into each other{}.'.format(a, b, length(t, units), where)
    if kind == CLASH:
        return '{} and {} run into each other{}, {}: one of them is in the wrong place.'.format(
            a, b, where, _size(size, units))
    return '{} and {}{}, {}'.format(a, b, where, _size(size, units))


def report(stack_name, checks, units, shown=None):
    """checks: [(opening label, findings)] -> (title line, text, number of rig errors). shown: the
    opening label the 3D view was left at. Problems are listed per opening; the normal bolt-like
    overlaps once, at the end (they are usually the same at every opening)."""
    errors = sum(1 for _, fs in checks for f in fs if f[0] in ERRORS)
    lines = []
    for label, fs in checks:
        bad = [f for f in fs if f[0] in ERRORS]
        lines.append('At {}: {}'.format(label, '' if bad else '\u2714 no parts run into each other.'))
        for f in bad:
            lines.append('  \u2716 ' + describe(f, units))
    # Each different overlap once. A bolt or screw is known by its diameter (its length in the
    # overlap can change with the opening, e.g. a screw through a moving nut), so the same parts
    # and diameter at several openings is one line; bolts and a pin between them are two.
    normal, seen = [], set()
    for _, fs in checks:
        for f in fs:
            key = (f[1], f[2], round(diameter(f[5]) * 20), f[6])   # to 0.5 mm
            if f[0] == OVERLAPS and key not in seen:
                seen.add(key)
                normal.append(f)
    if normal:
        lines.append('')
        lines.append('? Overlaps that look like a bolt, screw or pin in its hole or nut (normal when tapped '
                     'holes are drawn at tap-drill size; look at them in the view if they aren\'t):')
        for f in normal:
            lines.append('  ? ' + describe(f, units))
    if errors:
        lines.append('')
        lines.append('\u2716 = parts running into each other. Usually a mount picked in the wrong place or '
                     'at the wrong height in Rig (e.g. a slot floor instead of the face the jaw sits on), a '
                     'clamping range past what the vise really does, or a stack position or rotation that '
                     'doesn\'t fit. Fix it, then check again.')
    kinds = set(f[0] for _, fs in checks for f in fs)
    if shown and kinds:
        colours = (['red (\u2716)'] if kinds & set(ERRORS) else []) + (['yellow (?)'] if OVERLAPS in kinds else [])
        lines.append('')
        lines.append('The view shows the stack at {}, overlaps in {}.'.format(shown, ' and '.join(colours)))
    title = ('Check fit: {} problem{} in "{}"'.format(errors, '' if errors == 1 else 's', stack_name)
             if errors else 'Check fit: "{}" fits'.format(stack_name))
    return title, '\n'.join(lines).rstrip(), errors
