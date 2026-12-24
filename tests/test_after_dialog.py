"""What runs after a dialog closes: fixtures, then toolpaths (with a stand-in for Fusion)."""

import types
import unittest
from unittest import mock

from standin import FusionStandIn


class AfterDialog(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.fs = self.load('fusion_setup')
        self.ran = []
        self.put(mock.patch.object(self.fs, '_doc_token', return_value='doc'))
        self.put(mock.patch.object(self.fs, 'find_setup', side_effect=lambda cam, name: name))
        self.put(mock.patch.object(self.load('fusion_stack'), 'workholding_occurrences', return_value=['vise']))
        self.put(mock.patch.object(self.load('fusion_job'), '_save'))
        self.put(mock.patch.object(self.fs, '_repoint_wcs'))
        self.design = self.put(mock.patch.object(self.load('fusion_register'), 'active_design'))
        self.fs._pending[:] = [('OP 1', 'op1', 'doc'), ('OP 2', 'op2', 'doc')]
        self.fs._last[:] = [(lambda: self.ran.append('toolpaths'), 'doc')]

    def test_one_setup_failing_does_not_stop_the_rest(self):
        def attach(setup, occs, notes):
            if setup == 'OP 1':
                raise RuntimeError('no such body')
            self.ran.append(setup)
        with mock.patch.object(self.fs, '_fixtures', side_effect=attach):
            self.fs._Attach().notify(None)
        self.assertEqual(self.ran, ['OP 2', 'toolpaths'])
        self.assertIn('OP 1: Fixtures not attached: no such body', self.boxes[0])
        self.assertNotIn('OP 2', self.boxes[0])

    def test_toolpaths_still_run_when_no_setup_could_be_done(self):
        self.design.side_effect = RuntimeError('no design')
        self.fs._Attach().notify(None)
        self.assertEqual((self.ran, self.fs._pending), (['toolpaths'], []))
        self.assertIn('OP 1: Fixtures not attached.\nOP 2: Fixtures not attached.\nno design', self.boxes[0])


class Waiting(FusionStandIn):
    """Queued work waits for the dialog to close, however long that takes, and is never left behind."""
    def setUp(self):
        super().setUp()
        self.fs = self.load('fusion_setup')
        self.ran = []
        self.timer = self.put(mock.patch.object(self.fs.threading, 'Timer'))
        self.app.activeDocument = types.SimpleNamespace(creationId='a', name='Bracket')
        self.again = types.SimpleNamespace(additionalInfo=self.fs.AGAIN)

    def queue(self):
        self.fs.queue_last(lambda: self.ran.append('toolpaths'))

    def test_a_dialog_open_for_long_gets_no_message_and_the_work_still_runs(self):
        self.app.userInterface.activeCommand = 'QuickStack_Orient'
        self.queue()
        self.fs._Attach().notify(types.SimpleNamespace(additionalInfo=''))
        for _ in range(100):
            self.fs._tick()
            self.fs._Attach().notify(self.again)
        self.assertEqual((self.ran, self.boxes), ([], []))
        self.app.userInterface.activeCommand = 'SelectCommand'
        self.fs._Attach().notify(self.again)
        self.assertEqual((self.ran, self.boxes), (['toolpaths'], []))

    def test_asks_again_until_the_work_is_done(self):
        self.queue()
        self.app.fireCustomEvent.reset_mock()
        self.fs._tick()
        self.app.fireCustomEvent.assert_called_once_with(self.fs.ATTACH_EVENT, self.fs.AGAIN)
        self.assertIsNotNone(self.fs._timer[0])
        self.fs._Attach().notify(self.again)
        self.app.fireCustomEvent.reset_mock()
        self.fs._tick()
        self.app.fireCustomEvent.assert_not_called()
        self.assertIsNone(self.fs._timer[0])

    def test_asked_again_it_does_not_disturb_an_open_dialog(self):
        self.app.userInterface.activeCommand = 'Extrude'
        self.queue()
        with mock.patch.object(self.fs, '_wait_idle') as wait:
            self.fs._Attach().notify(self.again)
        wait.assert_not_called()

    def test_not_while_execute_is_showing_its_message(self):
        with self.fs.executing():
            self.queue()
            self.fs._Attach().notify(None)
            self.assertEqual(self.ran, [])
        self.fs._Attach().notify(None)
        self.assertEqual(self.ran, ['toolpaths'])

    def test_not_started_twice_while_its_own_message_is_showing(self):
        self.fs.queue_call(lambda: (self.queue(), self.fs._Attach().notify(self.again),
                                    self.ran.append('setups')))
        self.fs._Attach().notify(None)
        self.assertEqual(self.ran, ['setups', 'toolpaths'])

    def test_waits_when_fusion_cannot_say_which_document_is_showing(self):
        self.queue()
        with mock.patch.object(self.fs, '_doc_token', return_value=None):
            self.fs._Attach().notify(None)
        self.assertEqual((self.ran, self.boxes), ([], []))
        self.fs._Attach().notify(None)
        self.assertEqual(self.ran, ['toolpaths'])

    def test_another_document_showing_names_the_job(self):
        self.queue()
        self.app.activeDocument = types.SimpleNamespace(creationId='b', name='Plate')
        self.fs._Attach().notify(None)
        self.assertEqual(self.ran, [])
        self.assertIn('"Bracket"', self.boxes[0])


class RefreshManufacture(FusionStandIn):
    """Manufacture must see where the part is now before setups or toolpaths are touched."""
    def setUp(self):
        super().setUp()
        self.fs = self.load('fusion_setup')
        self.did = []
        self.put(mock.patch.object(self.fs.threading, 'Timer'))
        self.put(mock.patch.object(self.fs, '_doc_token', return_value='doc'))
        self.setups = self.put(mock.patch.object(self.fs, 'has_setups', return_value=True))
        self.ui = self.app.userInterface

        def item(ws_id):
            def activate():
                self.did.append(ws_id)
                self.ui.activeWorkspace.id = ws_id
            return types.SimpleNamespace(activate=activate)
        self.ui.workspaces.itemById.side_effect = item
        self.ui.activeWorkspace.id = self.fs.CAM_WS

    def test_before_the_setups_and_the_toolpaths(self):
        self.fs.queue_last(lambda: self.did.append('toolpaths'))
        self.fs.queue_call(lambda: self.did.append('setups'))
        self.fs._Attach().notify(None)
        self.assertEqual(self.did, [self.fs.DESIGN_WS, self.fs.CAM_WS, 'setups', 'toolpaths'])

    def test_started_in_design_ends_in_design(self):
        self.ui.activeWorkspace.id = self.fs.DESIGN_WS
        self.fs.queue_last(lambda: self.did.append('toolpaths'))
        self.fs._Attach().notify(None)
        self.assertEqual(self.did, [self.fs.CAM_WS, self.fs.DESIGN_WS, 'toolpaths'])

    def test_even_when_the_command_queued_nothing(self):
        with self.fs.executing():
            pass
        self.assertEqual(self.did, [])                # not inside the command
        self.fs._Attach().notify(None)
        self.assertEqual(self.did, [self.fs.DESIGN_WS, self.fs.CAM_WS])

    def test_not_in_a_job_without_setups(self):
        self.setups.return_value = False
        with self.fs.executing():
            pass
        self.fs._Attach().notify(None)
        self.assertEqual((self.did, self.fs._queued()), ([], False))

    def test_says_so_when_it_fails(self):
        self.ui.workspaces.itemById.side_effect = RuntimeError('no')
        self.fs.queue_last(lambda: self.did.append('toolpaths'))
        self.fs._Attach().notify(None)
        self.assertIn('Switch to Design, back to Manufacture', self.boxes[0])


class PrepToolpaths(FusionStandIn):
    def fill(self, others):
        fp, ft = self.load('fusion_prep'), self.load('fusion_templates')
        setup = mock.MagicMock()
        setup.name, setup.allOperations.count = 'Prep', others
        with mock.patch.object(fp, '_ops', return_value=[]), mock.patch.object(fp, '_edges', return_value={}), \
                mock.patch.object(fp, '_role', return_value=None), \
                mock.patch.object(fp, '_apply_template', return_value=[types.SimpleNamespace(name='Flats')]), \
                mock.patch.object(ft, 'queue_generate') as queued:
            notes = fp.fill_prep(None, setup, None, None, 'prep.f3dhsm-template', True)
        return queued.called, ' '.join(notes)

    def test_generated_when_the_template_is_all_there_is(self):
        queued, notes = self.fill(0)
        self.assertTrue(queued)
        self.assertIn('they generate after', notes)

    def test_not_generated_next_to_the_parent_jobs_operations(self):
        queued, notes = self.fill(3)
        self.assertFalse(queued)
        self.assertIn('not generated', notes)
        self.assertIn('Check their picks', notes)


class SoftJawToolpaths(FusionStandIn):
    def kept(self, *groups):
        """Soft Jaws run again on a job that has its OP2 Softjaws setup, with these stacks in the job."""
        fs, ft = self.load('fusion_setup'), self.load('fusion_templates')

        def occ(group):
            o = mock.MagicMock()
            o.attributes.itemByName.side_effect = lambda g, n: types.SimpleNamespace(value=group) if group else None
            return o
        design = mock.MagicMock()
        design.rootComponent.occurrences = [occ(g) for g in groups]
        with mock.patch.object(fs, '_cam'), mock.patch.object(fs, 'find_setup'), \
                mock.patch.object(ft, 'has_toolpaths', return_value=False), \
                mock.patch.object(ft, 'queue_missing', return_value=['they generate after']) as queued:
            notes = fs.build_softjaw_setup(design)
        return queued.called, ' '.join(notes)

    def test_generated_when_the_jaws_are_the_same(self):
        self.assertEqual(self.kept(None, 'op1', 'op1_old1', 'op2')[0], True)

    def test_not_generated_while_the_old_jaws_are_in_the_job(self):
        queued, notes = self.kept(None, 'op1', 'op2_old1', 'op2')
        self.assertFalse(queued)
        self.assertIn('no toolpaths generated', notes)
        self.assertIn('model is the new jaws', notes)


if __name__ == '__main__':
    unittest.main()
