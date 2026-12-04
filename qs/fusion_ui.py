"""Startup helpers shared by the commands."""

import adsk.core


def clear_command(ui, cmd_id):
    """Remove a command definition and its toolbar buttons left by an earlier or second copy of
    QuickStack, so this copy registers it fresh. Reusing a leftover definition keeps the old
    copy's handler attached too, and every dialog is then built twice."""
    try:
        for k in range(ui.allToolbarPanels.count):
            c = ui.allToolbarPanels.item(k).controls.itemById(cmd_id)
            if c:
                c.deleteMe()
    except Exception:
        pass
    try:
        cd = ui.commandDefinitions.itemById(cmd_id)
        if cd:
            cd.deleteMe()
    except Exception:
        pass
