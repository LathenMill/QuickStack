"""Settings dialog and the Milling > Setup buttons, against the Fusion stand-in."""
import types
import unittest
from unittest import mock

from standin import FusionStandIn
from qs import defaults as D


class Inputs(object):
    """CommandInputs: groups and tabs hold more of them; ids are unique over the whole dialog."""
    def __init__(self, all_=None):
        self.all = {} if all_ is None else all_

    def _add(self, id_, name, **kw):
        assert id_ not in self.all, 'id used twice: ' + id_
        self.all[id_] = inp = types.SimpleNamespace(id=id_, name=name, children=Inputs(self.all), **kw)
        return inp

    def addTabCommandInput(self, id_, name, *_):
        return self._add(id_, name)

    addGroupCommandInput = addTabCommandInput

    def addTextBoxCommandInput(self, id_, name, text, *_):
        return self._add(id_, name, text=text)

    def addBoolValueInput(self, id_, name, box, icon, value):
        return self._add(id_, name, value=value)

    def addDropDownCommandInput(self, id_, name, style):
        inp = self._add(id_, name, selectedItem=None)

        def add(text, on, *_):
            if on:
                inp.selectedItem = types.SimpleNamespace(name=text)
        inp.listItems = types.SimpleNamespace(add=add)
        return inp

    def itemById(self, id_):
        return self.all.get(id_)


class Controls(object):
    """A toolbar panel's controls, in the order they show."""
    def __init__(self, *ids):
        self.ids = list(ids)

    def itemById(self, id_):
        if id_ not in self.ids:
            return None
        return types.SimpleNamespace(deleteMe=lambda: self.ids.remove(id_))

    def addCommand(self, cd, near='', before=True):
        at = self.ids.index(near) + (0 if before else 1) if near else len(self.ids)
        self.ids.insert(at, cd.id)
        return types.SimpleNamespace()


class SettingsDialog(FusionStandIn):
    def open(self, cfg):
        fs = self.load('fusion_settings')
        self.adsk.core.DropDownStyles.TextListDropDownStyle = 0
        self.put(mock.patch.object(fs, 'load_config', lambda: cfg))
        self.put(mock.patch.object(fs, 'library_path', lambda: 'library.json'))
        self.saved = []
        self.put(mock.patch.object(fs, 'save_config', lambda c: self.saved.append(dict(c))))
        cmd = mock.MagicMock()
        cmd.commandInputs = Inputs()
        ctl = fs._Controller(cmd)
        ctl.build()
        return ctl

    def refreshes(self):
        return [c for c in self.app.fireCustomEvent.call_args_list if c[0][0] == 'QuickStack_MillingButtons']

    def test_ok_without_a_change_keeps_every_default(self):
        cfg = {'defaults': {'part_from': 'here', 'newfrom_part_from': 'panel', 'face_is': 'up',
                            'op2_offset': 4, 'generate': 'yes', 'milling_buttons': ['QuickStack_Help']}}
        want = D.get(cfg)
        self.open(cfg).execute()
        self.assertEqual(self.saved[-1]['defaults'], want)
        self.assertEqual(self.refreshes(), [])

    def test_ticking_a_button_saves_it_and_refreshes_the_toolbar(self):
        ctl = self.open({})
        self.assertTrue(ctl.inputs.itemById('def_mill_QuickStack_NewJob').value)
        ctl.inputs.itemById('def_mill_QuickStack_NewJob').value = False
        ctl.inputs.itemById('def_mill_QuickStack_SoftJaws').value = True
        ctl.execute()
        self.assertEqual(self.saved[-1]['defaults']['milling_buttons'],
                         ['QuickStack_Orient', 'QuickStack_AdjustStock', 'QuickStack_SoftJaws'])
        self.assertEqual(len(self.refreshes()), 1)


class MillingButtons(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.controls = Controls('CreateSetupCmd', 'Other')
        panel = types.SimpleNamespace(controls=self.controls)
        ui = self.app.userInterface
        ui.workspaces.itemById().toolbarTabs.itemById().toolbarPanels.itemById.side_effect = lambda _id: panel
        ui.commandDefinitions.itemById.side_effect = lambda i: types.SimpleNamespace(id=i)
        self.fm = self.load('fusion_milling')

    def show(self, *ids):
        with mock.patch.object(self.fm, 'load_config', lambda: {'defaults': {'milling_buttons': list(ids)}}):
            self.assertTrue(self.fm.refresh())
        return self.controls.ids

    def test_chosen_ones_go_after_new_setup_in_order(self):
        self.assertEqual(self.show('QuickStack_SoftJaws', 'QuickStack_NewJob'),
                         ['CreateSetupCmd', 'QuickStack_NewJob', 'QuickStack_SoftJaws', 'Other'])
        self.assertEqual(self.show('QuickStack_Orient', 'QuickStack_NewJob'),
                         ['CreateSetupCmd', 'QuickStack_NewJob', 'QuickStack_Orient', 'Other'])
        self.assertEqual(self.show(), ['CreateSetupCmd', 'Other'])

    def test_changed_right_away_when_fusion_refuses_the_event(self):
        with mock.patch.object(self.fm, 'load_config', lambda: {'defaults': {'milling_buttons': ['QuickStack_Help']}}):
            self.app.fireCustomEvent.return_value = True
            self.fm.queue_refresh()
            self.assertEqual(self.controls.ids, ['CreateSetupCmd', 'Other'])      # the event does it
            self.app.fireCustomEvent.return_value = False
            self.fm.queue_refresh()
            self.assertEqual(self.controls.ids, ['CreateSetupCmd', 'QuickStack_Help', 'Other'])

    def test_every_button_is_a_real_command_with_that_name(self):
        made = {}
        ui = self.app.userInterface
        ui.commandDefinitions.itemById.side_effect = lambda i: None
        ui.commandDefinitions.addButtonDefinition.side_effect = \
            lambda i, name, *_: made.setdefault(i, name) and mock.MagicMock()
        for m in ('job', 'softjaw', 'help', 'rig', 'register', 'machines', 'manage', 'settings'):
            self.load('fusion_' + m).start(mock.MagicMock(), '')
        self.assertEqual(made, dict(D.MILLING_JOB + D.MILLING_SET_UP))


if __name__ == '__main__':
    unittest.main()
