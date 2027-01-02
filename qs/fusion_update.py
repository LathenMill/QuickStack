"""Check for Updates: what's new on GitHub, and installing it with one click. The work is in updates.py."""

import importlib
import os
import traceback

import adsk.core

from . import updates as U

CMD_ID = 'QuickStack_Update'
TITLE = 'QuickStack Updates'
BY_HAND = 'To install it by hand, download the zip from\n' + U.PAGE
_handlers = []


def _ui():
    return adsk.core.Application.get().userInterface


def check():
    """What the button does."""
    from . import __version__ as current
    from .fusion_register import ADDIN_DIR, CONFIG_DIR
    ui = _ui()
    there = U.on_disk(ADDIN_DIR)
    if there and there != current:
        ui.messageBox('QuickStack {} is running, but {} is in the add-in folder. Click Reload to start that one, then check '
                      'for updates again.'.format(current, there), TITLE)
        return
    try:
        found = U.look(current)
    except U.UpdateError as ex:
        ui.messageBox('You have QuickStack {}. {}'.format(current, ex), TITLE)
        return
    if not found or U.number(found[0].version) <= U.number(current):
        ui.messageBox('You have QuickStack {}. {}'.format(current, 'The newest release is {}.'.format(found[0].version)
                                                         if found and found[0].version != current else
                                                         'That\'s the newest version.' if found else
                                                         'No releases were found on GitHub.'), TITLE)
        return
    new = found[0].version
    text = 'QuickStack {} is out. You have {}.'.format(new, current)
    lines = U.whats_new(found, current, new)
    if lines:
        text += '\n\nWhat changed:\n' + U.bullets(lines)
    why = U.refusal(ADDIN_DIR, current, found)
    if why:
        ui.messageBox('{}\n\n{}'.format(text, why), TITLE)
        return
    backups = os.path.join(CONFIG_DIR, 'old-versions')
    text += ('\n\nInstall it now? QuickStack reloads itself. Your library, settings and jobs aren\'t touched, and the '
             'version you have is saved in\n' + backups)
    if ui.messageBox(text, TITLE, adsk.core.MessageBoxButtonTypes.YesNoButtonType) != adsk.core.DialogResults.DialogYes:
        return
    try:
        U.update(ADDIN_DIR, current, found, backups)
    except U.UpdateError as ex:
        ui.messageBox('QuickStack {} was not installed.\n\n{}\n\n{}'.format(new, ex, BY_HAND), TITLE)
        return
    import quickstack_reload
    importlib.reload(quickstack_reload).ask()          # the one that was just installed


def news(old, new):
    """What changed between two versions, for the message after a reload. '' when it isn't known."""
    a, b = U.number(old), U.number(new)
    if a is None or b is None or b <= a:
        return ''
    try:
        lines = U.whats_new(U.look(old), old, new)
    except U.UpdateError:
        return ''
    return 'What changed since {}:\n{}'.format(old, U.bullets(lines)) if lines else ''


class _Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        class Execute(adsk.core.CommandEventHandler):
            def notify(self, a):
                try:
                    check()
                except Exception:
                    _ui().messageBox(traceback.format_exc(), TITLE)
        h = Execute()
        args.command.execute.add(h)
        _handlers.append(h)


def start(panel, resources):
    ui = _ui()
    from .fusion_ui import clear_command
    clear_command(ui, CMD_ID)
    cd = ui.commandDefinitions.itemById(CMD_ID) or ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'Check for Updates', 'See if there is a newer QuickStack, what changed in it, and install it.',
        os.path.join(resources, 'update'))
    h = _Created()
    cd.commandCreated.add(h)
    _handlers.append(h)
    ctrl = panel.controls.itemById(CMD_ID) or panel.controls.addCommand(cd)
    ctrl.isPromoted = True


def stop(panel):
    ui = _ui()
    if panel:
        c = panel.controls.itemById(CMD_ID)
        if c:
            c.deleteMe()
    cd = ui.commandDefinitions.itemById(CMD_ID)
    if cd:
        cd.deleteMe()
    _handlers.clear()
