"""QuickStack add-in entry point: adds a QUICKSTACK tab to the Design workspace."""

import gc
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

from qs import fusion_rig, fusion_studs, fusion_register, fusion_machines, fusion_job, fusion_softjaw, fusion_post, fusion_settings, fusion_manage, fusion_help, fusion_reload, fusion_update  # noqa: E402

WORKSPACE = 'FusionSolidEnvironment'
EXTRA_WORKSPACES = ('CAMEnvironment',)   # same buttons in Manufacture (Orient ends there)
TAB_ID = 'QuickStackTab'
PANEL_ID = 'QuickStackPanel'            # 0.28 and older: one panel (removed on start)
JOB_PANEL = ('QuickStackJobPanel', 'Each job')
SETUP_PANEL = ('QuickStackSetupPanel', 'Set up')
RESOURCES = os.path.join(_HERE, 'resources')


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
    from qs import fusion_hublib, fusion_fixcache, fusion_milling, fusion_preview, fusion_setup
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
    # Each start() shows its button as an icon. Each job, in the order you use them.
    fusion_job.start(job, RESOURCES)
    fusion_softjaw.start(job, RESOURCES)
    fusion_post.start(job, RESOURCES)
    fusion_help.start(job, RESOURCES)
    # One-time set up.
    fusion_rig.start(setup, RESOURCES)
    fusion_studs.start(setup, RESOURCES)
    fusion_register.start(setup, RESOURCES)
    fusion_machines.start(setup, RESOURCES)
    fusion_manage.start(setup, RESOURCES)
    fusion_settings.start(setup, RESOURCES)
    fusion_reload.start(setup, RESOURCES)
    fusion_update.start(setup, RESOURCES)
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
                        extra.controls.addCommand(cd).isPromoted = True
            except Exception as ex:
                _log('mirror to {} failed: {}'.format(ws_id, ex))
    try:
        if not fusion_milling.start():
            _log('Milling Setup panel not found: buttons not added there')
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
    _start_save_guard()
    _start_backup()
    _start_ready()
    _check_install_folder()
    _say_reloaded()


def _say_reloaded():
    """After the Reload button: back to the QuickStack tab, which version is running now, and what's new in it."""
    try:
        import quickstack_reload
        if quickstack_reload.just_reloaded():
            from qs import __version__
            ui = adsk.core.Application.get().userInterface
            tab, _ = _panel(False, ui.activeWorkspace.id)       # Fusion went to another tab when this one was taken down
            if tab:
                tab.activate()
            news = fusion_update.news(quickstack_reload.version_before(), __version__)
            ui.messageBox('QuickStack {} is running.{}'.format(__version__, '\n\n' + news if news else ''), 'QuickStack')
    except Exception:
        _log('reload message failed:\n' + traceback.format_exc())


def _start_backup():
    try:
        from qs import fusion_backup
        fusion_backup.start()
    except Exception:
        _log('library backup failed to start:\n' + traceback.format_exc())


def _start_ready():
    try:
        from qs import fusion_ready
        fusion_ready.start()
    except Exception:
        _log('ready-made stacks failed to start:\n' + traceback.format_exc())


def _start_save_guard():
    """Keep Fusion's own Save from uploading jobs that stay on this computer. Says so if it can't."""
    try:
        from qs import fusion_saveguard
        fusion_saveguard.start()
        _log('save guard on')
    except Exception:
        _log('save guard failed:\n' + traceback.format_exc())
        adsk.core.Application.get().userInterface.messageBox(
            'QuickStack could not turn on the cloud save block. If a job must stay on this computer, don\'t use '
            'Fusion\'s Save on it: use File > Export instead.', 'QuickStack')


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


def _let_go():
    """Free every Fusion body QuickStack still holds: fixture copies, and the dialogs' own. Closing Fusion ends
    Python after its modeler, and a body freed that late crashes it."""
    for name, mod in list(sys.modules.items()):
        kept = getattr(mod, '_handlers', None) if name.startswith('qs.') else None
        if isinstance(kept, list):                       # also when a stop() before this one failed
            kept.clear()
    from qs import fusion_stack
    fusion_stack.forget_copies()
    gc.collect()                                         # a dialog and its handlers hold on to each other


def stop(context):
    try:
        from qs import fusion_saveguard
        fusion_saveguard.stop()
    except Exception:
        pass
    try:
        from qs import fusion_backup
        fusion_backup.stop()
    except Exception:
        pass
    try:
        from qs import fusion_ready
        fusion_ready.stop()
    except Exception:
        pass
    try:
        from qs import fusion_hublib, fusion_fixcache, fusion_preview, fusion_setup
        fusion_hublib.stop()
        fusion_setup.stop()
        fusion_fixcache.stop()
        fusion_preview.stop()
    except Exception:
        pass
    try:
        from qs import fusion_milling
        fusion_milling.stop()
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
        fusion_update.stop(setup)
        fusion_reload.stop(setup)
        fusion_manage.stop(setup)
        fusion_help.stop(job)
        fusion_settings.stop(setup)
        fusion_post.stop(job)
        fusion_softjaw.stop(job)
        fusion_job.stop(job)
        fusion_machines.stop(setup)
        fusion_register.stop(setup)
        fusion_studs.stop(setup)
        fusion_rig.stop(setup)
        for p in (job, setup, old):
            if p:
                p.deleteMe()
        if tab:
            tab.deleteMe()
    except Exception:
        pass
    try:
        _let_go()
    except Exception:
        pass
