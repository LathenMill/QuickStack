"""Settings > Defaults: the choices New Job and Build Job start with. No Fusion dependency.

Saved in the settings file as cfg['defaults']. A job's own saved choice always wins over these:
they only set what a new job starts with. 'generate' is the exception: not a dialog choice, it says
whether toolpaths that have never been generated are generated after Build (every job).
'milling_buttons' isn't one either: it's which QuickStack buttons show in Milling > Setup. Nor is
'op1_clear_cm': the least room Build Job wants between the part and the OP 1 jaws before it warns.
'relief_tool_cm': the Corner relief end mill Soft Jaws starts with, until a job has its own.
'relief_style': the Relief style it starts with, the same way.
'bolt_clear_cm': the least room between the pocket and the bolts modelled in the soft jaws. With less, Soft Jaws doesn't
cut (every job). 0: it cuts and only warns when it runs into one. Each user's own: not in the shop file.
'slot_cutter_cm', 'plunge_clear_cm', 'line_past_cm': the sketches Prep's toolpaths are picked from on a
dovetail fixture (dovetail.PREP_SIZES), drawn when the stock is first built.
'setup_notes': whether Build and Soft Jaws write the workholding in each setup's notes (every job).
'show_first_op': whether Build shows only the first op's workholding when it adds stacks (every job).
'jaw_rows': whether Build Job shows the jaw choices under a saved stack (every job; see jaw_choice.shown).
"""

from .library import (OP1_OFFSET, OP1_WCS_DEFAULT, OP2_WCS_DEFAULT, OP2_OFFSET_DEFAULT, WCS_PLATE_TOP, clean_wcs,
                      machine_op1_offset, machine_wcs, op1_offset, op2_wcs, op2_offset)
from . import ops as qo
from .ops import default_offset
from . import dovetail as dt
from .orient import MODE_LABELS, MODE_REL_BOX
from .softjaw import RELIEF_LABELS, RELIEF_MILL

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
# The workholding in each setup's notes, for a post that prints them (setup_notes.py).
NOTES_LABELS = ((GEN_NO, 'No'), (GEN_YES, 'Yes'))
SHOW_LABELS = ((GEN_NO, "Every op's stack"), (GEN_YES, "Only the first op's stack"))
JAW_ROW_LABELS = ((GEN_NO, 'Only under Build for this job'), (GEN_YES, 'Under every stack'))
# QuickStack buttons that can also show in Manufacture > Milling > Setup, in the order they show.
MILLING_JOB = (('QuickStack_NewJob', 'New Job'), ('QuickStack_NewFromJob', 'New From Job'),
               ('QuickStack_Orient', 'Build Job'), ('QuickStack_AdjustStock', 'Adjust Stock'),
               ('QuickStack_SoftJaws', 'Soft Jaws'), ('QuickStack_Post', 'Post'),
               ('QuickStack_Help', 'Help'))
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

# Prep's template: one from the template library (its url), the template file picked in Settings, or
# none. It isn't remembered as 'last used': a shop has one prep template.
PREP_FILE = 'file'
PREP_NONE = 'none'

SETUPS = tuple(range(1, qo.MAX_OPS + 1))                      # how many ops a new job starts with

# With no saved settings. A new key here reaches everyone who updates, even if they saved Settings
# before, so it has to be the careful choice (toolpaths: not generated). Stacks are left out (they're
# in one library), and so is the WCS (it's on each machine). op2_offset and stock_mode are also what jobs built before those were
# saved are opened with (start_value): keep them.
BUILT_IN = {'part_from': PART_FILE, 'newfrom_part_from': PART_FILE, 'face_is': FACE_DOWN,
            'setups': qo.NEW_JOB_OPS,
            'op2_offset': OP2_OFFSET_DEFAULT, 'stock_mode': MODE_REL_BOX, 'generate': GEN_NO, 'setup_notes': GEN_NO,
            'show_first_op': GEN_NO, 'jaw_rows': GEN_YES,
            'op1_clear_cm': 0.0, 'relief_tool_cm': 0.15875, 'relief_style': RELIEF_MILL, 'bolt_clear_cm': 0.0,
            'milling_buttons': MILLING_BUILT_IN, 'op1_stack': '', 'op2_stack': '',
            'prep_from': PREP_FILE, 'op1_template': TPL_LAST, 'op2_template': TPL_LAST, 'softjaw_template': TPL_LAST,
            **dt.PREP_SIZES}


def _pick(value, allowed, fallback):
    return value if value in allowed else fallback


