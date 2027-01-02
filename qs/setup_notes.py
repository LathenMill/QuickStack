"""An op's workholding as lines for its setup's notes, so a post that prints the notes can put it at the
top of the program. No Fusion API here.

    FIXTURE: TRT160 Makro77 Grip
    PLATE:   TRT160 Combo Plate, 52 pattern, Center
    VISE:    Makro 77-160
    JAWS:    MakroGrip 77 Hard Jaw, position A, jaw step
    ZERO:    G55 AS OP 2. JAW TOPS Z-0.7500, JAW MIDDLE X0.0000 Y0.0000 IN     (OP2 Softjaws only)

Only QuickStack's own lines are ever replaced: whatever else is in the notes stays."""

import re

from . import names as nm

WIDTH = 78                     # what fits in one comment line of a program
LABELS = ('FIXTURE', 'ADAPTER', 'PLATE', 'RISER', 'VISE', 'CHUCK', 'HELD IN', 'JAWS', 'ZERO')
KIND = {nm.VISE: 'VISE', nm.CHUCK: 'CHUCK', nm.FIXTURE: 'HELD IN'}


def _plain(text):
    """ASCII without ( ), which would end a comment early on the control."""
    text = str(text or '').replace('×', 'x').replace('–', '-').replace('—', '-').replace('°', ' deg')
    text = text.encode('ascii', 'ignore').decode()
    return ' '.join(re.sub(r'[()]', ' ', text).split())


def _line(label, name, *details):
    """One line. A long name is cut, never the details: reversed jaws have to be seen."""
    head, tail = '{:<9}'.format(label + ':'), ''.join(', ' + _plain(d) for d in details if d)
    return (head + _plain(name)[:max(0, WIDTH - len(head) - len(tail))].rstrip() + tail)[:WIDTH].rstrip()


def _turned(rotation):
    return 'turned {} deg'.format(int(rotation)) if rotation else ''


def lines(lib, stack):
    """The lines for a stack as the job uses it (jaw_choice.with_jaws), or [] without one."""
    if not stack or not _plain(stack.get('name')):
        return []
    name = lambda s: (lib.item((s or {}).get('urn')) or {}).get('name', '')
    holder = lib.item(stack.get('fixture')) or {}
    adapter, plate, riser = stack.get('adapter'), stack.get('plate'), stack.get('riser')
    second, jaws = stack.get('plate2'), stack.get('jaws')
    out = [_line('FIXTURE', stack['name'])]
    if name(adapter):
        out.append(_line('ADAPTER', name(adapter)))
    if name(plate):
        out.append(_line('PLATE', name(plate), plate.get('pattern') and '{} pattern'.format(plate['pattern']),
                         plate.get('position'), second and 'and {}'.format(second.get('position')),
                         _turned(plate.get('rotation'))))
    if name(riser):
        out.append(_line('RISER', name(riser), riser.get('pattern') and '{} pattern'.format(riser['pattern']),
                         riser.get('position'), _turned(riser.get('rotation'))))
    if holder.get('name'):
        count = (jaws or {}).get('count') if holder.get('kind') == nm.CHUCK else None
        out.append(_line(KIND.get(holder.get('kind'), 'HELD IN'), holder['name'],
                         count and '{} jaws'.format(count), second and 'two of them'))
    if name(jaws):
        soft = (lib.item(jaws['urn']) or {}).get('kind') == nm.SOFT_JAW
        seat = jaws.get('seat') or nm.SEAT_STEP
        out.append(_line('JAWS', name(jaws), jaws.get('reversed') and 'reversed',
                         jaws.get('position') and 'position {}'.format(jaws['position']),
                         'soft' if soft else nm.seat_labels(holder.get('kind')).get(seat, seat).lower()))
    return out


def zero_line(text):
    return _line('ZERO', text)


def _label(line):
    m = re.match(r'\s*([A-Za-z ]+?)\s*:', line)
    return m.group(1).upper() if m and m.group(1).upper() in LABELS else None


def merge(now, want, last):
    """The notes with QuickStack's lines set to `want`, or None when there's nothing to change.

    last: the lines QuickStack wrote before. One of those that was edited by hand is found by its label
    and replaced too, so an old fixture is never left behind. Everything else stays, below QuickStack's."""
    have = re.split(r'\r\n|\r|\n', now) if now else []
    left, keep = list(last or []), []
    for text in have:                                  # first the ones that are still as written
        if text.rstrip() in left:
            left.remove(text.rstrip())
        else:
            keep.append(text)
    for old in left:
        at = next((k for k, text in enumerate(keep) if _label(text) and _label(text) == _label(old)), None)
        if at is not None:
            del keep[at]
    if last or want:
        while keep and not keep[0].strip():
            keep.pop(0)
    new = '\n'.join(list(want) + ([''] if want and keep else []) + keep)
    return None if new == '\n'.join(have) else new
