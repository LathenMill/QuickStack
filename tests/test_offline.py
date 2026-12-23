"""What happens when Fusion is offline, with a stand-in for the Fusion API (runs everywhere)."""

import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

from qs import names as nm
from qs.library import Library


class _Module(types.ModuleType):
    """adsk.core / adsk.fusion / adsk.cam: any class name exists, as an empty class."""
    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        cls = type(name, (), {})
        setattr(self, name, cls)
        return cls


class App(object):
    """Only the real spelling exists, as in Fusion."""
    def __init__(self, offline):
        self.isOffLine = offline
        self.boxes = []
        self.measureManager = None                     # these jobs have no part to measure
        self.userInterface = types.SimpleNamespace(
            activeCommand='SelectCommand', messageBox=lambda text, *rest: self.boxes.append(text))


class StandIn(unittest.TestCase):
    def setUp(self):
        adsk = types.ModuleType('adsk')
        mods = {'adsk': adsk}
        for name in ('core', 'fusion', 'cam'):
            mods['adsk.' + name] = _Module('adsk.' + name)
            setattr(adsk, name, mods['adsk.' + name])
        adsk.doEvents = lambda: None
        adsk.core.Matrix3D = mock.MagicMock()
        # The Fusion modules are loaded against the stand-in and forgotten again afterwards.
        self.addCleanup(self._forget, set(sys.modules))
        patch = mock.patch.dict(sys.modules, mods)
        patch.start()
        self.addCleanup(patch.stop)
        self.adsk = adsk
        self.fc = importlib.import_module('qs.fusion_fixcache')
        self.fs = importlib.import_module('qs.fusion_stack')

    @staticmethod
    def _forget(before):
        import qs
        for name in [m for m in sys.modules if m.startswith('qs.fusion_') and m not in before]:
            del sys.modules[name]
            if hasattr(qs, name[3:]):
                delattr(qs, name[3:])

    def fusion(self, offline):
        app = App(offline)
        self.adsk.core.Application = types.SimpleNamespace(get=lambda: app)
        return app


class Offline(StandIn):
    def test_follows_fusion(self):
        self.fusion(True)
        self.assertIs(self.fc.offline(), True)
        self.fusion(False)
        self.assertIs(self.fc.offline(), False)

    def test_a_wrong_name_is_an_error_not_online(self):
        del self.fusion(True).isOffLine
        with self.assertRaises(AttributeError):
            self.fc.offline()

    def insert(self, offline):
        """_insert of one fixture; returns (library file asked for?, the file _insert_copy got)."""
        self.fusion(offline)
        group, native = mock.MagicMock(), mock.MagicMock()
        with mock.patch.object(self.fs, '_group', return_value=group), \
                mock.patch.object(self.fs, '_find_file', return_value='library file') as find, \
                mock.patch.object(self.fs, '_insert_copy', return_value=native) as copy, \
                mock.patch('qs.fusion_job.local_jobs', return_value=None), \
                mock.patch.object(self.fs.trail, 'step'):
            self.fs._insert(mock.MagicMock(), 'urn:1', 'holder', 'Vise')
        linked = group.component.occurrences.addByInsert.called
        return find.called, copy.called, linked

    def test_offline_places_a_copy_without_asking_the_hub(self):
        self.assertEqual(self.insert(True), (False, True, False))

    def test_online_still_links(self):
        self.assertEqual(self.insert(False), (True, False, True))

    def test_offline_copy_comes_from_this_computer(self):
        saved = ([('Body1', object())], {'FM_Center': []})
        with mock.patch.object(self.fc, 'load', return_value=saved), mock.patch.object(self.fs.trail, 'step'):
            self.assertIs(self.fs._fixture_copy('urn:1', 'Vise'), saved)

    def test_offline_and_never_saved_says_what_to_do(self):
        with mock.patch.object(self.fc, 'load', return_value=None):
            with self.assertRaises(RuntimeError) as e:
                self.fs._fixture_copy('urn:1', 'Vise')
        self.assertIn('"Vise" isn\'t saved on this computer', str(e.exception))
        self.assertIn('Save fixtures for offline', str(e.exception))

    def test_save_fixtures_says_fusion_is_offline(self):
        app = self.fusion(True)
        with mock.patch.object(self.fc, 'sync_all') as sync:
            self.fc._Sync().notify(None)
        self.assertFalse(sync.called)
        self.assertEqual(len(app.boxes), 1)
        self.assertIn('Fusion is offline', app.boxes[0])

    def test_save_fixtures_shows_an_error_in_the_check(self):
        app = self.fusion(True)
        del app.isOffLine
        self.fc._Sync().notify(None)
        self.assertEqual(len(app.boxes), 1)
        self.assertIn('isOffLine', app.boxes[0])


