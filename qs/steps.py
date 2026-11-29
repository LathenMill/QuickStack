"""Guided Orient / Adjust Stock: which group shows on which step, and when Next is allowed.

Pure logic (no Fusion) so it can be tested. The dialog only shows / hides its existing groups;
what Build does is exactly the same as with every group showing."""

ORIENT, HOLD, STOCK, REVIEW = 'orient', 'hold', 'stock', 'review'

TITLES = {
    ORIENT: 'Orient the part',
    HOLD: 'Machine, stacks and templates',
    STOCK: 'Stock',
    REVIEW: 'Check and build',
}

HINTS = {
    ORIENT: 'Pick the face that goes down (or up) and an edge to run along X, then turn or flip '
            'until the preview looks right. No pick keeps the part as imported.',
    HOLD: 'Pick the machine, then the stack and toolpath template for each op.',
    STOCK: 'Set the stock. The Result line at the top shows the size and how the jaws grip it.',
    REVIEW: 'Check the list below, then press Build. Back changes anything.',
}

# The dialog group each step shows (the review step has its own summary group).
GROUPS = {ORIENT: 'g_orient', HOLD: 'g_hold', STOCK: 'g_stock', REVIEW: 'g_review'}


def steps_for(adjust):
    """Adjust Stock keeps the orientation, so it has no orient step."""
    return [HOLD, STOCK, REVIEW] if adjust else [ORIENT, HOLD, STOCK, REVIEW]


def clamp(index, steps):
    return max(0, min(index, len(steps) - 1))


def visible_groups(steps, index, show_all):
    """{group id: visible} for the current step (every group when show_all)."""
    cur = steps[clamp(index, steps)]
    out = {}
    for s in steps:
        out[GROUPS[s]] = (s != REVIEW) if show_all else (s == cur)
    return out


def can_go_next(step, error, fit_error):
    """Next is gated on the step being usable.

    error: the message compute() raised (stock can't be made, solid not picked...), or None.
    fit_error: the stack can't hold the stock (only gates once you are on the stock step: the
    stock step is where it gets fixed, so the stack step lets you through to fix it)."""
    if step == REVIEW:
        return False
    if step == ORIENT:
        return True
    if step == HOLD:
        return True
    return not error and not fit_error


def header(steps, index):
    i = clamp(index, steps)
    return 'Step {} of {}: {}'.format(i + 1, len(steps), TITLES[steps[i]])


def blocked_text(error, fit_error):
    why = error or fit_error
    return '✖ Fix this to go on: {}'.format(why) if why else ''
