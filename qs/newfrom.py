"""New From Job: what carries over from a parent job. No Fusion dependency (tested).

The parent's settings become a "seed" on the new design. Orient reads it for its defaults exactly
like a job's own saved settings, but because it isn't the job record, the new job is still built
as a new job (no "same stack as last time", nothing kept from a previous build)."""

import uuid

# Parent setup name -> template slot (same keys as the per-setup template choices).
SETUP_KEYS = (('Prep', 'prep'), ('Op 1', 'op1'), ('Op 2', 'op2'), ('OP2 Softjaws', 'softjaw'))

# Job settings Orient uses for its defaults.
CARRY = ('machine', 'machine_name', 'stack', 'stack_name', 'stack_prep', 'stack_op2', 'stock_spec',
         'op1_grip', 'softjaw')

KEEP_ORIENTATION = "Keep the parent's"
REPICK_ORIENTATION = 'Re-pick (mirrored or turned parts)'


def key_for(setup_name):
    return dict(SETUP_KEYS).get(setup_name)


def build_seed(parent_job, parent_name, keep_orientation, repick, seed_id=None):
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
    if not any(n for n in (setup_ops or {}).values()):
        errs.append('The parent job has no operations in Prep, Op 1, Op 2 or OP2 Softjaws to copy.')
    if file_path is not None and not exists(file_path):
        errs.append('The new part file was not found: {}'.format(file_path))
    return errs
