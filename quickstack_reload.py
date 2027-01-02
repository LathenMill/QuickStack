"""Stops and runs QuickStack for the Reload button. Kept outside qs/ on purpose: stopping QuickStack takes
everything under qs/ down, and this has to outlive that to start it again."""

import os
import sys
import time
import traceback

import adsk
import adsk.core

EVENT_ID = 'QuickStack_ReloadEvent'
HERE = os.path.dirname(os.path.abspath(__file__))
BY_HAND = 'Use Utilities > Add-Ins > Scripts and Add-Ins to run QuickStack.'
# The events and their handlers. Never let go: they're in use while QuickStack is stopped.
_kept = globals().get('_kept', [])
_asked = [False]      # QuickStack is being started by the button (see just_reloaded)
_was = ['']           # the version that was running before


def just_reloaded():
    """True once after a reload, so QuickStack can say it's back."""
    was, _asked[0] = _asked[0], False
    return was


def version_before():
    """The version that was running before the reload, '' if it isn't known."""
    return _was[0]


def _addin(app):
    """QuickStack in Fusion's list of add-ins: the copy in this folder."""
    found = app.scripts.itemByPath(HERE)
    if found:
        return found
    same = lambda p: os.path.normcase(os.path.realpath(p))
    return next((s for s in app.scripts.itemsByName('QuickStack') if s.isAddIn and same(s.folder) == same(HERE)), None)


def reload(wait=2.0):
    """None when QuickStack was started again, else what to tell the user."""
    app = adsk.core.Application.get()
    addin = _addin(app)
    if addin is None:
        return 'Fusion doesn\'t list this copy of QuickStack, so it was left running. ' + BY_HAND
    _was[0] = getattr(sys.modules.get('qs'), '__version__', '')      # still the one in use, not the files on disk
    addin.stop()
    end = time.time() + wait
    while addin.isRunning and time.time() < end:       # run() does nothing while it's still on
        adsk.doEvents()
    if addin.isRunning:
        return 'QuickStack didn\'t stop, so it wasn\'t reloaded. ' + BY_HAND
    _asked[0] = True
    if not addin.run(False):
        _asked[0] = False
        return 'QuickStack stopped but didn\'t start again. ' + BY_HAND
    return None


class _Reload(adsk.core.CustomEventHandler):
    def notify(self, args):
        try:
            problem = reload()
        except Exception:
            _asked[0] = False
            problem = 'Reload failed. {}\n\n{}'.format(BY_HAND, traceback.format_exc())
        if problem:
            adsk.core.Application.get().userInterface.messageBox(problem, 'QuickStack')


def ask():
    """Reload as soon as Fusion is idle: the button's own command has to be over first. The event is
    registered on every click, because Fusion drops it when QuickStack stops."""
    app = adsk.core.Application.get()
    try:
        app.unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    event, handler = app.registerCustomEvent(EVENT_ID), _Reload()
    event.add(handler)
    _kept.append((event, handler))
    app.fireCustomEvent(EVENT_ID, '')          # its answer means nothing: Fusion says False and still calls it
