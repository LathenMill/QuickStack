"""Settings > Defaults: the choices New Job and Orient Part start with. No Fusion dependency.

Saved in the settings file as cfg['defaults']. A job's own saved choice always wins over these:
they only set what a new job starts with. 'generate' is the exception: not a dialog choice, it says
whether toolpaths that have never been generated are generated after Build (every job).
'milling_buttons' isn't one either: it's which QuickStack buttons show in Milling > Setup.
"""

from .library import OP1_WCS, OP2_WCS_DEFAULT, OP2_OFFSET_DEFAULT, machine_wcs, op2_wcs, op2_offset
from . import ops as qo
from .ops import default_offset
from .orient import MODE_LABELS, MODE_REL_BOX

PART_FILE, PART_OPEN, PART_HERE, PART_PANEL = 'file', 'open', 'here', 'panel'
PART_FROM = (PART_FILE, PART_OPEN, PART_HERE, PART_PANEL)
NEWFROM_PART_FROM = (PART_FILE, PART_OPEN, PART_PANEL)     # New From Job always copies the part
FACE_DOWN, FACE_UP = 'down', 'up'
FACE_IS = (FACE_DOWN, FACE_UP)
STOCK_MODES = tuple(k for k, _ in MODE_LABELS)
# Toolpaths that have never been generated (new or existing setup): generated after the dialog closes, or left for the user.
GEN_NO, GEN_YES = 'no', 'yes'
GENERATE = (GEN_NO, GEN_YES)
GENERATE_LABELS = ((GEN_NO, "No, I'll click Generate"), (GEN_YES, 'Yes, after Build'))
# QuickStack buttons that can also show in Manufacture > Milling > Setup, in the order they show.
MILLING_JOB = (('QuickStack_NewJob', 'New Job'), ('QuickStack_NewFromJob', 'New From Job'),
               ('QuickStack_Orient', 'Orient Part'), ('QuickStack_AdjustStock', 'Adjust Stock'),
               ('QuickStack_SoftJaws', 'Soft Jaws'), ('QuickStack_Help', 'Help'))
MILLING_SET_UP = (('QuickStack_Rig', 'Rig'), ('QuickStack_Register', 'Register Workholding'),
                  ('QuickStack_Machine', 'Machine'), ('QuickStack_Stack', 'Stack'),
                  ('QuickStack_Library', 'Library'), ('QuickStack_Settings', 'Settings'))
MILLING_IDS = tuple(k for k, _ in MILLING_JOB + MILLING_SET_UP)
MILLING_BUILT_IN = ['QuickStack_NewJob', 'QuickStack_Orient', 'QuickStack_SoftJaws']

# Stacks and templates a new job starts with. '' = no stack chosen here / no template.
STACK_KEYS = ('op1_stack', 'op2_stack')                       # library stack ids
TPL_LAST = 'last'                                             # the template picked in the last Build
TPL_NONE = ''
TPL_PARENT = 'parent'                                         # New From Job: the parent job's operations
TPL_KEYS = {'op1': 'op1_template', 'op2': 'op2_template', 'softjaw': 'softjaw_template'}

OP1_WCS_MACHINE = ''               # OP 1 WCS: whatever the machine is set to (Machine)

SETUPS = tuple(range(1, qo.MAX_OPS + 1))                      # how many ops a new job starts with

# With no saved settings: the choices the shop uses. Stacks are left out (they're in one library) and
# so is OP 1's WCS (it would take over from what each machine is set to). op2_wcs, op2_offset and
# stock_mode are also what jobs built before those were saved are opened with (start_value): keep them.
BUILT_IN = {'op1_wcs': OP1_WCS_MACHINE, 'part_from': PART_HERE, 'newfrom_part_from': PART_OPEN, 'face_is': FACE_DOWN,
            'setups': qo.NEW_JOB_OPS,
            'op2_wcs': OP2_WCS_DEFAULT,
            'op2_offset': OP2_OFFSET_DEFAULT, 'stock_mode': MODE_REL_BOX, 'generate': GEN_YES,
            'milling_buttons': MILLING_BUILT_IN, 'op1_stack': '', 'op2_stack': '',
            'op1_template': TPL_LAST, 'op2_template': TPL_LAST, 'softjaw_template': TPL_LAST}


def _pick(value, allowed, fallback):
    return value if value in allowed else fallback


def _milling(value):
    """The chosen Milling > Setup buttons, in toolbar order. None ticked ([]) is a choice too."""
    if not isinstance(value, (list, tuple)):
        value = MILLING_BUILT_IN
    return [k for k in MILLING_IDS if k in value]


