"""Reading QuickStack's settings file safely. No Fusion dependency.

- A damaged settings file is kept (renamed config.damaged-<time>.json), never silently overwritten.
- A settings file left inside the add-in folder (older versions kept it there, and copying an
  installed add-in to someone else carries it along) is moved to the settings folder once; any
  folder or file in it that doesn't exist on this computer is dropped, so another person's
  paths never become active.
"""

import datetime
import json
import os

# Settings that point at a folder or file on this computer.
PATH_KEYS = ('local_folder', 'library_path', 'prep_template')


def _same(a, b):
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except Exception:
        return False


def drop_foreign_paths(cfg, exists=os.path.exists):
    """Remove path settings that don't exist here. Returns the keys dropped."""
    dropped = []
    for key in PATH_KEYS:
        val = cfg.get(key)
        if not (isinstance(val, str) and val.strip()):
            continue
        here = exists(val) or (key == 'library_path' and exists(os.path.dirname(val)))
        if not here:                                   # (a new library file only needs its folder)
            cfg.pop(key)
            dropped.append(key)
    if 'local_folder' in dropped and cfg.get('local_jobs'):
        cfg['local_jobs'] = False                     # no folder to save jobs to on this computer
    return dropped


def load(config_path, old_path=None, exists=os.path.exists, now=None):
    """(settings dict, message for the user or None)."""
    if os.path.exists(config_path):
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
            if not isinstance(cfg, dict):
                raise ValueError('not a settings object')
        except ValueError:
            stamp = (now or datetime.datetime.now()).strftime('%Y%m%d-%H%M%S')
            kept = os.path.join(os.path.dirname(config_path), 'config.damaged-{}.json'.format(stamp))
            try:
                os.replace(config_path, kept)
            except OSError:
                kept = config_path
            return {}, ('QuickStack\'s settings file was damaged, so it started with default settings. '
                        'The damaged file was kept as:\n{}\n\nSet your folders again in Settings.'.format(kept))
        except OSError:
            return {}, None
        # The real settings exist: a stale copy inside the add-in folder only leaks if the folder is
        # zipped and shared, so remove it.
        if old_path and not _same(old_path, config_path) and os.path.exists(old_path):
            try:
                os.remove(old_path)
            except OSError:
                pass
        return cfg, None
    if old_path and not _same(old_path, config_path) and os.path.exists(old_path):
        try:
            with open(old_path, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
            if not isinstance(cfg, dict):
                raise ValueError('not a settings object')
        except (OSError, ValueError):
            return {}, None
        dropped = drop_foreign_paths(cfg, exists)
        try:
            os.makedirs(os.path.dirname(config_path), exist_ok=True)
            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(cfg, f, indent=2)
            os.remove(old_path)
        except OSError:
            pass
        if dropped:
            return cfg, ('Settings found inside the add-in folder pointed to folders that aren\'t on this '
                         'computer ({}), so those were cleared. Set them in Settings.'.format(', '.join(dropped)))
        return cfg, None
    return {}, None


def installed_in_data_folder(addin_dir, data_dir):
    return _same(addin_dir, data_dir)
