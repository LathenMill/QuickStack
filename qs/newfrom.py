"""New From Job: what carries over from a parent job. No Fusion dependency (tested).

The parent's settings become a "seed" on the new design. Orient reads it for its defaults exactly
like a job's own saved settings, but because it isn't the job record, the new job is still built
as a new job (no "same stack as last time", nothing kept from a previous build)."""

import uuid

# Parent setup name -> template slot (same keys as the per-setup template choices).
SETUP_KEYS = (('Prep', 'prep'), ('Op 1', 'op1'), ('Op 2', 'op2'), ('OP2 Softjaws', 'softjaw'))

# Job settings Orient uses for its defaults.
CARRY = ('machine', 'machine_name', 'stack', 'stack_name', 'stack_prep', 'stack_op2', 'stock_spec',
         'op1_grip', 'softjaw', 'dv_pct')

PARENT_OPS = "Parent job's operations"

KEEP_ORIENTATION = "Keep the parent's"
REPICK_ORIENTATION = 'Re-pick (mirrored or turned parts)'


def key_for(setup_name):
    return dict(SETUP_KEYS).get(setup_name)


def slots_for(setup_names):
    """{setup name: slot} for a parent's setups. QuickStack names match exactly. A job programmed
    without QuickStack is matched by name (softjaw, prep, op1 / setup1, op2 / setup2...), then the rest
    in order to Op 1 and Op 2. Setups past that are left out."""
    out, used = {}, set()
    for n in setup_names:
        k = key_for(n)
        if k and k not in used:
            out[n] = k
            used.add(k)
    for n in setup_names:
        if n in out:
            continue
        flat = ''.join(c for c in n.lower() if c.isalnum())
        k = ('softjaw' if 'softjaw' in flat or 'softjaws' in flat else
             'prep' if 'prep' in flat else
             'op1' if any(t in flat for t in ('op1', 'operation1', 'setup1', 'op10')) else
             'op2' if any(t in flat for t in ('op2', 'operation2', 'setup2', 'op20')) else None)
        if k and k not in used:
            out[n] = k
            used.add(k)
    for n in setup_names:
        if n in out:
            continue
        k = next((s for s in ('op1', 'op2') if s not in used), None)
        if k:
            out[n] = k
            used.add(k)
    return out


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


def check(parent_job, setup_ops, file_path, exists, plain=False):
    """Every reason New From Job can't start, before anything is created. setup_ops: {setup name:
    operation count} for the parent's QuickStack setups."""
    errs = []
    if plain:
        pass                              # programmed without QuickStack: machine and stacks picked in Orient
    elif not parent_job:
        errs.append('Pick a parent job: an open QuickStack job, or a job .f3d file on this computer.')
    elif not parent_job.get('machine') and not parent_job.get('machine_name'):
        errs.append('The parent job has no machine saved. Run Orient Part on it first.')
    if not any(n for n in (setup_ops or {}).values()):
        errs.append('The parent job has no operations in Prep, Op 1, Op 2 or OP2 Softjaws to copy.')
    if file_path is not None and not exists(file_path):
        errs.append('The new part file was not found: {}'.format(file_path))
    return errs
