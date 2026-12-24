"""For other add-ins: start a QuickStack job from their own window.

    import sys, importlib
    if 'qs' in sys.modules:                          # QuickStack is running
        quickstack = importlib.import_module('qs.fusion_api')
        quickstack.stacks()                          # what New Job can start with
        quickstack.new_job('/path/to/part.step', 'Part-100', stack_id=..., stock_cm=(5.0, 5.0, 2.5))

Import it each time instead of keeping it: Stop and Run in Scripts and Add-Ins loads it again.
Call it on Fusion's main thread, after your own dialog has closed. These two functions and what they
return stay the same for other add-ins, so add to them, but don't rename or take away."""

import os

from . import newfrom, pictures


def stacks():
    """Every stack, by machine and then name: {id, name, machine, machine_name, picture}. picture is
    the path of the stack's picture (PNG), or None."""
    from .fusion_register import open_library
    lib = open_library()
    return [{'id': st['id'], 'name': st['name'], 'machine': m['id'], 'machine_name': m['name'],
             'picture': pictures.find(lib.path, st)}
            for m in lib.machine_list() for st in lib.stacks_for(m['id'])]


def new_job(part_path, name, stack_id=None, stock_cm=None, attributes=()):
    """New Job from a file on this computer, then Orient Part with this stack and stock size filled in.

    part_path: STEP, IGES, SAT, SMT or F3D. name: what the job is saved as. stack_id: from stacks().
    stock_cm: (X, Y, Z) of the stock as it sits in OP 1, for the Fixed size box. attributes: [(group,
    name, text)] to keep on the design, so your add-in knows the job when Fusion saves it.

    True once Orient Part is opening. The user still picks the face and clicks Build there, which
    saves the job (or cancels, which leaves the unsaved design open). False when the job couldn't be
    started; QuickStack has told the user why."""
    from . import fusion_job
    from .fusion_register import open_library
    ext = os.path.splitext(part_path)[1].lower()
    if ext not in fusion_job.LOCAL_CAD:
        raise ValueError('QuickStack can\'t start a job from a {} file.'.format(ext or 'nameless'))
    stack = machine = None
    if stack_id is not None:
        lib = open_library()
        stack = lib.stacks.get(stack_id)
        if stack is None:
            raise ValueError('That stack is no longer in the QuickStack library.')
        machine = lib.machines.get(stack['machine'])
    seed = newfrom.start_seed(stack, machine, stock_cm)
    return bool(fusion_job._new_job(fusion_job.SRC_FILE, None, seed=seed, job_name=name, part_path=part_path,
                                    attributes=attributes))
