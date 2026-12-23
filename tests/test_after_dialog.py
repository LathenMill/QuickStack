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


if __name__ == '__main__':
    unittest.main()