VISE_STACK = {'id': 's1', 'name': 'New stack', 'machine': 'm', 'fixture': 'urn:vise',
              'plate': {'urn': 'urn:plate'}, 'jaws': {'urn': 'urn:jaw'}}


def library(**extra):
    lib = Library(os.path.join(tempfile.gettempdir(), 'no-such-folder', 'library.json'))
    lib.workholding = {u: {'urn': u, 'name': n, 'kind': k, 'joint_origins': []} for u, n, k in (
        ('urn:plate', 'Plate', nm.PLATE), ('urn:vise', 'Vise', nm.VISE), ('urn:jaw', 'Jaw', nm.HARD_JAW),
        ('urn:carrier', 'Carrier', nm.CARRIAGE))}
    lib.workholding['urn:vise'].update(extra)
    return lib


class StackFiles(unittest.TestCase):
    def test_each_file_once_with_the_carrier(self):
        files, gone = library(carriage='urn:carrier').stack_files(VISE_STACK)
        self.assertEqual([n for _, n in files], ['Plate', 'Vise', 'Jaw', 'Carrier'])
        self.assertEqual(gone, [])
        same = dict(VISE_STACK, riser={'urn': 'urn:plate'})
        self.assertEqual([n for _, n in library().stack_files(same)[0]], ['Plate', 'Vise', 'Jaw'])

    def test_says_what_left_the_library(self):
        lib = library()
        del lib.workholding['urn:jaw']
        self.assertEqual(lib.stack_files(VISE_STACK)[1], ['jaws'])
        del lib.workholding['urn:vise']
        self.assertEqual(lib.stack_files(VISE_STACK)[1], ['vise/fixture'])


