"""QuickPath, a separate add-in that picks the tools and makes the toolpaths for the soft jaws.

QuickStack only starts it: its button exists while it's running, and its event does what the button does. Nothing of
it is imported, so either add-in works without the other. QuickPath shows its own message when it's done."""

import json

import adsk.core

from . import trail

# QuickPath's names. They have to stay the same there (its CLAUDE.md says so).
BUTTON = 'QuickPath_softJaws'
EVENT = 'QuickPath_deferredAction'
ACTION = 'softJaws'
SETTING = 'quickpath_softjaws'      # config.json, this computer only: the box as it was last time


def running():
    return adsk.core.Application.get().userInterface.commandDefinitions.itemById(BUTTON) is not None


def remember(on):
    """The next Soft Jaws starts with the box like this."""
    from .fusion_register import load_config, save_config
    try:
        cfg = load_config()
        if bool(cfg.get(SETTING)) != on:
            cfg[SETTING] = on
            save_config(cfg)
    except Exception as ex:                 # only the box: it never stops the cut
        trail.step('quickpath: box not remembered ({})'.format(ex))


def queue():
    """Start it once the command has closed and the setups are complete (fixtures on, old stack gone)."""
    from . import fusion_setup
    fusion_setup.queue_last(_start)
    trail.step('quickpath: starts after the dialog closes')


def _start():
    app = adsk.core.Application.get()
    if not running():
        app.userInterface.messageBox('The jaws are cut, but no toolpaths were made: QuickPath isn\'t running any more. '
                                     'Start it in Scripts and Add-Ins, then click Soft Jaw Toolpaths.',
                                     'QuickStack Soft Jaws')
        return
    trail.step('quickpath: started')
    app.fireCustomEvent(EVENT, json.dumps({'action': ACTION, 'arg': None}))
