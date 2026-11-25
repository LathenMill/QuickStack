"""Show in 3D: a stack from the library placed in a new, unsaved design (no part, no stock).
Runs after the Library dialog closes (a custom event), since opening a document from inside a
command is unreliable."""

import json
import traceback

import adsk.core
import adsk.fusion

from . import trail

EVENT_ID = 'QuickStack_ShowStack'
_handlers = []


def queue(stack_id, opening_cm):
    try:
        adsk.core.Application.get().fireCustomEvent(EVENT_ID, json.dumps(
            {'stack': stack_id, 'opening_cm': opening_cm}))
    except Exception:
        pass


def show(stack_id, opening_cm):
    from .fusion_register import open_library
    from . import fusion_stack
    app = adsk.core.Application.get()
    lib = open_library()
    stack = lib.stacks.get(stack_id)
    if stack is None:
        raise RuntimeError('That stack is no longer in the library.')
    machine = lib.machines.get(stack.get('machine'), {}).get('name', '?')
    trail.start('Show in 3D: {} > {}'.format(machine, stack['name']))
    doc = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
    design = adsk.fusion.Design.cast(app.activeProduct)
    design.designType = adsk.fusion.DesignTypes.ParametricDesignType
    try:
        design.rootComponent.name = 'Stack preview - {} - {}'.format(machine, stack['name'])
    except Exception:
        pass
    res = fusion_stack.place_stack(design, lib, stack, opening_cm, 0.0, preview=True)
    try:
        from .fusion_job import _hide_rigging
        _hide_rigging(design)
    except Exception:
        pass
    try:
        app.activeViewport.fit()
    except Exception:
        pass
    trail.step('Show in 3D: done')
    return doc, res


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


class _Show(adsk.core.CustomEventHandler):
    def notify(self, args):
        ui = adsk.core.Application.get().userInterface
        try:
            _wait_idle()
            data = json.loads(args.additionalInfo)
            show(data['stack'], data['opening_cm'])
        except Exception as ex:
            from . import __version__
            ui.messageBox('Show in 3D failed:\n{}\n\nQuickStack {}, last step: {}'.format(
                ex if isinstance(ex, RuntimeError) else traceback.format_exc(), __version__, trail.LAST[0]),
                'QuickStack')


def start():
    app = adsk.core.Application.get()
    try:
        app.unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    ev = app.registerCustomEvent(EVENT_ID)
    h = _Show()
    ev.add(h)
    _handlers.append(h)


def stop():
    try:
        adsk.core.Application.get().unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    _handlers.clear()