def get(cfg):
    """The defaults from settings, each one checked (anything unknown falls back to the built-in)."""
    d = (cfg or {}).get('defaults')
    d = d if isinstance(d, dict) else {}
    text = {k: d[k] if isinstance(d.get(k), str) else BUILT_IN[k] for k in STACK_KEYS + tuple(TPL_KEYS.values())}
    return dict(text, **{
        'part_from': _pick(d.get('part_from'), PART_FROM, BUILT_IN['part_from']),
        'newfrom_part_from': _pick(d.get('newfrom_part_from'), NEWFROM_PART_FROM,
                                   BUILT_IN['newfrom_part_from']),
        'face_is': _pick(d.get('face_is'), FACE_IS, BUILT_IN['face_is']),
        'setups': _pick(d.get('setups'), SETUPS, BUILT_IN['setups']),
        'op1_wcs': _pick(d.get('op1_wcs'), OP1_WCS, BUILT_IN['op1_wcs']),
        'op2_wcs': op2_wcs(d.get('op2_wcs')),
        'op2_offset': op2_offset(d.get('op2_offset')),
        'stock_mode': _pick(d.get('stock_mode'), STOCK_MODES, BUILT_IN['stock_mode']),
        'generate': _pick(d.get('generate'), GENERATE, BUILT_IN['generate']),
        'milling_buttons': _milling(d.get('milling_buttons')),
    })


def generate(cfg):
    """True when toolpaths that have never been generated are generated after the dialog closes."""
    return get(cfg)['generate'] == GEN_YES


def op1_wcs(machine, cfg):
    """Where a new OP 1 setup puts its WCS: the Settings choice, else the machine's own."""
    return get(cfg)['op1_wcs'] or machine_wcs(machine)


def start_value(key, rec, built, cfg):
    """What Orient Part's `key` starts at: the job's saved choice; for a job built before it was
    saved, what QuickStack used then (so re-orienting doesn't quietly change it); otherwise the
    Settings default. `rec` is the job's (or New From Job parent's) record, `built` True for a job
    that has been through Orient Part."""
    rec = rec or {}
    clean = {'op2_wcs': op2_wcs, 'op2_offset': op2_offset}.get(key)
    if rec.get(key) is not None and clean is not None:
        return clean(rec[key])
    if built:
        return BUILT_IN[key]
    return get(cfg)[key]


def op_start(n, field, rec, built, cfg):
    """What Orient Part's OP n 'wcs' or 'offset' starts at. OP 2: as start_value. Later ops: the
    job's saved choice, else the Settings OP 2 WCS default and the op's own work offset (OP 3 G56,
    OP 4 G57 ...)."""
    if n == 2:
        return start_value('op2_' + field, rec, built, cfg)
    v = (rec or {}).get('op{}_{}'.format(n, field))
    if field == 'wcs':
        return op2_wcs(v) if v is not None else get(cfg)['op2_wcs']
    return op2_offset(v) if v is not None else default_offset(n)


def _op_is_set_up(n, rec, built):
    """True when the job (or New From Job parent) had an OP n, so having no stack there was a choice."""
    return n <= qo.start_count(rec, built)


def stack_start(key, rec, built, cfg):
    """The id of the stack Orient Part starts with for 'op1' or 'op2': the job's saved one; None when
    it was set up without one; otherwise the Settings default. '' = nothing chosen anywhere."""
    rec = rec or {}
    field = 'stack' if key == 'op1' else 'stack_' + key
    if rec.get(field):
        return rec[field]
    if (built or field in rec) and _op_is_set_up(qo.number(key), rec, built):
        return None
    return get(cfg)[key + '_stack']


def template_start(key, choices, rec, built, cfg):
    """The template Orient Part starts with for a setup ('op1', 'softjaw', 'op2' ...): the job's saved
    choice (`choices`; none counts too once the job is built with that op); otherwise the Settings
    default, which may be the one used in the last Build (cfg['templates'])."""
    saved = (choices or {}).get(key)
    if saved or (saved == TPL_NONE and built and _op_is_set_up(qo.number(key) or 2, rec, built)):
        return saved
    want = get(cfg).get(TPL_KEYS.get(key), TPL_LAST)
    if want != TPL_LAST:
        return want
    last = ((cfg or {}).get('templates') or {}).get(key)
    return last if last and last != TPL_PARENT else TPL_NONE


def last_templates(choices, cfg):
    """What to remember as last used after a Build. The parent job's operations are no template: the
    one remembered before them stays."""
    old = (cfg or {}).get('templates') or {}
    return {k: old.get(k, TPL_NONE) if v == TPL_PARENT else v for k, v in choices.items()}


def start_machine(names_by_id, stacks, cfg):
    """The machine (name) a new job starts on: the default OP 1 stack's, or None."""
    st = stacks.get(get(cfg)['op1_stack'])
    return names_by_id.get(st['machine']) if st else None
