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
PANEL_ID = 'QuickStackPanel'            # 0.28 and older: one panel (removed on start)
JOB_PANEL = ('QuickStackJobPanel', 'Each job')
SETUP_PANEL = ('QuickStackSetupPanel', 'Set up')
# Set up tools shown as icons; the rest sit in the Set up panel's dropdown.
SETUP_PROMOTED = ('QuickStack_Rig', 'QuickStack_Library')
RESOURCES = os.path.join(_HERE, 'resources')
# Each-job buttons also shown in Manufacture > Milling > Setup, right after New Setup.
MILLING_SETUP = ('CAMEnvironment', 'MillingTab', 'CAMJobPanel', 'CreateSetupCmd')
MILLING_BUTTONS = ('QuickStack_NewJob', 'QuickStack_Orient', 'QuickStack_AdjustStock')


def _milling_setup_panel():
    ws_id, tab_id, panel_id, _ = MILLING_SETUP
    ws = adsk.core.Application.get().userInterface.workspaces.itemById(ws_id)
    tab = ws.toolbarTabs.itemById(tab_id) if ws else None
    return tab.toolbarPanels.itemById(panel_id) if tab else None


def _add_milling_buttons():
    """New Job, Orient Part and Adjust Stock in Milling > Setup, after New Setup."""
    panel = _milling_setup_panel()
    if panel is None:
        _log('Milling Setup panel not found: buttons not added there')
        return
    after = MILLING_SETUP[3] if panel.controls.itemById(MILLING_SETUP[3]) else ''
    defs = adsk.core.Application.get().userInterface.commandDefinitions
    for cmd_id in reversed(MILLING_BUTTONS):     # each goes right after New Setup
        cd = defs.itemById(cmd_id)
        if cd is None or panel.controls.itemById(cmd_id) is not None:
            continue
        ctrl = panel.controls.addCommand(cd, after, False) if after else panel.controls.addCommand(cd)
        ctrl.isPromoted = True


def _remove_milling_buttons():
    panel = _milling_setup_panel()
    if panel is None:
        return
    for cmd_id in MILLING_BUTTONS:
        ctrl = panel.controls.itemById(cmd_id)
        if ctrl:
            ctrl.deleteMe()


def _panel(create, workspace=WORKSPACE, which=None):
    """(tab, panel) for one of the panels (JOB_PANEL / SETUP_PANEL; None = the old single panel)."""
    pid, pname = which if which else (PANEL_ID, 'QuickStack')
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
    panel = tab.toolbarPanels.itemById(pid + suffix)
    if panel is None and create:
        panel = tab.toolbarPanels.add(pid + suffix, pname)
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
    for ws_id in (WORKSPACE,) + EXTRA_WORKSPACES:      # the old single panel, if still there
        try:
            _, old = _panel(False, ws_id)
            if old is not None:
                old.deleteMe()
        except Exception:
            pass
    _, job = _panel(True, which=JOB_PANEL)
    _, setup = _panel(True, which=SETUP_PANEL)
    # Each job, in the order you use them.
    fusion_job.start(job, RESOURCES)
    fusion_softjaw.start(job, RESOURCES)
    fusion_help.start(job, RESOURCES)
    # One-time set up.
    fusion_rig.start(setup, RESOURCES)
    fusion_register.start(setup, RESOURCES)
    fusion_machines.start(setup, RESOURCES)
    fusion_manage.start(setup, RESOURCES)
    fusion_settings.start(setup, RESOURCES)
    for k in range(setup.controls.count):
        ctrl = setup.controls.item(k)
        try:
            ctrl.isPromoted = ctrl.id in SETUP_PROMOTED
        except Exception:
            pass
    # Mirror the buttons into the other workspaces (controls only: one set of handlers).
    for ws_id in EXTRA_WORKSPACES:
        for which, panel in ((JOB_PANEL, job), (SETUP_PANEL, setup)):
            try:
                _, extra = _panel(True, ws_id, which)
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
    try:
        _add_milling_buttons()
    except Exception as ex:
        _log('Milling Setup buttons failed: {}'.format(ex))
    _log('tab built: {} + {} buttons'.format(job.controls.count, setup.controls.count))


def _safe_build(where):
    try:
        _build()
    except Exception:
        _log('build failed ({}):\n{}'.format(where, traceback.format_exc()))
        adsk.core.Application.get().userInterface.messageBox(
            'QuickStack failed to start:\n' + traceback.format_exc())
        return
    _check_install_folder()


def _check_install_folder():
    """Warn if the add-in sits in Documents/QuickStack, the folder that holds the library and
    settings: replacing or moving the add-in folder would take them with it."""
    try:
        from qs import config_file
        from qs.fusion_register import ADDIN_DIR, CONFIG_DIR
        if config_file.installed_in_data_folder(ADDIN_DIR, CONFIG_DIR):
            adsk.core.Application.get().userInterface.messageBox(
                'QuickStack is installed in\n{}\n\nThat is also where it keeps your library and settings, '
                'so replacing or moving the add-in folder would take them with it.\n\nMove the add-in to '
                'Fusion\'s AddIns folder (see INSTALL.md) and leave this folder for your data.'.format(CONFIG_DIR),
                'QuickStack')
    except Exception:
        pass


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
    try:
        _remove_milling_buttons()
    except Exception:
        pass
    for ws_id in EXTRA_WORKSPACES:
        try:
            for which in (JOB_PANEL, SETUP_PANEL, None):
                tab, extra = _panel(False, ws_id, which)
                if extra:
                    extra.deleteMe()
            if tab:
                tab.deleteMe()
        except Exception:
            pass
    try:
        _, job = _panel(False, which=JOB_PANEL)
        _, setup = _panel(False, which=SETUP_PANEL)
        tab, old = _panel(False)
        fusion_manage.stop(setup)
        fusion_help.stop(job)
        fusion_settings.stop(setup)
        fusion_softjaw.stop(job)
        fusion_job.stop(job)
        fusion_machines.stop(setup)
        fusion_register.stop(setup)
        fusion_rig.stop(setup)
        for p in (job, setup, old):
            if p:
                p.deleteMe()
        if tab:
            tab.deleteMe()
    except Exception:
        pass