def _length(value, fallback):
    """A length in cm, 0 or more."""
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
    return float(value) if ok else fallback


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
        'prep_from': d['prep_from'] if isinstance(d.get('prep_from'), str) and d['prep_from'] else PREP_FILE,
        'part_from': _pick(d.get('part_from'), PART_FROM, BUILT_IN['part_from']),
        'newfrom_part_from': _pick(d.get('newfrom_part_from'), NEWFROM_PART_FROM,
                                   BUILT_IN['newfrom_part_from']),
        'face_is': _pick(d.get('face_is'), FACE_IS, BUILT_IN['face_is']),
        'setups': _pick(d.get('setups'), SETUPS, BUILT_IN['setups']),
        'op2_offset': op2_offset(d.get('op2_offset')),
        'stock_mode': _pick(d.get('stock_mode'), STOCK_MODES, BUILT_IN['stock_mode']),
        'generate': _pick(d.get('generate'), GENERATE, BUILT_IN['generate']),
        'setup_notes': _pick(d.get('setup_notes'), GENERATE, BUILT_IN['setup_notes']),
        'show_first_op': _pick(d.get('show_first_op'), GENERATE, BUILT_IN['show_first_op']),
        'jaw_rows': _pick(d.get('jaw_rows'), GENERATE, BUILT_IN['jaw_rows']),
        'op1_clear_cm': _length(d.get('op1_clear_cm'), BUILT_IN['op1_clear_cm']),
        'relief_tool_cm': _length(d.get('relief_tool_cm'), 0.0) or BUILT_IN['relief_tool_cm'],
        'relief_style': _pick(d.get('relief_style'), tuple(k for k, _ in RELIEF_LABELS), BUILT_IN['relief_style']),
        'bolt_clear_cm': _length(d.get('bolt_clear_cm'), BUILT_IN['bolt_clear_cm']),
        'milling_buttons': _milling(d.get('milling_buttons')),
    }, **dt.prep_sizes(d))


def generate(cfg):
    """True when toolpaths that have never been generated are generated after the dialog closes."""
    return get(cfg)['generate'] == GEN_YES


def setup_notes(cfg):
    return get(cfg)['setup_notes'] == GEN_YES


def show_first_op(cfg):
    return get(cfg)['show_first_op'] == GEN_YES


def jaw_rows(cfg):
    return get(cfg)['jaw_rows'] == GEN_YES


def _saved_wcs(cfg, key):
    """The WCS default this computer's Settings had before it moved to the machine (0.45), or None."""
    d = (cfg or {}).get('defaults')
    return clean_wcs({key: d.get(key + '_wcs')} if isinstance(d, dict) else None)[key]


def op1_wcs(machine, cfg):
    """Where a new OP 1 setup puts its WCS: the machine's choice. A machine without one: what Settings
    had before 0.45, else Model Top Center."""
    return machine_wcs(machine, 'op1') or _saved_wcs(cfg, 'op1') or OP1_WCS_DEFAULT


def later_wcs(machine, cfg):
    """Where OP 2 and later start, the same way: the choice of the machine their stack is on."""
    return machine_wcs(machine, 'op2') or _saved_wcs(cfg, 'op2') or OP2_WCS_DEFAULT


def keep_saved_wcs(out, cfg):
    """Settings no longer shows the WCS defaults, but keeps them for machines without their own."""
    for key in ('op1', 'op2'):
        if _saved_wcs(cfg, key):
            out[key + '_wcs'] = _saved_wcs(cfg, key)
    return out


def start_value(key, rec, built, cfg):
    """What Build Job's `key` starts at: the job's saved choice; for a job built before it was
    saved, what QuickStack used then (so re-orienting doesn't quietly change it); otherwise the
    Settings default. `rec` is the job's (or New From Job parent's) record, `built` True for a job
    that has been through Build Job."""
    rec = rec or {}
    clean = {'op2_offset': op2_offset}.get(key)
    if rec.get(key) is not None and clean is not None:
        return clean(rec[key])
    if built:
        return BUILT_IN[key]
    return get(cfg)[key]


def op1_offset_start(rec, built, machine):
    """The work offset Build Job's OP 1 starts at: the job's saved one; G54 for a job built before
    it was saved; otherwise the machine's."""
    v = (rec or {}).get('op1_offset')
    if v is not None:
        return op1_offset(v)
    return OP1_OFFSET if built else machine_op1_offset(machine)


def op_not_built(n, rec):
    """True for an op a built job doesn't have yet (past its saved Setups count): its saved offset was
    only filled in, never used. Jobs from before OP 1's offset was saved are left alone."""
    try:
        return (rec or {}).get('op1_offset') is not None and n > int(rec['op_count'])
    except (KeyError, TypeError, ValueError):
        return False


def later_base(op1, machine, op_machine):
    """The OP 1 offset a later op counts up from. Its stack can be on another machine than OP 1's (OP 1
    on the rotary, OP 2 on the table): then it's that machine's OP 1 offset, not this job's (op1)."""
    if op_machine and op_machine.get('id') != (machine or {}).get('id'):
        return machine_op1_offset(op_machine)
    return op1_offset(op1)


