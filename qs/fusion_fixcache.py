"""Offline copies of the library fixtures: each fixture's solid bodies (.smt) and FM_ joint
origins (meta.json), on this computer. Filled whenever a fixture is copied online (previews, soft
jaws, jobs on this computer; not linked fixtures), or all at once from Settings, so stacks can be
placed with Fusion offline."""

import json
import os
import re

import adsk.core
import adsk.fusion

ROOT = os.path.join(os.path.expanduser('~'), 'Documents', 'QuickStack', 'fixture-cache')


def _dir(urn):
    return os.path.join(ROOT, re.sub(r'[^A-Za-z0-9_-]+', '_', urn)[-120:])


def _m4(mx):
    return [[mx.getCell(r, c) for c in range(4)] for r in range(4)]


def meta(urn):
    try:
        with open(os.path.join(_dir(urn), 'meta.json'), 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def is_current(urn, df):
    m = meta(urn)
    if m is None:
        return False
    try:
        return df is None or m.get('version') == df.versionNumber
    except Exception:
        return True


def snapshot(comp):
    """(bodies [(name, temp body)], frames {name: 4x4}) of a fixture's root component."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    bodies = []
    for b in list(comp.bRepBodies) + [x for o in comp.allOccurrences if o.isLightBulbOn
                                      for x in o.bRepBodies]:
        try:
            if b.isSolid and b.isVisible:
                bodies.append((b.name, tbm.copy(b)))
        except Exception:
            pass
    frames = {}
    for jo in comp.jointOrigins:
        try:
            frames[jo.name] = _m4(jo.transform)
        except Exception:
            pass
    return bodies, frames


def save(urn, label, df, bodies, frames):
    """Write the offline copy. Never raises: a failed cache must not stop a build."""
    try:
        d = _dir(urn)
        os.makedirs(d, exist_ok=True)
        tbm = adsk.fusion.TemporaryBRepManager.get()
        names = []
        for k, (name, tb) in enumerate(bodies):
            path = os.path.join(d, 'body{}.smt'.format(k))
            if tbm.exportToFile([tb], path):
                names.append({'name': name, 'file': os.path.basename(path)})
        if len(names) < len(bodies):
            # A body failed to export: an incomplete copy must not count as current (it could be
            # missing geometry used for collision checks). Leave no meta, so it's retried next time.
            try:
                os.remove(os.path.join(d, 'meta.json'))
            except OSError:
                pass
            return False
        try:
            version = df.versionNumber if df is not None else None
        except Exception:
            version = None
        with open(os.path.join(d, 'meta.json'), 'w', encoding='utf-8') as f:
            json.dump({'urn': urn, 'name': label, 'version': version, 'bodies': names,
                       'frames': frames}, f, indent=1)
        return True
    except Exception:
        return False


def load(urn):
    """(bodies, frames) from the offline copy, or None when this fixture was never saved here."""
    m = meta(urn)
    if m is None:
        return None
    tbm = adsk.fusion.TemporaryBRepManager.get()
    bodies = []
    for b in m.get('bodies', []):
        got = tbm.createFromFile(os.path.join(_dir(urn), b['file']))
        if not got or got.count == 0:
            return None                      # a missing body: don't build from a partial copy
        for k in range(got.count):
            bodies.append((b['name'], got.item(k)))
    if not bodies:
        return None
    return bodies, m.get('frames', {})


def has_copy(urn):
    """Is there a whole offline copy of this fixture here? Looks at the files only, so it's quick."""
    bodies = (meta(urn) or {}).get('bodies') or []
    try:
        return bool(bodies) and all(os.path.getsize(os.path.join(_dir(urn), b['file'])) > 0 for b in bodies)
    except (OSError, KeyError, TypeError):
        return False


def offline():
    """Is Fusion offline? No try/except here on purpose: this once read a misspelled name
    (isOffline) inside one, and so always answered "online". Callers show the error."""
    return bool(adsk.core.Application.get().isOffLine)      # capital L


# ---- "Save fixtures for offline": runs after the Settings command closes (opening files
# from inside a command is unreliable), via a custom event.
EVENT_ID = 'QuickStack_FixtureCacheSync'
_handlers = []
_event = None


def queue_sync():
    try:
        adsk.core.Application.get().fireCustomEvent(EVENT_ID, '')
    except Exception:
        pass


def sync_all():
    """Save every library fixture for offline use. Returns (saved, already, failed [(name, why)])."""
    from .fusion_register import open_library
    from . import fusion_stack
    lib = open_library()
    saved = already = 0
    failed = []
    items = list(lib.workholding.values())
    ui = adsk.core.Application.get().userInterface
    prog = ui.createProgressDialog()
    prog.isCancelButtonShown = True
    prog.show('QuickStack', 'Saving fixtures for offline: %v of %m', 0, max(len(items), 1), 0)
    try:
        for n, e in enumerate(items):
            if prog.wasCancelled:
                break
            prog.progressValue = n
            urn, name = e.get('urn'), e.get('name') or e.get('urn')
            try:
                df = fusion_stack._find_file(urn, name)
                if is_current(urn, df):
                    already += 1
                    continue
                fusion_stack._fixture_copy(urn, name, df)
                saved += 1
            except Exception as ex:
                failed.append((name, str(ex).splitlines()[0]))
            adsk.doEvents()
    finally:
        prog.hide()
        fusion_stack._COPY_CACHE.clear()
    return saved, already, failed


def _wait_idle(tries=300):
    """Let the command that queued this finish closing first. Opening a document while it is
    still winding down leaves the old document stuck mid-command (its tab can't be clicked)."""
    app = adsk.core.Application.get()
    for _ in range(tries):
        try:
            cmd = app.userInterface.activeCommand
        except Exception:
            cmd = 'SelectCommand'
        if cmd == 'SelectCommand':
            break
        adsk.doEvents()
    for _ in range(5):
        adsk.doEvents()


class _Sync(adsk.core.CustomEventHandler):
    def notify(self, args):
        ui = adsk.core.Application.get().userInterface
        _wait_idle()
        try:
            if offline():
                ui.messageBox('Fusion is offline. Go online, then save the fixtures for offline.', 'QuickStack')
                return
            saved, already, failed = sync_all()
            msg = ['Fixtures saved for offline use: {} new or updated, {} already up to date.'.format(saved, already)]
            if failed:
                msg.append('\nNot saved:')
                msg += ['  {}: {}'.format(n, w) for n, w in failed]
            msg.append('\nSaved in ' + ROOT)
            ui.messageBox('\n'.join(msg), 'QuickStack')
        except Exception:
            import traceback
            ui.messageBox('Saving fixtures for offline failed:\n' + traceback.format_exc(), 'QuickStack')


def start():
    global _event
    app = adsk.core.Application.get()
    try:
        app.unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    _event = app.registerCustomEvent(EVENT_ID)
    h = _Sync()
    _event.add(h)
    _handlers.append(h)


def stop():
    try:
        adsk.core.Application.get().unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    _handlers.clear()
