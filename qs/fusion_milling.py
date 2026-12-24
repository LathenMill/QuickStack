"""QuickStack buttons in Manufacture > Milling > Setup, right after New Setup.

Settings > Defaults > Milling > Setup buttons says which ones. After a change there they're put up
again once the dialog has closed: its own button may be one of them."""

import adsk.core

from . import defaults as qd
from .fusion_register import load_config

WORKSPACE, TAB, PANEL, AFTER = 'CAMEnvironment', 'MillingTab', 'CAMJobPanel', 'CreateSetupCmd'
EVENT_ID = 'QuickStack_MillingButtons'
_handlers = []


def _ui():
    return adsk.core.Application.get().userInterface


def _panel():
    ws = _ui().workspaces.itemById(WORKSPACE)
    tab = ws.toolbarTabs.itemById(TAB) if ws else None
    return tab.toolbarPanels.itemById(PANEL) if tab else None


def _remove(panel):
    for cmd_id in qd.MILLING_IDS:
        ctrl = panel.controls.itemById(cmd_id)
        if ctrl:
            ctrl.deleteMe()


def refresh():
    """Show the chosen buttons and no others. False when Fusion has no Milling > Setup panel."""
    panel = _panel()
    if panel is None:
        return False
    _remove(panel)
    after = AFTER if panel.controls.itemById(AFTER) else ''
    defs = _ui().commandDefinitions
    for cmd_id in reversed(qd.get(load_config())['milling_buttons']):   # each goes right after New Setup
        cd = defs.itemById(cmd_id)
        if cd is None:
            continue
        ctrl = panel.controls.addCommand(cd, after, False) if after else panel.controls.addCommand(cd)
        ctrl.isPromoted = True
    return True


def queue_refresh():
    """refresh() once the dialog has closed, or right away if Fusion won't take the event (it answers
    False and never calls the handler)."""
    if not adsk.core.Application.get().fireCustomEvent(EVENT_ID, ''):
        refresh()


class _Refresh(adsk.core.CustomEventHandler):
    def notify(self, args):
        try:
            from .fusion_fixcache import _wait_idle
            _wait_idle()
            refresh()
        except Exception:
            import traceback
            _ui().messageBox('The Milling > Setup buttons could not be changed:\n' + traceback.format_exc(),
                             'QuickStack')


def start():
    """Call after the commands exist. False when Fusion has no Milling > Setup panel."""
    app = adsk.core.Application.get()
    try:
        app.unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    h = _Refresh()
    app.registerCustomEvent(EVENT_ID).add(h)
    _handlers.append(h)
    return refresh()


def stop():
    try:
        adsk.core.Application.get().unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    _handlers.clear()
    panel = _panel()
    if panel:
        _remove(panel)
