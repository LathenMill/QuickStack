"""QuickStack add-in entry point: adds a QUICKSTACK tab to the Design workspace."""

import os
import sys
import traceback

import adsk.core

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# Fusion re-imports this file on Stop/Run but keeps submodules cached; drop them so
# updated files under qs/ are actually loaded.
for _name in [m for m in sys.modules if m == 'qs' or m.startswith('qs.')]:
    del sys.modules[_name]

from qs import fusion_rig, fusion_register, fusion_machines, fusion_job, fusion_softjaw, fusion_settings, fusion_manage, fusion_help  # noqa: E402

WORKSPACE = 'FusionSolidEnvironment'
EXTRA_WORKSPACES = ('CAMEnvironment',)   # same buttons in Manufacture (Orient ends there)
TAB_ID = 'QuickStackTab'
PANEL_ID = 'QuickStackPanel'
RESOURCES = os.path.join(_HERE, 'resources')


def _panel(create, workspace=WORKSPACE):
    ui = adsk.core.Application.get().userInterface
    ws = ui.workspaces.itemById(workspace)
    if ws is None:
        return None, None
    # Tab/panel ids get a workspace suffix outside Design so they never collide.
    suffix = '' if workspace == WORKSPACE else '_' + workspace
    tab = ws.toolbarTabs.itemById(TAB_ID + suffix)
    if tab is None and create:
        tab = ws.toolbarTabs.add(TAB_ID + suffix, 'QUICKSTACK')
    if tab is None:
        return None, None
    panel = tab.toolbarPanels.itemById(PANEL_ID + suffix)
    if panel is None and create:
        panel = tab.toolbarPanels.add(PANEL_ID + suffix, 'QuickStack')
    return tab, panel


_startup_handlers = []
LOG_PATH = os.path.join(os.environ.get('TEMP') or os.environ.get('TMPDIR') or os.path.expanduser('~'),
                        'QuickStack_startup.log')


def _log(msg):
    """Append a line to QuickStack_startup.log (kept short: last ~200 lines)."""
    try:
        import datetime
        lines = []
        if os.path.exists(LOG_PATH):
            with open(LOG_PATH, 'r', encoding='utf-8', errors='replace') as f:
                lines = f.read().splitlines()[-200:]
        lines.append('{}  {}'.format(datetime.datetime.now().isoformat(timespec='seconds'), msg))
        with open(LOG_PATH, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
    except Exception:
        pass


def _build():
    from qs import fusion_hublib, fusion_fixcache, fusion_preview, fusion_setup
    fusion_hublib.start()
    fusion_setup.start()
    fusion_fixcache.start()
    fusion_preview.start()
    _, panel = _panel(True)
    fusion_rig.start(panel, RESOURCES)
    fusion_register.start(panel, RESOURCES)
    fusion_machines.start(panel, RESOURCES)
    fusion_job.start(panel, RESOURCES)
    fusion_softjaw.start(panel, RESOURCES)
    fusion_manage.start(panel, RESOURCES)
    fusion_settings.start(panel, RESOURCES)
    fusion_help.start(panel, RESOURCES)
    # Mirror the buttons into the other workspaces (controls only: one set of handlers).
    for ws_id in EXTRA_WORKSPACES:
        try:
            _, extra = _panel(True, ws_id)
            if extra is None:
                continue
            for k in range(panel.controls.count):
                ctrl = panel.controls.item(k)
                try:
                    cd = ctrl.commandDefinition
                except Exception:
                    continue
                if extra.controls.itemById(cd.id) is None:
                    extra.controls.addCommand(cd).isPromoted = ctrl.isPromoted
        except Exception as ex:
            _log('mirror to {} failed: {}'.format(ws_id, ex))
    _log('tab built: {} buttons'.format(panel.controls.count))


def _safe_build(where):
    try:
        _build()
    except Exception:
        _log('build failed ({}):\n{}'.format(where, traceback.format_exc()))
        adsk.core.Application.get().userInterface.messageBox(
            'QuickStack failed to start:\n' + traceback.format_exc())


class _StartupDone(adsk.core.ApplicationEventHandler):
    def notify(self, args):
        _log('startupCompleted event')
        _safe_build('after startup')


def run(context):
    app = adsk.core.Application.get()
    startup = False
    try:
        startup = bool(context.get('IsApplicationStartup'))
    except Exception:
        pass
    try:
        complete = app.isStartupComplete
    except Exception:
        complete = True
    _log('run: startup={} complete={} path={}'.format(startup, complete, _HERE))
    if startup and not complete:
        # Fusion starts add-ins before its toolbars exist; a tab added now can be silently lost.
        h = _StartupDone()
        app.startupCompleted.add(h)
        _startup_handlers.append(h)
        return
    _safe_build('run')


def stop(context):
    try:
        from qs import fusion_hublib, fusion_fixcache, fusion_preview, fusion_setup
        fusion_hublib.stop()
        fusion_setup.stop()
        fusion_fixcache.stop()
        fusion_preview.stop()
    except Exception:
        pass
    for ws_id in EXTRA_WORKSPACES:
        try:
            tab, extra = _panel(False, ws_id)
            if extra:
                extra.deleteMe()
            if tab:
                tab.deleteMe()
        except Exception:
            pass
    try:
        tab, panel = _panel(False)
        fusion_manage.stop(panel)
        fusion_help.stop(panel)
        fusion_settings.stop(panel)
        fusion_softjaw.stop(panel)
        fusion_job.stop(panel)
        fusion_machines.stop(panel)
        fusion_register.stop(panel)
        fusion_rig.stop(panel)
        if panel:
            panel.deleteMe()
        if tab:
            tab.deleteMe()
    except Exception:
        pass
