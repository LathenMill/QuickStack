"""Settings > Defaults: the choices New Job and Orient Part start with. No Fusion dependency.

Saved in the settings file as cfg['defaults']. A job's own saved choice always wins over these:
they only set what a new job starts with.
"""

from .library import OP2_WCS_DEFAULT, OP2_OFFSET_DEFAULT, op2_wcs, op2_offset
from .orient import MODE_LABELS, MODE_REL_BOX

PART_FILE, PART_OPEN, PART_HERE, PART_PANEL = 'file', 'open', 'here', 'panel'
PART_FROM = (PART_FILE, PART_OPEN, PART_HERE, PART_PANEL)
NEWFROM_PART_FROM = (PART_FILE, PART_OPEN, PART_PANEL)     # New From Job always copies the part
FACE_DOWN, FACE_UP = 'down', 'up'
FACE_IS = (FACE_DOWN, FACE_UP)
STOCK_MODES = tuple(k for k, _ in MODE_LABELS)

BUILT_IN = {'part_from': PART_FILE, 'newfrom_part_from': PART_FILE, 'face_is': FACE_DOWN, 'op2_wcs': OP2_WCS_DEFAULT,
            'op2_offset': OP2_OFFSET_DEFAULT, 'stock_mode': MODE_REL_BOX}


def _pick(value, allowed, fallback):
    return value if value in allowed else fallback


def get(cfg):
    """The defaults from settings, each one checked (anything unknown falls back to the built-in)."""
    d = (cfg or {}).get('defaults')
    d = d if isinstance(d, dict) else {}
    return {
        'part_from': _pick(d.get('part_from'), PART_FROM, BUILT_IN['part_from']),
        'newfrom_part_from': _pick(d.get('newfrom_part_from'), NEWFROM_PART_FROM,
                                   BUILT_IN['newfrom_part_from']),
        'face_is': _pick(d.get('face_is'), FACE_IS, BUILT_IN['face_is']),
        'op2_wcs': op2_wcs(d.get('op2_wcs')),
        'op2_offset': op2_offset(d.get('op2_offset')),
        'stock_mode': _pick(d.get('stock_mode'), STOCK_MODES, BUILT_IN['stock_mode']),
    }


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

