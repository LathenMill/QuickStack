"""The Fusion-side code that decides where jobs are saved and which stacks are kept, run with a
stand-in for the adsk API. It checks QuickStack's decisions, not Fusion: anything that touches
geometry or setups still has to be tried in Fusion."""
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock
from unittest.mock import MagicMock

ADSK = ('adsk', 'adsk.core', 'adsk.fusion', 'adsk.cam')


class _Handler(object):
    pass


def _module(name):
    m, inner = types.ModuleType(name), MagicMock()

    def get(attr):
        if attr.startswith('__'):
            raise AttributeError(attr)
        return _Handler if attr.endswith('Handler') else getattr(inner, attr)
    m.__getattr__ = get
    return m


class FusionSide(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home)
        # Fresh qs.fusion_* modules against the stand-in; the real ones are put back afterwards.
        saved = {n: m for n, m in sys.modules.items() if n in ADSK or n.startswith('qs.fusion_')}

        def restore():
            for n in [n for n in sys.modules if n in ADSK or n.startswith('qs.fusion_')]:
                del sys.modules[n]
            sys.modules.update(saved)
        self.addCleanup(restore)
        for n in saved:
            del sys.modules[n]
        mods = {n: _module(n) for n in ADSK}
        for n in ADSK[1:]:
            setattr(mods['adsk'], n.split('.')[1], mods[n])
        sys.modules.update(mods)
        import importlib
        import qs
        for n in ('fusion_register', 'fusion_templates', 'fusion_setup', 'fusion_job', 'fusion_stack'):
            if hasattr(qs, n):
                delattr(qs, n)
        self.R = importlib.import_module('qs.fusion_register')
        self.J = importlib.import_module('qs.fusion_job')
        self.S = importlib.import_module('qs.fusion_stack')
        self.U = importlib.import_module('qs.fusion_setup')
        self.T = importlib.import_module('qs.fusion_templates')
        from qs import config_file
        self.C = config_file
        self.R.CONFIG_DIR = self.home
        self.R.CONFIG_PATH = os.path.join(self.home, 'config.json')
        self.R._OLD_CONFIG = os.path.join(self.home, 'none.json')
        for p in (mock.patch.object(config_file, 'READ_WAIT', 0), mock.patch.object(self.J.trail, 'step')):
            p.start()
            self.addCleanup(p.stop)

    # ------------------------------------------------------------ where jobs are saved

    def design(self, attrs=(), data_file=None):
        store = dict(attrs)
        d = MagicMock()
        d.attributes.itemByName.side_effect = lambda g, n: (
            types.SimpleNamespace(value=store[n], name=n) if n in store else None)
        d.attributes.add.side_effect = lambda g, n, v: store.__setitem__(n, v)
        d.store = store
        d.parentDocument.dataFile = data_file
        return d

    def save(self, d):
        msg = self.J._save(d, 'note')
        doc = d.parentDocument
        return msg, doc.saveAs.called or doc.save.called

    def lock(self):
        real, path = open, self.R.CONFIG_PATH

        def locked(p, mode='r', *a, **k):
            if str(p) == path and 'r' in mode:
                raise PermissionError('in use')
            return real(p, mode, *a, **k)
        return mock.patch('builtins.open', locked)

    def test_cloud_job_still_saves(self):
        self.R.save_config({'jobs_folder_name': 'Jobs'})
        self.assertTrue(self.save(self.design())[1])
        d = self.design(data_file=object())
        self.assertTrue(self.save(d)[1])
        d.parentDocument.save.return_value = False
        self.assertIn('NOT SAVED', self.save(d)[0])

    def test_locked_settings_never_reach_the_cloud(self):
        self.R.save_config({'local_jobs': True, 'local_folder': self.home, 'library_path': 'L'})
        self.R._LAST_GOOD.clear()                         # first thing after Fusion starts
        with self.lock():
            msg, cloud = self.save(self.design())
            self.assertFalse(cloud)
            self.assertIn('NOT SAVED', msg)
            self.assertTrue(self.J.stays_local(self.design()))
            cfg = self.R.load_config()
            self.assertRaises(RuntimeError, self.R.save_config, cfg)
        self.assertEqual(self.R.load_config()['library_path'], 'L')          # not wiped

    def test_locked_settings_use_the_last_ones_read(self):
        self.R.save_config({'local_jobs': True, 'local_folder': self.home})
        with self.lock():
            self.assertEqual(self.J.where_to_save(self.design()), (self.C.LOCAL, self.home))

    def test_damaged_settings_block_until_settings_is_saved(self):
        with open(self.R.CONFIG_PATH, 'w') as f:
            f.write('{"local_jobs": tr')
        for _ in range(2):
            self.assertFalse(self.save(self.design())[1])
        cfg = self.R.load_config()
        cfg['templates'] = {}                             # what Build does: doesn't count as Settings
        self.R.save_config(cfg)
        self.assertFalse(self.save(self.design())[1])

    def test_local_job_stays_local_when_the_setting_is_off(self):
        self.R.save_config({})
        self.assertFalse(self.save(self.design({'local_only': '1'}))[1])
        self.assertFalse(self.save(self.design({'export_name': 'bracket'}))[1])      # older local jobs

    # ------------------------------------------------------------ OP 2+ and Prep stacks

    def orient(self, edit=None, sigs='same', soft=False, limits=None):
        """Orient again with the OP 2 stack `edit`ed since; returns (what was done, notes, record)."""
        from qs import names as nm, xform as X, ops
        from qs.library import stack_signature
        J, S = self.J, self.S
        st = {'id': 's2', 'name': 'Vise', 'fixture': 'v', 'jaws': {'urn': 'j', 'position': 'A', 'reversed': False},
              'plate': {'urn': 'p', 'position': 'Left', 'pattern': '96', 'rotation': 0}}
        item = {'v': {'kind': nm.VISE}, 'j': {'kind': nm.SOFT_JAW if soft else nm.HARD_JAW, 'cut_opening_cm': 5}}
        was = stack_signature(st, item['v'])
        st.update(edit or {})
        c = object.__new__(J.OrientController)
        c.lib = MagicMock(stacks={})
        c.lib.item.side_effect = item.get
        c.lib.clamp_range.return_value = limits
        c._extra_stack = lambda k: st if k == 'op2' else None
        c._later = lambda: [(2, 'op2')]
        c._op_pose, c._op_turn, c._op_x_dir = (lambda k: 'top'), (lambda k: 0), (lambda k: None)
        c._last_extents, c._last_o, c.retired = ((0, 0, 0), (10, 5, 2)), None, []
        plan = types.SimpleNamespace(part_offset=(-5, -2.5, .5), size=(11, 6, 3))
        held = X.held_frame(X.ident(), *ops.held_pose((-5, -2.5, .5), (5, 2.5, 2.5), 'top', 0)[:4])
        rec = {'held_frames': {'op2': held}, 'extra_stacks': {'op2': 's2'}, 'extra_widths': {'op2': 5}}
        if sigs == 'same':
            rec['extra_sigs'] = {'op2': was}
        d = self.design({k: json.dumps(v) for k, v in rec.items()})
        done = []
        fake = lambda name, ret: mock.patch.object(S, name, side_effect=lambda *a, **k: done.append(name) or ret)
        only_op2 = lambda d, create=True, key='op1': object() if key == 'op2' else None
        with mock.patch.object(S, '_group', side_effect=only_op2), mock.patch.object(S, 'pieces_match', return_value=True), \
                mock.patch.object(S, 'jaws_are_copies', return_value=True), fake('reposition_stack', {'x': 1}), \
                fake('place_stack', None), fake('shift_stack', True), fake('retire_stack', True), \
                mock.patch.object(self.U, 'has_setups', return_value=True), mock.patch.object(J, '_save'):
            notes = c._place_extra_stacks(d, plan, None)
        return done, notes, json.loads(d.store['extra_sigs']).get('op2') == stack_signature(st, item['v'])

    def test_unchanged_stack_is_left_alone(self):
        done, notes, _ = self.orient()
        self.assertEqual(done, [])
        self.assertIn('kept as it was', notes)

    def test_edited_stack_is_laid_out_again(self):
        for edit in ({'plate': {'urn': 'p', 'position': 'Right', 'pattern': '96', 'rotation': 90}},
                     {'jaws': {'urn': 'j', 'position': 'A', 'reversed': True}}):
            done, notes, recorded = self.orient(edit)
            self.assertEqual(done, ['reposition_stack'])
            self.assertIn('as it is in the library now', notes)
            self.assertTrue(recorded)

    def test_edited_soft_jaw_stack_asks_for_a_new_cut(self):
        done, notes, _ = self.orient({'offsets': {'x_cm': 1}}, soft=True)
        self.assertEqual(done, ['reposition_stack'])
        self.assertIn('Run Soft Jaws again', notes)

    def test_edited_stack_that_no_longer_fits_is_left_with_the_reason(self):
        done, notes, recorded = self.orient({'jaws': {'urn': 'j', 'position': 'A', 'reversed': True}}, limits=(6, 9))
        self.assertEqual(done, [])
        self.assertIn('clamp', notes)
        self.assertFalse(recorded)                        # so the next Orient tries again

    def test_job_from_before_this_was_recorded(self):
        self.assertEqual(self.orient(sigs=None)[0], ['reposition_stack'])
        done, notes, _ = self.orient(sigs=None, soft=True)
        self.assertEqual(done, [])                        # cut soft jaws keep their place
        self.assertIn('if you changed it in Stack', notes)

    # ------------------------------------------------------------ OP 1 WCS

    def test_op1_wcs_box_point(self):
        from qs import library as L
        for choice, want in ((L.WCS_MODEL_TOP, ('model', 'top')), (L.WCS_STOCK_TOP, ('stock', 'top')),
                             (L.WCS_STOCK_BOTTOM, ('stock', 'bottom'))):
            with mock.patch.object(self.U, '_origin_box') as box, mock.patch.object(self.U, '_wcs'):
                self.U._place_wcs(MagicMock(), choice, None, False, [], None)
            self.assertEqual(box.call_args[0][1:3], want)
        for choice, side in ((L.WCS_MODEL_TOP, 'top'), (L.WCS_MODEL_BOTTOM, 'bottom'), (L.WCS_PALLET, 'top')):
            with mock.patch.object(self.U, '_origin_box') as box, mock.patch.object(self.U, '_wcs'):   # OP 2, no stack
                self.U._place_wcs(MagicMock(), choice, None, True, [], None)
            self.assertEqual(box.call_args[0][1:3], ('model', side))
        jo = object()
        with mock.patch.object(self.U, 'stack_base_origin', return_value=jo), mock.patch.object(self.U, '_attach_at'), \
                mock.patch.object(self.U, '_wcs_at', return_value=True) as at, mock.patch.object(self.U, '_origin_box') as box:
            self.U._place_wcs(MagicMock(), L.WCS_PALLET, [1], False, [], None)
        self.assertIs(at.call_args[0][1], jo)
        self.assertFalse(box.called)

    def settings(self, machines, reset):
        import importlib
        F = importlib.import_module('qs.fusion_settings')
        c = object.__new__(F._Controller)
        c.lib = MagicMock()
        c.lib.machine_list.return_value = machines
        c.inputs = MagicMock()
        c.inputs.itemById.return_value = types.SimpleNamespace(value=reset)
        return c, c._reset_own_wcs()

    def test_settings_resets_machines_only_when_ticked(self):
        ms = [{'name': 'DVF 1', 'wcs': {'op1': 'stock_top'}}, {'name': 'DVF 2', 'wcs': {'op1': None}}]
        c, note = self.settings(ms, False)
        self.assertIsNone(note)
        self.assertFalse(c.lib.save.called)
        c, note = self.settings(ms, True)
        self.assertTrue(note.endswith('DVF 1'))
        self.assertEqual(ms[0]['wcs'], {'op1': None})
        self.assertTrue(c.lib.save.called)

    # ------------------------------------------------------------ Fusion library

    def test_unreadable_copy_is_not_merged_as_empty(self):
        import importlib
        H = importlib.import_module('qs.fusion_hublib')
        path = os.path.join(self.home, 'lib.json')
        with open(path, 'w') as f:
            f.write('{"workhold')
        df = MagicMock(versionNumber=2)
        df.download.side_effect = lambda p, _: bool(open(p, 'w').write('{}'))
        fold = MagicMock()
        with mock.patch.object(H, 'CACHE', path), mock.patch.object(H, 'META', path + '.meta'), \
                mock.patch.object(H, 'folder', return_value=fold), mock.patch.object(H, '_files', return_value=[df]), \
                mock.patch.object(H, '_newest', return_value=df):
            self.assertRaises(RuntimeError, H._upload, {}, path)
        self.assertFalse(fold.uploadFile.called)


if __name__ == '__main__':
    unittest.main()
