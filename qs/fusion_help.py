"""Help: the QuickStack guide in a docked panel (palette) inside Fusion."""

import os
import traceback

import adsk.core

CMD_ID = 'QuickStack_Help'
PALETTE_ID = 'QuickStack_HelpPalette'
HELP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'help', 'index.html')
_handlers = []


def _ui():
    return adsk.core.Application.get().userInterface


def show():
    ui = _ui()
    pal = ui.palettes.itemById(PALETTE_ID)
    if pal is None:
        url = 'file:///' + HELP.replace('\\', '/').lstrip('/')
        pal = ui.palettes.add(PALETTE_ID, 'QuickStack help', url, True, True, True, 440, 720)
        try:
            pal.dockingState = adsk.core.PaletteDockingStates.PaletteDockStateRight
        except Exception:
            pass
    pal.isVisible = True


class _Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        class Execute(adsk.core.CommandEventHandler):
            def notify(self, a):
                try:
                    show()
                except Exception:
                    # No palette support: open the same page in the default browser.
                    try:
                        import webbrowser
                        webbrowser.open('file:///' + HELP.replace('\\', '/').lstrip('/'))
                    except Exception:
                        _ui().messageBox(traceback.format_exc(), 'QuickStack help')
        h = Execute()
        args.command.execute.add(h)
        _handlers.append(h)


def start(panel, resources):
    ui = _ui()
    from .fusion_ui import clear_command
    clear_command(ui, CMD_ID)
    cd = ui.commandDefinitions.itemById(CMD_ID) or ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'Help', 'How to use QuickStack: setting up workholding, stacks and jobs.',
        os.path.join(resources, 'help'))
    h = _Created()
    cd.commandCreated.add(h)
    _handlers.append(h)
    ctrl = panel.controls.itemById(CMD_ID) or panel.controls.addCommand(cd)
    ctrl.isPromoted = True


def stop(panel):
    ui = _ui()
    pal = ui.palettes.itemById(PALETTE_ID)
    if pal:
        pal.deleteMe()
    if panel:
        c = panel.controls.itemById(CMD_ID)
        if c:
            c.deleteMe()
    cd = ui.commandDefinitions.itemById(CMD_ID)
    if cd:
        cd.deleteMe()
    _handlers.clear()
