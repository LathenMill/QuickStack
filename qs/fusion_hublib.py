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


def _files(fold):
    out = []
    for k in range(fold.dataFiles.count):
        df = fold.dataFiles.item(k)
        if df.name.startswith(FILE_BASE) and (df.fileExtension or '').lower() == 'json':
            out.append(df)
    return out


def _newest(files):
    def stamp(df):
        try:
            return (df.dateModified or 0, df.versionNumber or 0)
        except Exception:
            return (0, 0)
    return max(files, key=stamp) if files else None


def fetch(cfg):
    """Download the hub library to the cache. Returns (path, read_only_reason or None)."""
    fold = folder(cfg)
    if fold is None:
        return CACHE, ('The library folder in Fusion could not be found (offline?). Using the last '
                       'downloaded copy, read-only.')
    try:
        df = _newest(_files(fold))
        if df is None:
            return CACHE, None                 # empty folder: the first save uploads the library
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        tmp = CACHE + '.download'
        if df.download(tmp, None) and os.path.exists(tmp):
            os.replace(tmp, CACHE)
            return CACHE, None
    except Exception:
        trail.step('hub library download failed:\n' + traceback.format_exc())
    return CACHE, 'Could not download the library from Fusion (offline?). Using the last copy, read-only.'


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
    # If Fusion made a separate file instead of a new version, remove the older ones.
    for df in old:
        if new is not None and df.id != new.id:
            try:
                df.deleteMe()
            except Exception:
                pass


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
