"""Reading QuickStack's settings file safely. No Fusion dependency.

- A damaged settings file is kept (renamed config.damaged-<time>.json), never silently overwritten.
- Settings that can't be read never turn into "save jobs to the cloud": the settings dict is marked
  (UNREADABLE while the file is locked, LOST after a damaged one, until Settings is saved again)
  and where_jobs_go answers BLOCKED.
- A settings file left inside the add-in folder (older versions kept it there, and copying an
  installed add-in to someone else carries it along) is moved to the settings folder once; any
  folder or file in it that doesn't exist on this computer is dropped, so another person's
  paths never become active.
"""

import datetime
import json
import os
import time

UNREADABLE = '_unreadable'       # never written to disk: this read failed, don't save over the file
LOST = 'settings_lost'           # written to disk: the settings were damaged; Settings clears it
READ_TRIES, READ_WAIT = 5, 0.1   # a sync program (OneDrive) can hold the file for a moment

LOCAL, CLOUD, BLOCKED = 'local', 'cloud', 'blocked'


def where_jobs_go(cfg, job_is_local=False, job_in_cloud=False):
    """(LOCAL, folder), (CLOUD, None) or (BLOCKED, why). Only CLOUD may save a job to the cloud.

    job_is_local: this job was made, or already exported, with 'On this computer (never the
    cloud)' on. job_in_cloud: it already is a cloud document (the user saved it there)."""
    cfg = cfg or {}
    if cfg.get('local_jobs'):
        if cfg.get('local_folder'):
            return LOCAL, cfg['local_folder']
        return BLOCKED, ('Jobs are set to stay on this computer, but no folder is chosen. Choose it in '
                         'Settings > Where jobs are saved.')
    if cfg.get(UNREADABLE):
        return BLOCKED, ('QuickStack\'s settings file could not be read just now, so it can\'t tell whether jobs '
                         'may go to the cloud. Close anything that has it open and try again.')
    if cfg.get(LOST):
        return BLOCKED, ('QuickStack\'s settings were damaged, so it can\'t tell whether jobs may go to the cloud. '
                         'Open Settings, check Where jobs are saved, and click OK.')
    if job_is_local and not job_in_cloud:
        return BLOCKED, ('This job was started with jobs kept on this computer (never the cloud), and that is '
                         'off in Settings now. Turn it back on to export the job.')
    return CLOUD, None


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
    # 'Never the cloud' stays on without its folder: nothing is saved until one is chosen.
    return dropped


def _read(path):
    """The settings in path. A failed read is tried again for a moment (a sync program holding or
    still writing the file); then OSError (can't be read) or ValueError (damaged)."""
    for n in range(READ_TRIES):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
            if not isinstance(cfg, dict):
                raise ValueError('not a settings object')
            return cfg
        except (OSError, ValueError):
            if n == READ_TRIES - 1:
                raise
            time.sleep(READ_WAIT)


def load(config_path, old_path=None, exists=os.path.exists, now=None):
    """(settings dict, message for the user or None)."""
    if os.path.exists(config_path):
        try:
            cfg = _read(config_path)
        except ValueError:
            stamp = (now or datetime.datetime.now()).strftime('%Y%m%d-%H%M%S')
            kept = os.path.join(os.path.dirname(config_path), 'config.damaged-{}.json'.format(stamp))
            try:
                os.replace(config_path, kept)
            except OSError:
                return {UNREADABLE: True, LOST: True}, None
            try:                                       # remembered until Settings is saved again
                with open(config_path, 'w', encoding='utf-8') as f:
                    json.dump({LOST: True}, f)
            except OSError:
                pass
            return {LOST: True}, ('QuickStack\'s settings file was damaged, so it started with default settings. '
                        'The damaged file was kept as:\n{}\n\nSet your folders again in Settings. Until '
                        'then jobs are not saved anywhere.'.format(kept))
        except OSError:
            return {UNREADABLE: True}, ('QuickStack\'s settings file can\'t be read right now (another program may '
                                        'have it open):\n{}\n\nJobs are not saved until it can be read.'.format(config_path))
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
