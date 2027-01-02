"""Make toolpaths in Soft Jaws: starting the QuickPath add-in, and keeping QuickStack's own generating out of its way."""

import json
import types
import unittest
from unittest import mock

from standin import FusionStandIn


class Start(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.qp, self.fs = self.load('fusion_quickpath'), self.load('fusion_setup')
        self.put(mock.patch.object(self.fs.threading, 'Timer'))
        self.put(mock.patch.object(self.fs, '_doc_token', return_value='doc'))
        self.put(mock.patch.object(self.fs, '_refresh_cam'))
        self.put(mock.patch.object(self.fs, '_old_stacks', return_value=[]))
        self.buttons = self.app.userInterface.commandDefinitions.itemById
        self.buttons.side_effect = lambda key: 'button' if key == self.qp.BUTTON else None

    def started(self):
        return [c.args for c in self.app.fireCustomEvent.call_args_list if c.args[0] == self.qp.EVENT]

    def test_running_is_told_from_its_button(self):
        self.assertTrue(self.qp.running())
        self.buttons.side_effect = lambda key: None
        self.assertFalse(self.qp.running())

    def test_starts_after_the_message_and_the_other_work(self):
        order = []
        with self.fs.executing():
            self.qp.queue()
            self.fs.queue_call(lambda: order.append(len(self.started())))
            self.fs._Attach().notify(None)
            self.assertEqual(self.started(), [])            # the message about the cut is still showing
        self.fs._Attach().notify(None)
        self.assertEqual(order, [0])
        [(_, info)] = self.started()
        self.assertEqual(json.loads(info), {'action': 'softJaws', 'arg': None})
        self.assertEqual(self.boxes, [])

    def test_stopped_in_the_meantime(self):
        self.qp.queue()
        self.buttons.side_effect = lambda key: None
        self.fs._Attach().notify(None)
        self.assertEqual(self.started(), [])
        self.assertIn('no toolpaths were made', self.boxes[0])


class Box(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.qp, reg = self.load('fusion_quickpath'), self.load('fusion_register')
        self.cfg = {'other': 1}
        self.put(mock.patch.object(reg, 'load_config', side_effect=lambda: dict(self.cfg)))
        self.save = self.put(mock.patch.object(reg, 'save_config'))

    def test_remembered_only_when_it_changed(self):
        self.qp.remember(False)
        self.save.assert_not_called()
        self.qp.remember(True)
        self.save.assert_called_once_with({'other': 1, self.qp.SETTING: True})

    def test_settings_that_cannot_be_saved_do_not_stop_the_cut(self):
        self.save.side_effect = RuntimeError('unreadable')
        self.qp.remember(True)


class NoDoubleWork(FusionStandIn):
    """With the box ticked, QuickStack adds its template but generates nothing and doesn't say to do it by hand."""
    def setUp(self):
        super().setUp()
        self.fs, self.ft = self.load('fusion_setup'), self.load('fusion_templates')
        self.stack = self.load('fusion_stack')
        self.put(mock.patch.object(self.ft, 'apply', return_value=['op']))
        self.put(mock.patch.object(self.ft, 'job_choices', return_value={'softjaw': 'cloud://jaws'}))
        self.put(mock.patch.object(self.ft, 'generate_on', return_value=True))
        self.parent = self.put(mock.patch.object(self.ft, 'apply_captured', return_value=False))
        self.generate = self.put(mock.patch.object(self.ft, 'queue_generate'))

    def toolpaths(self, quickpath):
        notes = []
        self.fs._softjaw_toolpaths('cam', 'setup', 'design', notes, quickpath)
        return notes

    def test_new_setup(self):
        self.assertEqual(self.toolpaths(True), [])
        self.ft.apply.assert_called_once()
        self.generate.assert_not_called()
        self.assertEqual(len(self.toolpaths(False)), 1)
        self.generate.assert_called_once()

    def test_operations_from_the_parent_job(self):
        self.parent.side_effect = lambda setup, design, slot, notes: notes.append('re-pick them') or True
        self.assertEqual(self.toolpaths(True), [])
        self.assertEqual(self.toolpaths(False), ['re-pick them'])

    def test_a_parent_problem_is_still_told(self):
        self.parent.side_effect = lambda setup, design, slot, notes: bool(notes.append('not applied: x'))
        self.assertEqual(self.toolpaths(True), ['not applied: x'])

    def kept(self, quickpath, retired=False):
        design = mock.MagicMock()
        design.attributes.itemByName.return_value = None
        with mock.patch.object(self.fs, '_cam'), mock.patch.object(self.fs, 'find_setup'), \
                mock.patch.object(self.fs, '_uses_stack', return_value=True), \
                mock.patch.object(self.fs, '_jaw_stock_later', return_value=['stock']), \
                mock.patch.object(self.fs, '_softjaws_to_new') as move, \
                mock.patch.object(self.stack, '_group'), \
                mock.patch.object(self.stack, 'has_retired', return_value=retired), \
                mock.patch.object(self.ft, 'has_toolpaths', return_value=True), \
                mock.patch.object(self.fs, '_missing_toolpaths') as missing:
            notes = self.fs.build_softjaw_setup(design, quickpath=quickpath)
        return notes, missing.called, move.called

    def test_setup_that_was_there(self):
        self.assertEqual(self.kept(True), (['OP2 Softjaws setup kept (same jaw bodies, re-cut).', 'stock'], False, False))
        notes, missing, _ = self.kept(False)
        self.assertTrue(missing and 'regenerate' in notes[0])

    def test_setup_still_on_the_old_jaws(self):
        notes, _, moved = self.kept(True, retired=True)
        self.assertTrue(moved)
        self.assertNotIn('Generate', ' '.join(notes))
        self.assertIn('Generate', ' '.join(self.kept(False, retired=True)[0]))


class Dialog(FusionStandIn):
    """The box is there only while QuickPath runs, and is greyed out on parallels."""
    def fill(self, rest, with_box=True):
        sj = self.load('fusion_softjaw')
        made = {k: mock.MagicMock(isEnabled=None) for k in ('sits_on', 'radial', 'axial', 'rest') + (
            ('quickpath',) if with_box else ())}
        made['rest'].selectedItem.name = rest
        c = object.__new__(sj._Controller)
        c.inputs, c.pick = types.SimpleNamespace(itemById=made.get), None
        c._levels_now = lambda: (0.0, [])
        c._fill_levels()
        return made, sj

    def test_enabled_on_the_floor_only(self):
        sj = self.load('fusion_softjaw')
        for rest, on in ((sj.REST_FLOOR, True), (sj.REST_PARALLELS, False)):
            self.assertEqual(self.fill(rest)[0]['quickpath'].isEnabled, on)

    def test_without_quickpath(self):
        sj = self.load('fusion_softjaw')
        self.assertTrue(self.fill(sj.REST_FLOOR, with_box=False)[0]['sits_on'].isEnabled)


if __name__ == '__main__':
    unittest.main()
