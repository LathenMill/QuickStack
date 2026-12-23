"""New From Job: what carries over from a parent job. No Fusion dependency (tested).

The parent's settings become a "seed" on the new design. Orient reads it for its defaults exactly
like a job's own saved settings, but because it isn't the job record, the new job is still built
as a new job (no "same stack as last time", nothing kept from a previous build)."""

import uuid

from . import ops as qo
from . import orient as om

# Parent setup name -> template slot (same keys as the per-setup template choices).
SETUP_KEYS = (('Prep', 'prep'), ('OP 1', 'op1'), ('OP2 Softjaws', 'softjaw')) + tuple(
    (qo.name(qo.number(k)), k) for k in qo.all_later_keys())

# Job settings Orient uses for its defaults: OP 2 and later each have a stack, WCS, work offset and
# the side the part sits on.
CARRY = ('machine', 'machine_name', 'stack', 'stack_name', 'stack_prep', 'stock_spec',
         'op1_grip', 'softjaw', 'dv_pct', 'op_count') + tuple(
    f.format(k) for k in qo.all_later_keys()
    for f in ('stack_{}', '{}_wcs', '{}_offset', '{}_pose', '{}_turn'))

PARENT_OPS = "Parent job's operations"

KEEP_ORIENTATION = "Keep the parent's"
REPICK_ORIENTATION = 'Re-pick (mirrored or turned parts)'


def _flat(name):
    return ''.join(c for c in (name or '').lower() if c.isalnum())


def key_for(setup_name):
    """Slot for a parent setup, ignoring case, spaces and punctuation: 'OP1', 'op 1' and 'Op-1' are
    all OP 1 (users rename QuickStack's setups)."""
    return {_flat(n): k for n, k in SETUP_KEYS}.get(_flat(setup_name))


def has_parent_ops(seed, slot):
    """True when this setup may hold operations copied from the parent job: they need their picks
    checked, so QuickStack never generates them. Seeds from before the count was saved: assume so."""
    if not seed:
        return False
    return 'ops' not in seed or bool((seed['ops'] or {}).get(slot))


def soft_jaw_settings(seed):
    """The parent's Soft Jaws settings for the new job, without the gap its jaws were cut at: this
    part's jaws aren't cut yet, and the gap would count as one this job was cut at."""
    return {k: v for k, v in ((seed or {}).get('softjaw') or {}).items() if k != 'opening_cm'}


def build_seed(parent_job, parent_name, keep_orientation, repick, seed_id=None, ops=None):
    """The seed dict for the new job.

    parent_job: the parent's job record (dict). repick: {slot: ['Op name: Geometry, ...']} for
    operations whose picks don't come over. The orientation is copied only when kept: it's
    relative to the part as imported, so it fits a part modelled the same way, not a mirror."""
    seed = {k: parent_job[k] for k in CARRY if k in parent_job}
    if keep_orientation and parent_job.get('orientation'):
        seed['orientation'] = parent_job['orientation']
    seed['parent'] = parent_name
    seed['id'] = seed_id or uuid.uuid4().hex[:12]
    seed['repick'] = {k: list(v) for k, v in (repick or {}).items() if v}
    seed['ops'] = {k: int(n) for k, n in (ops or {}).items() if n}   # slot -> operations captured
    if 'dv_pct' not in seed and (parent_job.get('dovetail') or {}).get('width_cm') and parent_job.get('stock_cm'):
        # Jobs from before 0.35.5 didn't save DT %: work it out from the dovetail and stock widths.
        try:
            pct = int(round(100.0 * parent_job['dovetail']['width_cm'] / parent_job['stock_cm'][1]))
            if 50 <= pct <= 100:
                seed['dv_pct'] = pct
        except (TypeError, ValueError, IndexError, ZeroDivisionError):
            pass
    return seed


def start_seed(stack=None, machine=None, stock_cm=None, seed_id=None):
    """The seed for a job another add-in starts (fusion_api): the stack picked there and the size of
    the stock on hand, (X, Y, Z) in cm as it sits in OP 1. None when it picked neither. There is no
    parent, so nothing else is set and Orient starts the rest as for any new job."""
    if stack is None and stock_cm is None:
        return None
    seed = {'id': seed_id or uuid.uuid4().hex[:12], 'op_count': 1, 'ops': {}, 'repick': {}}
    if stack is not None:
        seed.update(machine=stack['machine'], machine_name=(machine or {}).get('name'),
                    stack=stack['id'], stack_name=stack['name'])
    if stock_cm is not None:
        size = [float(v) for v in stock_cm]
        if len(size) != 3 or not all(0 < v < float('inf') for v in size):
            raise ValueError('The stock needs three sizes above zero: X, Y and Z.')
        seed['stock_spec'] = {'mode': om.MODE_FIX_BOX, 'values': dict(zip(om.FIXED_KEYS[om.MODE_FIX_BOX], size))}
    return seed


def repick_notes(seed, slot):
    """Setup notes listing what to re-pick in this setup (template-made ops lose their picks)."""
    items = (seed or {}).get('repick', {}).get(slot) or []
    if not items:
        return []
    return ['Re-pick (came over from {} without its selections): {}'.format(
        seed.get('parent', 'the parent job'), '; '.join(items))]


def check(parent_job, setup_ops, file_path, exists):
    """Every reason New From Job can't start, before anything is created. setup_ops: {setup name:
    operation count} for the parent's QuickStack setups."""
    errs = []
    if not parent_job:
        errs.append('Pick a parent job: an open QuickStack job, or a job .f3d file on this computer.')
    elif not parent_job.get('machine') and not parent_job.get('machine_name'):
        errs.append('The parent job has no machine saved. Run Orient Part on it first.')
    # No operations is fine: the machine, stacks and stock settings still come over, and setups without
    # parent operations get their normal template.
    if file_path is not None and not exists(file_path):
        errs.append('The new part file was not found: {}'.format(file_path))
    return errs