class OldStackStays(StandIn):
    """The old stack may only be taken out once the new one is known to be there."""

    def problem(self, offline, saved=(), found=(), lib=None):
        self.fusion(offline)

        def find(urn, name):
            if urn not in found:
                raise RuntimeError('Fusion can\'t find "{}"'.format(name))
        with mock.patch.object(self.fc, 'has_copy', side_effect=lambda u: u in saved), \
                mock.patch.object(self.fs, '_find_file', side_effect=find) as asked, \
                mock.patch.object(self.fs.trail, 'step'):
            return self.fs.stack_problem(lib or library(), VISE_STACK), asked.call_count

    def test_offline_names_every_missing_fixture_without_asking_the_hub(self):
        text, asked = self.problem(True, saved=('urn:plate',))
        self.assertIn('"Vise", "Jaw" aren\'t saved on this computer', text)
        self.assertNotIn('Plate', text)
        self.assertEqual(asked, 0)

    def test_nothing_wrong_when_all_are_saved(self):
        everything = ('urn:plate', 'urn:vise', 'urn:jaw')
        self.assertEqual(self.problem(True, saved=everything), (None, 0))
        self.assertEqual(self.problem(False, saved=everything), (None, 0))

    def test_online_only_files_that_cannot_be_found_count(self):
        self.assertEqual(self.problem(False, found=('urn:plate', 'urn:vise', 'urn:jaw')), (None, 3))
        self.assertEqual(self.problem(False, saved=('urn:plate',), found=('urn:vise',)),
                         ('Fusion can\'t find "Jaw"', 2))

    def test_gone_from_the_library(self):
        lib = library()
        del lib.workholding['urn:jaw']
        self.assertEqual(self.problem(False, saved=('urn:plate', 'urn:vise'), lib=lib)[0],
                         'The stack\'s jaws are no longer in the library.')

    def test_a_copy_counts_only_when_every_body_is_there(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(self.fc, 'ROOT', root):
            self.assertFalse(self.fc.has_copy('urn:1'))
            d = self.fc._dir('urn:1')
            os.makedirs(d)
            with open(os.path.join(d, 'meta.json'), 'w') as f:
                json.dump({'bodies': [{'name': 'B', 'file': 'body0.smt'}]}, f)
            self.assertFalse(self.fc.has_copy('urn:1'))
            with open(os.path.join(d, 'body0.smt'), 'w') as f:
                f.write('x')
            self.assertTrue(self.fc.has_copy('urn:1'))

    # The three places that take an old stack out. `calls` lists what they did to stacks, in order.
    def stacks(self, problem, **results):
        calls = []

        def note(name, value):
            def did(*a, **kw):
                calls.append(name)
                if isinstance(value, Exception):
                    raise value
                return value
            return did
        did = {'stack_problem': problem, 'retire_stack': True, 'remove_stack': None, 'placed_pieces': None,
               'reposition_stack': None, 'unjoint_stock': RuntimeError('stop here'),
               'place_stack': RuntimeError('stop here')}
        did.update(results)
        for name, value in did.items():
            p = mock.patch.object(self.fs, name, side_effect=note(name, value))
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(self.fs.trail, 'step')
        p.start()
        self.addCleanup(p.stop)
        return calls

    def orient(self, same_stack=False):
        job = importlib.import_module('qs.fusion_job')
        c = object.__new__(job.OrientController)
        c.cg, c.design, c.part, c.saved_o, c.lib = None, mock.MagicMock(), mock.MagicMock(), None, library()
        c.design.attributes.itemByName.return_value.value = json.dumps({'stack': 's1' if same_stack else 'old'})
        c.compute = lambda: (mock.MagicMock(), types.SimpleNamespace(shape='box'), None, None, None, None)
        c._op_pick = lambda *a: None
        c._stack = lambda: VISE_STACK
        with mock.patch.object(job, '_top_occ', return_value=None), \
                mock.patch.object(self.fs, '_group', return_value=mock.MagicMock()), \
                mock.patch('qs.fusion_setup.has_setups', return_value=True):
            c.execute()

    def test_orient_changes_nothing_when_a_fixture_is_missing(self):
        app, calls = self.fusion(True), self.stacks('"Vise" isn\'t saved')
        self.orient()
        self.assertEqual(calls, ['stack_problem'])
        self.assertIn('Nothing was changed', app.boxes[0])
        self.assertIn('"Vise" isn\'t saved', app.boxes[0])

    def test_orient_goes_on_when_the_fixtures_are_there(self):
        self.fusion(True)
        calls = self.stacks(None)
        with self.assertRaisesRegex(RuntimeError, 'stop here'):
            self.orient()
        self.assertEqual(calls, ['stack_problem', 'retire_stack', 'unjoint_stock'])

    def test_orient_needs_no_files_to_move_the_stack_it_has(self):
        self.fusion(True)
        calls = self.stacks('"Vise" isn\'t saved', placed_pieces={'holder': 1})
        with self.assertRaisesRegex(RuntimeError, 'stop here'):
            self.orient(same_stack=True)
        self.assertEqual(calls, ['placed_pieces', 'unjoint_stock'])

    def later_op(self, saved=None):
        job = importlib.import_module('qs.fusion_job')
        c = object.__new__(job.OrientController)
        c.lib, c.retired, c._last_o, c.last_rec, c.built = library(), [], None, {}, False
        c._last_extents = ((0, 0, 0), (5, 5, 5))
        c._later = lambda: [(2, 'op2')]
        c._op_pose, c._op_turn, c._op_x_dir = lambda k: job.qo.POSE_TOP, lambda k: 0, lambda k: None
        c._extra_stack = lambda k: VISE_STACK if k == 'op2' else None
        design = mock.MagicMock()
        design.attributes.itemByName.side_effect = \
            lambda g, n: types.SimpleNamespace(value=json.dumps((saved or {}).get(n, {})))
        design.attributes.add.side_effect = lambda g, n, value: self.saved.__setitem__(n, json.loads(value))
        self.saved = {}
        group = lambda d, create=True, key='op1': mock.MagicMock() if key == 'op2' else None
        with mock.patch.object(self.fs, '_group', side_effect=group), mock.patch.object(job, '_save'), \
                mock.patch('qs.fusion_setup.has_setups', return_value=True):
            return c._place_extra_stacks(design, types.SimpleNamespace(size=(6, 6, 6), part_offset=(0, 0, 0)), None)

    def test_later_op_keeps_the_old_stack_when_a_fixture_is_missing(self):
        self.fusion(True)
        calls = self.stacks('"Vise" isn\'t saved.')
        note = self.later_op()
        self.assertEqual(calls, ['stack_problem'])
        self.assertIn('OP 2 stack "New stack" can\'t be placed. "Vise" isn\'t saved. The old one was left in place.',
                      note)

    def test_later_op_does_not_say_in_place_after_a_move_that_failed(self):
        far = [[1, 0, 0, 50], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
        for width, tried in ((1.0, 'reposition_stack'), (5.0, 'shift_stack')):       # new width / same width
            self.fusion(True)
            fail = RuntimeError('did not stay put')
            calls = self.stacks('"Vise" isn\'t saved.', reposition_stack=fail, shift_stack=fail, pieces_match=True)
            note = self.later_op({'extra_stacks': {'op2': 's1'}, 'held_frames': {'op2': far},
                                  'extra_widths': {'op2': width}})
            self.assertIn(tried, calls)
            self.assertEqual(calls[-1], 'stack_problem')
            self.assertNotIn('left in place', note)
            self.assertIn('Undo', note)
            self.assertEqual(self.saved['extra_stacks'], {'op2': 's1'})
            self.assertEqual((self.saved['held_frames'], self.saved['extra_widths']), ({}, {}))

    def test_later_op_is_replaced_when_the_fixtures_are_there(self):
        self.fusion(True)
        calls = self.stacks(None, place_stack=None)
        self.later_op()
        self.assertEqual(calls, ['stack_problem', 'retire_stack', 'place_stack'])

    def soft_jaws(self):
        sj = importlib.import_module('qs.fusion_softjaw')
        c = object.__new__(sj._Controller)
        c.design, c.lib, c.stack = mock.MagicMock(), library(), VISE_STACK
        c.held = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
        c.inputs = mock.MagicMock()
        c.inputs.itemById.return_value.value = 1.0
        with mock.patch.object(sj, '_measured_held', return_value=None), mock.patch.object(sj.trail, 'start'), \
                mock.patch.object(self.fs, 'jaws_are_copies', return_value=True), \
                mock.patch('qs.fusion_setup.has_setups', return_value=True):
            c.execute()

    def test_soft_jaws_keep_the_old_stack_when_a_fixture_is_missing(self):
        app, calls = self.fusion(True), self.stacks('"Vise" isn\'t saved')
        self.soft_jaws()
        self.assertEqual(calls, ['reposition_stack', 'stack_problem'])
        self.assertIn('not cut', app.boxes[0])
        self.assertNotIn('Undo', app.boxes[0])

    def test_soft_jaws_say_undo_when_moving_was_tried(self):
        app, calls = self.fusion(True), self.stacks('x', reposition_stack=RuntimeError('did not stay put'))
        self.soft_jaws()
        self.assertEqual(calls, ['reposition_stack', 'stack_problem'])
        self.assertIn('Undo', app.boxes[0])

    def test_soft_jaws_rebuild_when_the_fixtures_are_there(self):
        self.fusion(True)
        calls = self.stacks(None)
        with self.assertRaisesRegex(RuntimeError, 'stop here'):
            self.soft_jaws()
        self.assertEqual(calls, ['reposition_stack', 'stack_problem', 'retire_stack', 'place_stack'])


if __name__ == '__main__':
    unittest.main()
