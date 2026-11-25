"""Work out what Apply must do to turn a station's current contents into a stack.

The Fusion side stores a small state dict on the design per station:
    {'stack': id, 'plate': urn | None, 'fixture': urn | None, 'jaws': urn | None, 'jaw_count': n}
diff() compares it with the stack being applied and returns the steps. Joints are always rebuilt
from joint-origin names; components are only replaced when the file actually changes, so cut soft
jaws and a kept vise survive a change of offsets, seat or jaw position.
"""

from . import names as nm

KEEP, INSERT, REPLACE, REMOVE, NONE = 'keep', 'insert', 'replace', 'remove', 'none'


def _step(old, new):
    if old and new:
        return KEEP if old == new else REPLACE
    if new:
        return INSERT
    if old:
        return REMOVE
    return NONE


class Plan(object):
    def __init__(self, plate, fixture, jaws, rebuild_jaws_for_count=False):
        self.plate = plate
        self.fixture = fixture
        self.jaws = jaws
        self.rebuild_jaws_for_count = rebuild_jaws_for_count

    @property
    def changes_files(self):
        return any(s in (INSERT, REPLACE, REMOVE) for s in (self.plate, self.fixture, self.jaws))

    def summary(self):
        words = []
        for label, step in (('plate', self.plate), ('workholding', self.fixture), ('jaws', self.jaws)):
            if step != NONE:
                words.append('{} {}'.format(step, label))
        if self.rebuild_jaws_for_count:
            words.append('change jaw count')
        return ', '.join(words) + '; rebuild joints'

    def __repr__(self):
        return 'Plan({})'.format(self.summary())


def diff(state, stack, new_soft_jaw_blanks=False):
    state = state or {}
    want_plate = (stack.get('plate') or {}).get('urn')
    want_jaws = (stack.get('jaws') or {}).get('urn')
    fixture_step = _step(state.get('fixture'), stack.get('fixture'))
    jaw_step = _step(state.get('jaws'), want_jaws)
    # New jaws whenever the holder changes (different seats) or fresh soft jaw blanks are asked for.
    if jaw_step == KEEP and (fixture_step == REPLACE or new_soft_jaw_blanks):
        jaw_step = REPLACE
    count_change = (jaw_step == KEEP and want_jaws is not None
                    and (stack.get('jaws') or {}).get('count', 2) != state.get('jaw_count', 2))
    return Plan(_step(state.get('plate'), want_plate), fixture_step, jaw_step, count_change)


def state_for(stack):
    """The state dict to store after a stack is applied successfully."""
    jaws = stack.get('jaws') or {}
    return {'stack': stack.get('id'), 'plate': (stack.get('plate') or {}).get('urn'),
            'fixture': stack.get('fixture'), 'jaws': jaws.get('urn'),
            'jaw_count': jaws.get('count', 2) if jaws else 0}


def jaw_count(stack, library):
    """How many jaw occurrences a stack needs (2 for a vise, the chosen count for a chuck)."""
    jaws = stack.get('jaws')
    if not jaws:
        return 0
    holder = library.item(stack['fixture'])
    return jaws.get('count', 2) if holder and holder['kind'] == nm.CHUCK else 2
