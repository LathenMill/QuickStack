"""Library in Fusion: the library file lives in a hub folder (Data Panel) instead of on disk.

Every open downloads the latest copy to a local cache; every save uploads it again. Fusion does
not allow uploads inside a command, so uploads are queued and run from a custom event right after
the command ends. Offline, the cached copy is used read-only.
"""

import json
import os
import traceback

import adsk.core

from . import trail

FILE_BASE = 'QuickStack library'
EVENT_ID = 'QuickStack_HubLibraryUpload'
CACHE = os.path.join(os.path.expanduser('~'), 'Documents', 'QuickStack', 'hub-cache', FILE_BASE + '.json')
_handlers = []
_event = None
_pending = []


def _app():
    return adsk.core.Application.get()


def folder(cfg):
    fid = cfg.get('hub_library_folder_id')
    if not fid:
        return None
    try:
        return _app().data.findFolderById(fid)
    except Exception:
        return None


META = CACHE + '.meta.json'      # which hub version the cache came from
BASE = CACHE + '.base.json'      # the library as downloaded (for merging)


def _files(fold):
    """The library's own file(s): exactly "QuickStack library". Copies or backups with other
    names ("QuickStack library backup") are never read or deleted."""
    out = []
    for k in range(fold.dataFiles.count):
        df = fold.dataFiles.item(k)
        name = (df.name or '').strip()
        if name.lower().endswith('.json'):
            name = name[:-5]
        if name == FILE_BASE and (df.fileExtension or '').lower() == 'json':
            out.append(df)
    return out


def _stamp(df):
    try:
        return {'id': df.id, 'version': df.versionNumber}
    except Exception:
        return {}


def _read(path, default=None):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _remember(df, path):
    """Record that the cache matches hub file df (and keep a copy to merge against later)."""
    from .library import atomic_write_json
    atomic_write_json(META, _stamp(df) if df is not None else {})
    data = _read(path)
    if data is not None:
        atomic_write_json(BASE, data)


def _newest(files):
    def stamp(df):
        try:
            return (df.dateModified or 0, df.versionNumber or 0)
        except Exception:
            return (0, 0)
    return max(files, key=stamp) if files else None


def _offline(cfg, why):
    """(path, read-only reason) when the hub can't be reached: the last downloaded copy, or if there
    isn't one yet, the library on disk, never an empty library."""
    if os.path.exists(CACHE):
        return CACHE, why + ' Using the last downloaded copy, read-only.'
    disk = cfg.get('library_path') or os.path.join(os.path.expanduser('~'), 'Documents', 'QuickStack',
                                                    'library.json')
    if os.path.exists(disk):
        trail.step('hub library: offline and no downloaded copy; using the disk library ' + disk)
        return disk, why + ' Using the library on this computer, read-only.'
    return CACHE, why + ' No copy of the library is on this computer yet.'


def fetch(cfg):
    """Download the hub library to the cache. Returns (path, read_only_reason or None)."""
    fold = folder(cfg)
    if fold is None:
        return _offline(cfg, 'The library folder in Fusion could not be reached (offline?).')
    try:
        df = _newest(_files(fold))
        if df is None:
            # No library in the Fusion folder yet (a first upload that never finished, or a new
            # folder): use the newest copy on this computer and upload it, never an empty library.
            if not os.path.exists(CACHE):
                disk = cfg.get('library_path') or os.path.join(os.path.expanduser('~'), 'Documents',
                                                               'QuickStack', 'library.json')
                if os.path.exists(disk):
                    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
                    with open(disk, 'r', encoding='utf-8') as f, open(CACHE, 'w', encoding='utf-8') as g:
                        g.write(f.read())
                    trail.step('hub library: folder has no library yet; using ' + disk)
            if os.path.exists(CACHE):
                trail.step('hub library: uploading the library to the empty Fusion folder')
                queue_upload(CACHE)
            return CACHE, None
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        tmp = CACHE + '.download'
        if df.download(tmp, None) and os.path.exists(tmp):
            os.replace(tmp, CACHE)
            _remember(df, CACHE)
            return CACHE, None
    except Exception:
        trail.step('hub library download failed:\n' + traceback.format_exc())
    return _offline(cfg, 'Could not download the library from Fusion (offline?).')


