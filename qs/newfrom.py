"""New From Job: what carries over from a parent job. No Fusion dependency (tested).

The parent's settings become a "seed" on the new design. Orient reads it for its defaults exactly
like a job's own saved settings, but because it isn't the job record, the new job is still built
as a new job (no "same stack as last time", nothing kept from a previous build)."""

import uuid

from . import ops as qo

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

PARENT = 'parent'      # saved template choice: use the parent job's operations


def shop_templates(choices, saved=None):
    """The template choices to remember for the next new job. "The parent job's operations" only means
    something in the job made from that parent, so the shop's own choice stays for that setup."""
    saved = saved or {}
    out = {}
    for key, val in (choices or {}).items():
        if val == PARENT:
            val = saved.get(key) if saved.get(key) != PARENT else ''
        out[key] = val or ''
    return out


KEEP_ORIENTATION = "Keep the parent's"
REPICK_ORIENTATION = 'Re-pick (mirrored or turned parts)'


def _flat(name):
    return ''.join(c for c in (name or '').lower() if c.isalnum())


def key_for(setup_name):
    """Slot for a parent setup, ignoring case, spaces and punctuation: 'OP1', 'op 1' and 'Op-1' are
    all OP 1 (users rename QuickStack's setups)."""
    return {_flat(n): k for n, k in SETUP_KEYS}.get(_flat(setup_name))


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