def later_offset_start(n, rec, built, cfg, op1):
    """What OP n's (n >= 2) work offset starts at, with OP 1 on offset `op1` (see later_base): the job's saved one,
    else its usual one, moved up when OP 1 doesn't start at G54 so they don't land on the same one
    (OP 1 on G55: OP 2 G56, OP 3 G57 ...)."""
    start = op_start(n, 'offset', rec, built, cfg)
    if built or (rec or {}).get('op{}_offset'.format(n)) is not None:
        return start
    return max(start, default_offset(op1_offset(op1) + n - 1))


def op_start(n, field, rec, built, cfg, machine=None):
    """What Build Job's OP n 'wcs' or 'offset' starts at: the job's saved choice; else the WCS of
    the machine its stack is on, and the op's own work offset (OP 2's from Settings, OP 3 G56,
    OP 4 G57 ...)."""
    if field == 'wcs':
        return op2_wcs(rec['op{}_wcs'.format(n)]) if (rec or {}).get('op{}_wcs'.format(n)) else (
            OP2_WCS_DEFAULT if wcs_is_the_jobs(n, rec, built) else later_wcs(machine, cfg))
    if n == 2:
        return start_value('op2_offset', rec, built, cfg)
    v = (rec or {}).get('op{}_offset'.format(n))
    return op2_offset(v) if v is not None else default_offset(n)


def prep_zero(machine, prep_machine, offset, cfg):
    """(WCS choice, work offset) for a new Prep setup, or None for the block's own bottom center (as
    before 0.44.3). Only for shops that zero on the plate: Prep then uses the plate it sits on, with OP 1's
    offset, or on another machine that machine's OP 1 offset."""
    prep_machine = prep_machine or machine
    if op1_wcs(prep_machine, cfg) != WCS_PLATE_TOP:
        return None
    same = (prep_machine or {}).get('id') == (machine or {}).get('id')
    return WCS_PLATE_TOP, offset if same else machine_op1_offset(prep_machine)


def wcs_is_the_jobs(n, rec, built):
    """True when OP n's WCS comes from the job, so the machine's default must not replace it: it's
    saved there, or it's OP 2 of a job built before that was saved (Table Top Center then)."""
    key = 'op{}_wcs'.format(n)
    return bool((rec or {}).get(key)) or (n == 2 and bool(built) and key not in (rec or {}))


def _op_is_set_up(n, rec, built):
    """True when the job (or New From Job parent) had an OP n, so having no stack there was a choice."""
    return n <= qo.start_count(rec, built)


def stack_start(key, rec, built, cfg):
    """The id of the stack Build Job starts with for 'op1' or 'op2': the job's saved one; None when
    it was set up without one; otherwise the Settings default. '' = nothing chosen anywhere."""
    rec = rec or {}
    field = 'stack' if key == 'op1' else 'stack_' + key
    if rec.get(field):
        return rec[field]
    if (built or field in rec) and _op_is_set_up(qo.number(key), rec, built):
        return None
    return get(cfg)[key + '_stack']


def template_start(key, choices, rec, built, cfg):
    """The template Build Job starts with for a setup ('op1', 'softjaw', 'op2' ...): the job's saved
    choice (`choices`; none counts too once the job is built with that op); otherwise the Settings
    default, which may be the one used in the last Build (cfg['templates']). OP 3 and up have no default of
    their own: they start with the last one used only when OP 2 does, and otherwise with none."""
    saved = (choices or {}).get(key)
    if saved or (saved == TPL_NONE and built and _op_is_set_up(qo.number(key) or 2, rec, built)):
        return saved
    want = get(cfg)[TPL_KEYS.get(key, 'op2_template')]
    if want != TPL_LAST:
        return want if key in TPL_KEYS else TPL_NONE
    last = ((cfg or {}).get('templates') or {}).get(key)
    return last if last and last != TPL_PARENT else TPL_NONE


def prep_start(choices, cfg):
    """The template Build Job starts with for Prep: the job's saved choice, else the Settings default."""
    return (choices or {}).get('prep') or get(cfg)['prep_from']


def prep_source(choice, cfg):
    """(template file, template url) for a Prep choice; both None: no template. The parent job's
    operations (New From Job) go in by themselves, so that one means the Settings default."""
    if not choice or choice == TPL_PARENT:
        choice = get(cfg)['prep_from']
    if choice == PREP_NONE:
        return None, None
    if choice == PREP_FILE:
        return (cfg or {}).get('prep_template') or None, None
    return None, choice


def last_templates(choices, cfg):
    """What to remember as last used after a Build. The parent job's operations are no template: the
    one remembered before them stays."""
    old = (cfg or {}).get('templates') or {}
    return {k: old.get(k, TPL_NONE) if v == TPL_PARENT else v for k, v in choices.items()}


def start_machine(names_by_id, stacks, cfg):
    """The machine (name) a new job starts on: the default OP 1 stack's, or None."""
    st = stacks.get(get(cfg)['op1_stack'])
    return names_by_id.get(st['machine']) if st else None
