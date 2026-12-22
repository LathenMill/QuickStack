"""Clamping range per jaw.

What really limits a vise is how far its carriers (or its moving jaw) travel, i.e. how far apart the
two jaws' bolts can be. The vendor's clamping range is that travel seen at the gripping face of one
particular jaw. Another jaw, whose gripping face sits closer to or further from its bolt, opens to a
different range on the same travel:

    opening = bolt to bolt - 2 x (bolt to gripping face)

So the vise keeps the vendor's numbers plus which jaw they are for, each jaw keeps its own
distances ('reach_cm', measured by Register), and shifted() turns one into the other.

reach_cm = {'grips': {'FM_Grip': cm, 'FM_GripRev': cm, ...}, 'front': cm, 'back': cm}
  grips: bolt to each gripping face, + toward the vise centre as that grip is used (so FM_GripRev
         is measured with the jaw turned 180 deg about its bolt).
  front / back: bolt to the end of the jaw's body on the FM_Grip side / the other side. The front
         can stick out past the gripping face (a stepped jaw); jaws touch there first.
"""

from . import names as nm
from . import xform as X


def measure(frames, ends=None):
    """reach_cm from a jaw's joint-origin frames, or None without FM_Bolt and FM_Grip.
    ends: (lowest, highest) cm of the jaw's bodies along FM_Bolt's X, measured from FM_Bolt."""
    names = list(frames)
    bolt = nm.find(names, nm.BOLT)
    if bolt is None or nm.find(names, nm.GRIP) is None:
        return None
    to_bolt = X.inv(frames[bolt])
    grips = {}
    for turned in (False, True):
        for seat in (nm.SEAT_STEP, nm.SEAT_STEP2, nm.SEAT_STEP3):
            name = nm.grip_name(turned, seat)
            key = nm.find(names, name)
            if key is not None:
                x = X.apply(to_bolt, X.origin(frames[key]))[0]
                grips[name] = round(-x if turned else x, 6)
    out = {'grips': grips}
    if ends:
        out['front'], out['back'] = round(ends[1], 6), round(-ends[0], 6)
    return out


def grip_reach(reach, turned, seat=nm.SEAT_STEP):
    """Bolt to the gripping face used (cm), or None if it wasn't measured."""
    if seat == nm.SEAT_BASE_TOP:                  # the part sits lower, but on the same gripping face
        seat = nm.SEAT_STEP
    return ((reach or {}).get('grips') or {}).get(nm.grip_name(turned, seat))


def touching(reach, turned, seat=nm.SEAT_STEP):
    """The opening (cm) at which the two jaws run into each other. 0 when they meet at the gripping
    faces (a plain soft jaw), more when the jaw sticks out past them (a stepped jaw)."""
    g = grip_reach(reach, turned, seat)
    end = (reach or {}).get('back' if turned else 'front')
    return max(0.0, 2.0 * (end - g)) if g is not None and end is not None else 0.0


def shifted(rng, ref, reach, turned, seat=nm.SEAT_STEP):
    """The clamping range rng (lo, hi), given for the jaw measured as ref, as it is for the jaw
    measured as reach. None when either isn't measured. hi can come out at or under lo: the jaws
    touch before the vise gets that far closed, so they can't be used there."""
    a, b = grip_reach(ref, turned), grip_reach(reach, turned, seat)
    if a is None or b is None:
        return None
    by = 2.0 * (a - b)
    return (max(rng[0] + by, touching(reach, turned, seat)), rng[1] + by)
