"""Prep (dovetail) toolpath rules. No Fusion dependency.

Coordinates are the Stock component's own (cm): X along the stock, Y across the jaws, Z up with
Z 0 at the bottom of the dovetail, as orient.Dovetail.profile() builds it. In Prep the block is
upside down, so the tool comes in from -Z of this frame and the dovetail points at the spindle.

Edges along X that matter:
  shoulder  y = +/- width/2,          z = depth   where the flat meets the flank (dovetail cutter)
  point     y = +/- (width/2 + depth), z = 0      the tenon's widest edge (flats rough, edge break)
"""

import math

TOL = 1e-4          # cm
CLEAR_CM = 0.127    # rough past the stock edge by .050"

ROLE_FACE, ROLE_FLATS, ROLE_DOVETAIL, ROLE_CHAMFER = 'face', 'flats', 'dovetail', 'chamfer'


def role_of(strategy, tool_type):
    """Which prep job an op from the template does, from its strategy and tool type."""
    strategy = (strategy or '').lower()
    tool_type = (tool_type or '').lower()
    if strategy == 'face':
        return ROLE_FACE
    if strategy == 'chamfer2d' or (strategy == 'contour2d' and 'chamfer' in tool_type):
        return ROLE_CHAMFER
    if strategy == 'contour2d' and 'dovetail' in tool_type:
        return ROLE_DOVETAIL
    if strategy == 'contour2d':
        return ROLE_FLATS
    return None


def classify(edges, width, depth):
    """edges: [(key, start, end)] straight edges in stock-component coordinates.

    Returns {'shoulder': {+1: (key, start, end), -1: ...}, 'point': {...}} for the edges that run
    along X at the shoulder and dovetail-point positions."""
    w = width / 2.0
    out = {'shoulder': {}, 'point': {}}
    for key, s, e in edges:
        if abs(s[1] - e[1]) > TOL or abs(s[2] - e[2]) > TOL or abs(s[0] - e[0]) < TOL:
            continue                                   # not a line along X
        y, z = s[1], s[2]
        side = 1 if y > 0 else -1
        if abs(abs(y) - w) < TOL and abs(z - depth) < TOL:
            out['shoulder'][side] = (key, s, e)
        elif abs(abs(y) - (w + depth)) < TOL and abs(z) < TOL:
            out['point'][side] = (key, s, e)
    return out


def needs_reverse(start, end, side, compensation='left'):
    """Should the chain be reversed so the tool sits outside the tenon (on the flat side)?

    The tool axis in Prep is -Z of the stock frame. With left compensation the tool is on
    (tool_axis x travel), so travel must be -X on the +Y side and +X on the -Y side."""
    want = -side if compensation == 'left' else side
    dx = end[0] - start[0]
    return (dx > 0) != (want > 0)


def roughing_steps(flat, depth, tool_d, stepover, clear=CLEAR_CM):
    """Roughing passes for the flats op, contour on the dovetail point edge.

    Material runs from the point edge out to the stock edge: flat - depth, plus clearance.
    Passes sit at 0, s, 2s, ... from the contour, so k passes cover (k-1)s + tool_d."""
    reach = (flat - depth) + clear
    if stepover <= 0:
        raise ValueError('Stepover must be positive.')
    if reach <= tool_d:
        return 1
    return int(math.ceil((reach - tool_d) / stepover - 1e-9)) + 1
