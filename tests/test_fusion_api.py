"""Starting a job from another add-in. fusion_job and fusion_register need Fusion, so they are stood in for."""

import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import qs  # noqa: E402
from qs import newfrom as N, ops, orient as om, pictures  # noqa: E402

STACK = {'id': 'v562x', 'name': 'V562X Single', 'machine': 'dvf1'}
MACHINE = {'id': 'dvf1', 'name': 'DVF1'}


class StartSeed(unittest.TestCase):
    def test_nothing_picked_is_a_plain_new_job(self):
        self.assertIsNone(N.start_seed())

    def test_stack_and_machine(self):
        s = N.start_seed(STACK, MACHINE, seed_id='abc')
        self.assertEqual((s['machine'], s['machine_name'], s['stack'], s['stack_name']),
                         ('dvf1', 'DVF1', 'v562x', 'V562X Single'))
        self.assertEqual(s['id'], 'abc')
        self.assertNotIn('stock_spec', s)       # the machine's own stock rule

    def test_starts_like_a_new_job(self):
        s = N.start_seed(STACK, MACHINE, (1, 2, 3))
        self.assertEqual(ops.start_count(s, False), ops.NEW_JOB_OPS)
        self.assertEqual((s['ops'], N.repick_notes(s, 'op1')), ({}, []))
        self.assertNotIn('orientation', s)

    def test_stock_is_a_fixed_box_orient_can_read(self):
        s = N.start_seed(stock_cm=(6.096, 3.175, 0.635))
        self.assertEqual(s['stock_spec'], {'mode': 'fixbox', 'values': {'fx': 6.096, 'fy': 3.175, 'fz': 0.635}})
        self.assertIn(s['stock_spec']['mode'], dict(om.MODE_LABELS))
        self.assertNotIn('machine', s)

    def test_bad_stock_is_refused(self):
        for bad in ((1, 2), (1, 2, 0), (1, 2, -3), (1, 2, float('nan')), ()):
            with self.assertRaises(ValueError, msg=bad):
                N.start_seed(stock_cm=bad)


class Api(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        lib = mock.Mock(path=os.path.join(folder.name, 'library.json'), stacks={'v562x': STACK},
                        machines={'dvf1': MACHINE})
        lib.machine_list.return_value = [MACHINE]
        lib.stacks_for.side_effect = lambda m: [s for s in (STACK,) if s['machine'] == m]
        self.lib = lib
        self.job = types.SimpleNamespace(LOCAL_CAD=('.step', '.stp'), SRC_FILE='file', _new_job=mock.Mock(return_value=True))
        register = types.SimpleNamespace(open_library=lambda: lib)
        for name, module in (('fusion_job', self.job), ('fusion_register', register)):
            for patch in (mock.patch.dict(sys.modules, {'qs.' + name: module}),
                          mock.patch.object(qs, name, module, create=True)):
                patch.start()
                self.addCleanup(patch.stop)
        from qs import fusion_api
        self.api = fusion_api

    def test_stacks(self):
        want = {'id': 'v562x', 'name': 'V562X Single', 'machine': 'dvf1', 'machine_name': 'DVF1', 'picture': None}
        self.assertEqual(self.api.stacks(), [want])
        path = pictures.new_path(self.lib.path, STACK)
        open(path, 'wb').close()
        self.assertEqual(self.api.stacks()[0]['picture'], path)

    def test_new_job(self):
        note = [('OTHER', 'job', '{}')]
        self.assertIs(self.api.new_job('/x/Part.STEP', 'Part-100', 'v562x', (1, 2, 3), note), True)
        (source, panel_file), kw = self.job._new_job.call_args
        self.assertEqual((source, panel_file), ('file', None))
        self.assertEqual((kw['part_path'], kw['job_name'], kw['attributes']), ('/x/Part.STEP', 'Part-100', note))
        self.assertEqual((kw['seed']['stack'], kw['seed']['stock_spec']['values']['fz']), ('v562x', 3.0))

    def test_not_started(self):
        self.job._new_job.return_value = None
        self.assertIs(self.api.new_job('/x/p.stp', 'P'), False)
        self.assertIsNone(self.job._new_job.call_args[1]['seed'])

    def test_refused_before_anything_is_made(self):
        for args in (('/x/p.sldprt', 'P'), ('/x/p', 'P'), ('/x/p.stp', 'P', 'gone'), ('/x/p.stp', 'P', None, (1, 2))):
            with self.assertRaises(ValueError, msg=args):
                self.api.new_job(*args)
        self.job._new_job.assert_not_called()


if __name__ == '__main__':
    unittest.main()