def queue_upload(path):
    """Upload `path` to the hub folder once the current command has finished."""
    _pending.append(path)
    try:
        _app().fireCustomEvent(EVENT_ID, path)
    except Exception:
        pass


class _Upload(adsk.core.CustomEventHandler):
    def notify(self, args):
        from .fusion_register import load_config
        while _pending:
            path = _pending.pop(0)
            try:
                _upload(load_config(), path)
            except Exception:
                _app().userInterface.messageBox('The library was saved locally but could not be uploaded to '
                                                'Fusion:\n' + traceback.format_exc(), 'QuickStack')


def _upload(cfg, path):
    fold = folder(cfg)
    if fold is None:
        raise RuntimeError('The library folder in Fusion was not found.')
    old = _files(fold)
    # Someone else saved to the hub since we downloaded: merge their changes in first.
    newest = _newest(old)
    if newest is not None and _stamp(newest) != (_read(META, {}) or {}):
        from .library import merge_tables, atomic_write_json, SCHEMA, TABLES
        tmp = CACHE + '.theirs'
        if newest.download(tmp, None) and os.path.exists(tmp):
            theirs, ours = _read(tmp, {}), _read(path, {})
            base = _read(BASE, {}) or {}
            merged, clashes = merge_tables({t: base.get(t, {}) for t in TABLES},
                                           {t: ours.get(t, {}) for t in TABLES},
                                           {t: theirs.get(t, {}) for t in TABLES})
            merged['schema'] = SCHEMA
            atomic_write_json(path, merged)
            trail.step('hub library: merged a newer copy from Fusion ({} clash(es): {})'.format(
                len(clashes), ', '.join(clashes)))
            try:
                os.remove(tmp)
            except OSError:
                pass
        else:
            raise RuntimeError('A newer library is in Fusion but could not be downloaded to merge with, '
                               'so it was not overwritten. Your changes are saved on this computer; '
                               'save again when online.')
    # Upload under the fixed name so Fusion can version it; keep a single library file.
    named = os.path.join(os.path.dirname(path), FILE_BASE + '.json')
    if os.path.abspath(named) != os.path.abspath(path):
        with open(path, 'r', encoding='utf-8') as f, open(named, 'w', encoding='utf-8') as g:
            g.write(f.read())
    trail.step('hub library: uploading')
    fut = fold.uploadFile(named)
    for _ in range(600):                       # up to ~60 s
        st = fut.uploadState
        if st == adsk.core.UploadStates.UploadFinished:
            break
        if st == adsk.core.UploadStates.UploadFailed:
            raise RuntimeError('Fusion reported the upload failed.')
        adsk.doEvents()
        import time
        time.sleep(0.1)
    new = fut.dataFile
    # If Fusion made a separate file instead of a new version, remove the older ones (same exact
    # name only, and their contents were merged above).
    for df in old:
        if new is not None and df.id != new.id:
            try:
                df.deleteMe()
            except Exception:
                pass
    if new is not None:
        _remember(new, named)
    # Keep the offline copy current: it's what QuickStack opens when Fusion can't be reached.
    if os.path.abspath(named) != os.path.abspath(CACHE):
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(named, 'r', encoding='utf-8') as f, open(CACHE + '.tmp', 'w', encoding='utf-8') as g:
            g.write(f.read())
        os.replace(CACHE + '.tmp', CACHE)


def start():
    global _event
    app = _app()
    try:
        app.unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    _event = app.registerCustomEvent(EVENT_ID)
    h = _Upload()
    _event.add(h)
    _handlers.append(h)


def stop():
    try:
        _app().unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    _handlers.clear()
