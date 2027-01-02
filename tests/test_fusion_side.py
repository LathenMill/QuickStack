"""The Fusion-side code that decides where jobs are saved and which stacks are kept, run with a
stand-in for the adsk API. It checks QuickStack's decisions, not Fusion: anything that touches
geometry or setups still has to be tried in Fusion."""
import contextlib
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
from standin import FusionStandIn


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


def _at(p):
    return (round(p[0], 6), round(p[1], 6)) if isinstance(p, tuple) else (round(p.x, 6), round(p.y, 6))


class _P(object):
    """A point or vector in the stock's cross-section (x is the stock's Y, y its Z)."""

    def __init__(self, x, y):
        self.x, self.y, self.z = x, y, 0.0

    def vectorTo(self, p):
        return _P(p.x - self.x, p.y - self.y)


class _SketchPoint(object):
    def __init__(self, sk, at):
        self.sk, self.at, self.entityToken = sk, _P(at.x, at.y), str(id(self))

    geometry = property(lambda self: self.at)

    def move(self, v):
        self.at = _P(self.at.x + v.x, self.at.y + v.y)

    def merge(self, other):
        for ln in self.sk.lines:
            ln.a, ln.b = (self if p is other else p for p in (ln.a, ln.b))


class _Line(object):
    def __init__(self, sk, a, b):
        self.sk, self.a, self.b = sk, a, b

    startSketchPoint = property(lambda self: self.a)
    endSketchPoint = property(lambda self: self.b)

    def deleteMe(self):
        self.sk.lines.remove(self)


class _Outline(object):
    """Just enough of a sketch to redraw the dovetail stock's outline in."""

    def __init__(self, ring):
        self.lines, pts = [], {}
        for a, b, _ in ring:
            a, b = (pts.setdefault(_at(p), _SketchPoint(self, _P(*p))) for p in (a, b))
            self.lines.append(_Line(self, a, b))
        self.sketchCurves = types.SimpleNamespace(sketchLines=self)
        self.profiles = types.SimpleNamespace(count=1)

    sketchPoints = property(lambda self: list({id(p): p for ln in self.lines for p in (ln.a, ln.b)}.values()))
    modelToSketchSpace = staticmethod(lambda p: p)

    def __iter__(self):
        return iter(list(self.lines))

    @staticmethod
    def sketchToModelSpace(p):
        return types.SimpleNamespace(x=0.0, y=p.x, z=p.y)

    def addByTwoPoints(self, a, b):
        a, b = (p if isinstance(p, _SketchPoint) else _SketchPoint(self, p) for p in (a, b))
        self.lines.append(_Line(self, a, b))
        return self.lines[-1]


class FusionSide(unittest.TestCase):
    def test_data_panel_is_only_read_when_picked_and_only_once(self):
        design = types.SimpleNamespace(name='Bracket', fileExtension='f3d')
        with mock.patch.object(self.J, '_app') as app:
            folder = app.return_value.data.activeFolder
            folder.dataFiles.asArray.return_value = [design, types.SimpleNamespace(name='x', fileExtension='pdf')]
            pick, state = MagicMock(), {'files': None}
            self.J.fill_panel_designs(pick, state, False)
            app.assert_not_called()
            for _ in range(2):
                self.J.fill_panel_designs(pick, state, True)
            folder.dataFiles.asArray.assert_called_once_with()
        pick.listItems.add.assert_called_once_with('Bracket', True)
        self.assertEqual(state['files'], {'Bracket': design})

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

    # ------------------------------------------------------------ dovetail stock, reshaped in place

    def test_dovetail_stock_goes_narrower_than_the_fixture_and_back(self):
        from qs import dovetail as dt
        sizes = {'width_cm': 1.6, 'height_cm': 0.25, 'land_cm': 3.4, 'pin_x_cm': 0.5, 'facing_cm': 0.05}
        make = lambda y: dt.FixtureDovetail(7.62, y, sizes)
        self.J.adsk.core.Point3D.create.side_effect = lambda x, y, z: _P(y, z)
        self.J.adsk.core.Vector3D.create.side_effect = lambda x, y, z: _P(x, y)
        sk = _Outline(make(3.81).section(5.03))
        sides = [ln for ln in sk.lines if ln.a.at.x == ln.b.at.x and abs(ln.a.at.x) > 1.9]
        self.assertEqual(len(sides), 2)
        for width, height in ((3.175, 6.3), (3.81, 5.03), (3.175, 6.3)):
            dv = make(width)
            self.J._restep_fixture_section(sk, dv)
            self.J._resize_fixture_section(sk, dv, height)
            want = {frozenset((_at(a), _at(b))) for a, b, _ in dv.section(height)}
            self.assertEqual({frozenset((_at(ln.a.at), _at(ln.b.at))) for ln in sk.lines}, want)
            for p in sk.sketchPoints:                      # still one closed ring
                self.assertEqual(sum(p in (ln.a, ln.b) for ln in sk.lines), 2)
            if width < 3.4 and sides:
                self.assertTrue(all(ln in sk.lines for ln in sides))     # the block's sides are kept
                sides = None

    # ------------------------------------------------------------ where jobs are saved

    def test_new_job_name_gets_the_ending_from_settings(self):
        with mock.patch.object(self.R, 'load_config', return_value={'job_ending': 'Machining'}):
            self.assertEqual(self.J._new_job_name('Bracket'), 'Bracket Machining')
        with mock.patch.object(self.R, 'load_config', return_value={}):
            self.assertEqual(self.J._new_job_name('Bracket'), 'Bracket')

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

    # Fusion's own Save on a job that stays on this computer (qs.fusion_saveguard)

    def fusion_save(self, d, args=None):
        import importlib
        import qs
        sys.modules.pop('qs.fusion_saveguard', None)
        if hasattr(qs, 'fusion_saveguard'):
            delattr(qs, 'fusion_saveguard')
        self.G = G = importlib.import_module('qs.fusion_saveguard')
        args = args or types.SimpleNamespace(document=MagicMock(), isOperationCancelled=False, cancelReason='')
        box = G.adsk.core.Application.get().userInterface.messageBox
        box.reset_mock()
        with mock.patch.object(G, '_design', side_effect=lambda doc: self._read(d)):
            G._Saving().notify(args)
            self.boxes = [c[0][0] for c in box.call_args_list]
            said = G.export_waiting()
        return getattr(args, 'isOperationCancelled', None), said

    @staticmethod
    def _read(d):
        if isinstance(d, Exception):
            raise d
        return d

    def test_fusion_save_of_an_unreadable_design_is_stopped_with_local_jobs_on(self):
        self.R.save_config({'local_jobs': True, 'local_folder': self.home})
        self.assertEqual(self.fusion_save(RuntimeError('x')), (True, []))
        self.assertIn('NOT saved', self.boxes[0])
        d = self.design()                                          # read, but its marks can't be
        d.attributes.itemByName.side_effect = RuntimeError('x')
        self.assertEqual(self.fusion_save(d), (True, []))
        self.assertIn('NOT saved', self.boxes[0])

    def test_fusion_save_of_an_unreadable_design_is_stopped_when_settings_cannot_be_read(self):
        self.R.save_config({})
        self.R._LAST_GOOD.clear()
        with self.lock():
            self.assertTrue(self.fusion_save(RuntimeError('x'))[0])
        self.assertIn('NOT saved', self.boxes[-1])
        with mock.patch.object(self.R, 'load_config', side_effect=RuntimeError('x')):
            self.assertTrue(self.fusion_save(RuntimeError('x'))[0])
        self.assertIn('NOT saved', self.boxes[0])

    def test_fusion_save_of_an_unreadable_design_is_stopped_with_cloud_settings_too(self):
        self.R.save_config({})
        self.assertEqual(self.fusion_save(RuntimeError('x')), (True, []))
        self.assertEqual(len(self.boxes), 1)
        self.assertIn('NOT saved', self.boxes[0])

    def test_fusion_save_says_so_when_the_export_cannot_start(self):
        self.R.save_config({'local_jobs': True, 'local_folder': self.home})
        self.fusion_save(None)
        event = self.G.adsk.core.Application.get().fireCustomEvent
        self.addCleanup(event.configure_mock, side_effect=None, return_value=True)
        event.configure_mock(side_effect=RuntimeError('x'))
        self.assertEqual(self.fusion_save(self.design({'local_only': '1'})), (True, []))
        self.assertIn('NOT exported', self.boxes[0])

    def test_fusion_save_exports_when_fusion_answers_false(self):
        """Fusion 2707's fireCustomEvent answers False and still calls the handler (checked in Fusion)."""
        self.R.save_config({'local_jobs': True, 'local_folder': self.home})
        self.fusion_save(None)
        event = self.G.adsk.core.Application.get().fireCustomEvent
        self.addCleanup(event.configure_mock, return_value=True)
        event.configure_mock(return_value=False)
        d = self.design({'local_only': '1', 'source_name': 'Bracket'})
        d.exportManager.createFusionArchiveExportOptions.side_effect = lambda p: p
        d.exportManager.execute.side_effect = lambda p: bool(open(p, 'w').close() or True)
        stopped, said = self.fusion_save(d)
        self.assertTrue(stopped)
        self.assertEqual(self.boxes, [])
        self.assertIn('Exported to', said[0])

    def new_job(self, cfg=None):
        """The marks a new job gets."""
        if cfg is not None:
            self.R.save_config(cfg)
        d = self.design()
        self.J._mark_local(d)
        return d

    def test_job_started_when_settings_cannot_be_read_waits_for_them(self):
        self.R.save_config({})
        self.R._LAST_GOOD.clear()
        with self.lock():
            d = self.new_job()
            self.assertTrue(self.fusion_save(d)[0])
        self.assertEqual(self.fusion_save(d), (False, []))             # read again: the cloud is fine
        self.R.save_config({'local_jobs': True, 'local_folder': self.home})
        self.assertTrue(self.fusion_save(d)[0])                        # ...or they say to keep it here

    def test_job_started_with_damaged_settings_or_no_shop_file_is_kept(self):
        with open(self.R.CONFIG_PATH, 'w') as f:
            f.write('{"local_jobs": tr')
        self.assertTrue(self.fusion_save(self.new_job())[0])
        self.assertTrue(self.fusion_save(self.new_job({'shop_file': os.path.join(self.home, 'gone.json')}))[0])
        with mock.patch.object(self.R, 'load_config', side_effect=RuntimeError('x')):
            d = self.new_job()
        self.assertIn('local_unsure', d.store)

    def test_job_kept_here_once_stays_here(self):
        with mock.patch.object(self.R, 'load_config', side_effect=RuntimeError('x')):
            d = self.new_job()
        self.R.save_config({'local_jobs': True})                       # no folder yet, so never exported
        self.assertIn('NOT SAVED', self.save(d)[0])
        self.R.save_config({})
        self.assertTrue(self.fusion_save(d)[0])

    def test_job_that_fails_part_way_is_already_marked(self):
        self.R.save_config({'local_jobs': True, 'local_folder': self.home})
        d, app = self.design(), MagicMock()
        with mock.patch.object(self.J, '_app', return_value=app), mock.patch.object(self.J, '_ui'), \
                mock.patch.object(self.J, 'open_library'), mock.patch.object(self.J, '_save_block_missing', return_value=None), \
                mock.patch.object(self.J.adsk.fusion.Design, 'cast', return_value=d), \
                mock.patch.object(self.J, '_import_file', side_effect=RuntimeError('x')) as brought_in:
            self.assertFalse(self.J._new_job(self.J.SRC_FILE, None, part_path='/x/Bracket.step', job_name='Bracket'))
        brought_in.assert_called_once()
        self.assertTrue(self.fusion_save(d)[0])

    def test_in_place_job_that_moves_nothing_only_takes_off_its_own_mark(self):
        self.R.save_config({'local_jobs': True, 'local_folder': self.home})
        for before, kept in (({}, False), ({'local_only': '1'}, True), ({'local_unsure': '1'}, True)):
            d = self.design(before)
            find = d.attributes.itemByName.side_effect

            def item(g, n, find=find, d=d):
                a = find(g, n)
                if a is not None:
                    a.deleteMe = lambda: d.store.pop(n)
                return a
            d.attributes.itemByName.side_effect = item
            root = d.rootComponent
            root.bRepBodies, root.occurrences = [], MagicMock()
            root.occurrences.__iter__.side_effect = lambda: iter([MagicMock(**{'moveToComponent.return_value': None})])
            part = root.occurrences.addNewComponent.return_value
            part.component.bRepBodies, part.component.occurrences.count = [], 0
            app = MagicMock()
            with mock.patch.object(self.J.adsk.fusion.Design, 'cast', return_value=d):
                self.J._job_in_place(app)
            part.deleteMe.assert_called_once()
            self.assertIn('nothing was', app.userInterface.messageBox.call_args[0][0])
            self.assertEqual(self.fusion_save(d)[0], kept, before)

    def test_marks_of_a_new_job(self):
        self.assertEqual(self.new_job({}).store, {})
        self.assertEqual(self.new_job({'local_jobs': True}).store, {'local_only': '1'})

    def test_no_new_job_that_may_stay_local_without_the_save_block(self):
        self.R.save_config({})
        self.fusion_save(None)
        self.assertIsNone(self.J._save_block_missing())                # cloud jobs don't need it
        self.R.save_config({'local_jobs': True, 'local_folder': self.home})
        self.assertIn('not started', self.J._save_block_missing())
        self.G.start()
        self.assertIsNone(self.J._save_block_missing())
        self.G.stop()
        self.assertIn('not started', self.J._save_block_missing())
        with mock.patch.object(self.J, 'open_library'), mock.patch.object(self.J, '_job_in_place') as made:
            self.assertFalse(self.J._new_job(self.J.SRC_HERE, None))
            made.assert_not_called()

    def test_save_block_does_not_start_without_a_way_to_cancel(self):
        self.fusion_save(None)
        with mock.patch.object(self.G.adsk.core, 'DocumentEventArgs', object, create=True):
            self.assertRaises(RuntimeError, self.G.start)
        self.assertFalse(self.G.is_on())

    def test_save_block_is_off_when_fusion_refuses_the_check(self):
        self.fusion_save(None)
        add = self.G.adsk.core.Application.get().documentSaving.add
        self.addCleanup(add.configure_mock, side_effect=None, return_value=True)
        for how in ({'return_value': False}, {'side_effect': RuntimeError('x')}):
            add.configure_mock(**how)
            self.assertRaises(RuntimeError, self.G.start)
            self.assertFalse(self.G.is_on())

    def test_fusion_save_when_fusion_repeats_the_error(self):
        """After a Fusion call fails, the next one raises the same error, whatever it is."""
        pending, shown = [], []

        def call():
            if pending:
                raise pending.pop()

        class Args(object):
            document, stopped = MagicMock(), False

            @property
            def isOperationCancelled(self):
                call()
                return self.stopped

            @isOperationCancelled.setter
            def isOperationCancelled(self, v):
                call()
                self.stopped = v

        class App(object):
            activeDocument = property(lambda self: call())
            userInterface = property(lambda self: self)

            def messageBox(self, text, title):
                call()
                shown.append(text)

            def fireCustomEvent(self, *a):
                call()
                return True

        def fail(*a):
            pending.append(RuntimeError('x'))
            raise RuntimeError('x')

        job, G = self.design({'local_only': '1'}), self.fusion_save(None) and self.G
        local = {'local_jobs': True, 'local_folder': self.home}
        cases = ((local, '_design', True, 'NOT saved'), ({}, '_design', True, 'NOT saved'),
                 (local, 'where_to_save', True, None), ({}, 'where_to_save', True, None))
        for cfg, fails, stopped, said in cases:
            self.R.save_config(cfg)
            del pending[:], shown[:]
            args, on = Args(), G if fails == '_design' else self.J
            with mock.patch.object(G.adsk.core.Application, 'get', return_value=App()), \
                    mock.patch.object(G, '_design', return_value=job), mock.patch.object(on, fails, side_effect=fail):
                G._Saving().notify(args)
            self.assertEqual(args.stopped, stopped, (cfg, fails))
            self.assertEqual(len(shown), 1 if said else 0, (cfg, fails))
            self.assertIn(said or '', ''.join(shown))

    def test_fusion_save_says_so_when_fusion_has_no_cancel(self):
        self.R.save_config({'local_jobs': True, 'local_folder': self.home})
        for d in (self.design({'local_only': '1'}), RuntimeError('x')):
            args = types.SimpleNamespace(document=MagicMock())
            self.assertEqual(self.fusion_save(d, args), (None, []))    # not set, and nothing exported
            self.assertEqual(len(self.boxes), 1)
            self.assertIn('could not stop this save', self.boxes[0])

    def test_fusion_save_leaves_other_designs_alone(self):
        self.R.save_config({'local_jobs': True, 'local_folder': self.home})
        self.assertEqual(self.fusion_save(self.design()), (False, []))
        self.assertEqual(self.fusion_save(None), (False, []))            # a drawing, say

    def test_fusion_save_on_a_local_job_exports_instead(self):
        self.R.save_config({'local_jobs': True, 'local_folder': self.home})
        d = self.design({'local_only': '1', 'source_name': 'Bracket'})
        d.exportManager.createFusionArchiveExportOptions.side_effect = lambda p: p
        d.exportManager.execute.side_effect = lambda p: bool(open(p, 'w').close() or True)
        stopped, said = self.fusion_save(d)
        self.assertTrue(stopped)
        self.assertIn('Exported to', said[0])
        self.assertTrue(os.path.exists(os.path.join(self.home, 'Bracket.f3d')))
        self.assertFalse(d.parentDocument.saveAs.called or d.parentDocument.save.called)

    def test_fusion_save_on_a_local_job_is_stopped_with_the_setting_off(self):
        self.R.save_config({})
        stopped, said = self.fusion_save(self.design({'local_only': '1'}))
        self.assertTrue(stopped)
        self.assertIn('NOT SAVED', said[0])

    def test_fusion_save_is_stopped_when_quickstack_cannot_tell(self):
        with mock.patch.object(self.J, 'where_to_save', side_effect=RuntimeError('x')):
            stopped, said = self.fusion_save(self.design({'local_only': '1'}))
        self.assertTrue(stopped)
        self.assertIn('not exported', said[0])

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

    def orient(self, edit=None, sigs='same', soft=False, limits=None, sizes=None, shift=None, was_shift=None, across=0.0, in_library=None):
        """Orient again with the OP 2 stack `edit`ed since; returns (what was done, notes, record)."""
        from qs import names as nm, xform as X, ops
        from qs.library import stack_signature
        J, S = self.J, self.S
        st = {'id': 's2', 'name': 'Vise', 'fixture': 'v', 'jaws': {'urn': 'j', 'position': 'A', 'reversed': False},
              'plate': {'urn': 'p', 'position': 'Left', 'pattern': '96', 'rotation': 0}}
        item = {'v': {'kind': nm.VISE}, 'j': {'kind': nm.SOFT_JAW if soft else nm.HARD_JAW, 'cut_opening_cm': 5}}
        was = stack_signature(dict(st, shift=was_shift), item['v'])
        st.update(edit or {})
        c = object.__new__(J.OrientController)
        c.lib = MagicMock(stacks={'s2': dict(st, jaws=in_library)} if in_library else {})
        c.lib.item.side_effect = item.get
        c.lib.clamp_range.return_value = limits
        c._extra_stack = lambda k: st if k == 'op2' else None
        c._later = lambda: [(2, 'op2')]
        c._op_value = lambda k, suffix: (sizes or {}).get(suffix, 0.0)     # Jaws close on
        c._op_shift, c._fmt = (lambda k: shift), (lambda cm: '{:.2f} mm'.format(cm * 10))
        c._op_pose, c._op_turn, c._op_x_dir = (lambda k: 'top'), (lambda k: 0), (lambda k: None)
        c.last_rec, c.gaps, c.built = {}, {'op2': 5}, True
        c.lib.range_note.return_value = None
        c._last_extents, c._last_o, c.retired = ((0, 0, 0), (10, 5, 2)), None, []
        plan = types.SimpleNamespace(part_offset=(-5, -2.5, .5), size=(11, 6, 3))
        held = X.held_frame(X.ident(), *ops.held_pose((-5, -2.5, .5), (5, 2.5, 2.5), 'top', 0)[:4])
        c.lib.stack = c.lib.stacks.get
        rec = {'held_frames': {'op2': held}, 'extra_stacks': {'op2': 's2'}, 'extra_widths': {'op2': 5}}
        if sigs == 'same':
            rec['extra_sigs'] = {'op2': was}
        d = self.design({k: json.dumps(v) for k, v in rec.items()})
        done = []
        fake = lambda name, ret: mock.patch.object(S, name, side_effect=lambda *a, **k: done.append(name) or ret)
        only_op2 = lambda d, create=True, key='op1': object() if key == 'op2' else None
        with mock.patch.object(S, '_group', side_effect=only_op2), mock.patch.object(S, 'pieces_match', return_value=True), \
                mock.patch.object(S, 'jaws_are_copies', return_value=True), fake('reposition_stack', {'across': across}), \
                fake('place_stack', None), mock.patch.object(S, 'stack_problem', return_value=None), fake('shift_stack', True), fake('retire_stack', True), \
                mock.patch.object(self.U, 'has_setups', return_value=True), mock.patch.object(J, '_save'):
            notes = c._place_extra_stacks(d, plan, None)
        self.frame = (held, json.loads(d.store['held_frames'])['op2'], json.loads(d.store['extra_widths'])['op2'])
        return done, notes, json.loads(d.store['extra_sigs']).get('op2') == stack_signature(
            dict(st, shift=shift), item['v'])

    def test_jaw_width(self):
        self.orient(sizes={'_grip': 2.48})
        self.assertEqual(self.frame[2], 2.48)

    def test_adjust_position_lays_the_stack_out_again(self):
        done, notes, recorded = self.orient(shift=(-3.0, 0.0, -0.165))
        self.assertEqual(done, ['reposition_stack'])
        self.assertIn('moved to the position set here', notes)
        self.assertNotIn('across the jaws', notes)
        self.assertTrue(recorded)
        self.assertEqual(self.orient(shift=(-3.0, 0, -0.165), was_shift=(-3.0, 0, -0.165))[0], [])   # same: left alone
        self.assertEqual(self.orient(was_shift=(-3.0, 0, 0))[0], ['reposition_stack'])               # unticked: back
        self.assertIn('Run Soft Jaws again', self.orient(shift=(1, 0, 0), soft=True)[1])

    def test_jaws_picked_for_the_job_lay_the_stack_out_again(self):
        turned = {'urn': 'j', 'position': 'A', 'reversed': True}
        done, notes, recorded = self.orient(edit={'jaws': turned}, in_library={'urn': 'j', 'position': 'A', 'reversed': False})
        self.assertEqual((done, recorded), (['reposition_stack'], True))
        self.assertIn('set again with its jaws as they are now', notes)
        self.assertIn('as it is in the library now', self.orient(edit={'jaws': turned}, in_library=turned)[1])

    def test_adjust_position_says_when_the_jaws_no_longer_meet_the_part(self):
        self.assertIn('10.00 mm across the jaws', self.orient(shift=(0, 1.0, 0), across=1.0)[1])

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
                             (L.WCS_STOCK_BOTTOM, ('stock', 'bottom')), (L.WCS_MODEL_BOTTOM, ('model', 'bottom'))):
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

    def test_plate_top_center_uses_the_plates_fm_wcs(self):
        from qs import library as L
        base, top = object(), object()
        for flip in (False, True):
            with mock.patch.object(self.U, 'stack_base_origin', return_value=base), \
                    mock.patch.object(self.U, 'stack_plate_top', return_value=top), \
                    mock.patch.object(self.U, '_attach_at', return_value=True) as attach, \
                    mock.patch.object(self.U, '_wcs_at', return_value=True) as at, \
                    mock.patch.object(self.U, '_origin_box') as box:
                self.U._place_wcs(MagicMock(), L.WCS_PLATE_TOP, [1], flip, [], None)
            self.assertIs(at.call_args[0][1], top)
            self.assertIs(attach.call_args[0][1], base)      # simulation: still where the plate sits
            self.assertFalse(box.called)

    def test_plate_top_center_without_a_plate_says_so(self):
        from qs import library as L
        for flip in (False, True):
            notes = []
            with mock.patch.object(self.U, '_origin_box') as box, mock.patch.object(self.U, '_wcs'):
                self.U._place_wcs(MagicMock(), L.WCS_PLATE_TOP, None, flip, notes, None)
            self.assertEqual(box.call_args[0][1:3], ('model', 'top'))
            self.assertIn('Zero Point Top Center could not be used', notes[0])

    def orient_offsets(self, rec, built, op2_machine):
        """Offsets Build Job ends on after OP 2's stack is picked: OP 1 on the rotary (G55)."""
        import importlib
        from qs import library as L
        J = importlib.import_module('qs.fusion_job')

        class Drop(object):
            def __init__(self, choices, n):
                self.listItems = [types.SimpleNamespace(name=lab, isSelected=k == n) for k, lab in choices]
        drops = {'op1_offset': Drop(L.WORK_OFFSETS, 2)}
        drops.update({'op{}_offset'.format(n): Drop(L.OP2_OFFSETS, n + 1) for n in range(2, 7)})
        c = object.__new__(J.OrientController)
        c.inputs = types.SimpleNamespace(itemById=drops.get)
        c.lib = types.SimpleNamespace(machines={'trt': {'id': 'trt', 'wcs': {'op1_offset': 2}},
                                                'table': {'id': 'table', 'wcs': {'op1_offset': 4}}})
        c.last_rec, c.built, c.qs_cfg, c._manual, c._filled = rec, built, {}, set(), {}
        c._op1_offset = lambda: 2
        c._machine = lambda: c.lib.machines['trt']
        c._extra_stack = lambda k: {'machine': op2_machine} if k == 'op2' else None
        c._follow_offsets(picked='op2')
        return c._filled.get('op2_offset'), drops['op2_offset'].listItems

    def test_op2_on_the_table_after_op1_on_the_rotary(self):
        got, items = self.orient_offsets({}, False, 'table')
        self.assertEqual(got, 5)                                      # G58
        self.assertTrue(next(x for x in items if 'G58' in x.name).isSelected)
        self.assertEqual(self.orient_offsets({}, False, 'trt')[0], 3)
        # OP 2 added to a job built with one setup; a job that already has OP 2 keeps its offset.
        rec = {'op1_offset': 2, 'op2_offset': 3, 'op_count': 1}
        self.assertEqual(self.orient_offsets(rec, True, 'table')[0], 5)
        self.assertIsNone(self.orient_offsets(dict(rec, op_count=2), True, 'table')[0])

    # ------------------------------------------------------------ Fusion library

    def hub(self, name, ext, listed=True, version=7, same_folder=True, known=True, ours=None,
            found=True):
        """Refresh the library against a Fusion folder with one file in it; returns (uploaded, library here now)."""
        import importlib
        H = importlib.import_module('qs.fusion_hublib')
        path = os.path.join(self.home, 'library.json')
        was, theirs = {'stacks': {'a': {'id': 'a'}}}, {'stacks': {'a': {'id': 'a'}, 'b': {'id': 'b'}}}
        df = MagicMock(versionNumber=version, fileExtension=ext, id='f1')
        df.name = name
        df.download.side_effect = lambda p, _: not self.write(p, theirs)
        fold = MagicMock(id='folder')
        fold.dataFiles.asArray.return_value = [df] if listed else []
        df.parentFolder.id = 'folder' if same_folder else 'bin'
        fold.uploadFile.return_value.uploadState = H.adsk.core.UploadStates.UploadFinished
        fold.uploadFile.return_value.dataFile = None
        self.write(path, ours or was)
        self.write(path + '.base', was)
        self.write(path + '.meta', {'id': 'f1', 'version': 7} if known else {})
        app = MagicMock()
        if found is True:
            app.data.findFileById.return_value = df
        else:
            app.data.findFileById.side_effect = found       # an error, or nothing
        with mock.patch.object(H, 'CACHE', path), mock.patch.object(H, 'META', path + '.meta'), \
                mock.patch.object(H, 'BASE', path + '.base'), mock.patch.object(H, 'folder', return_value=fold), \
                mock.patch.object(H, '_app', return_value=app):
            H._refresh({})
        with open(path) as f:
            return fold.uploadFile.called, sorted(json.load(f)['stacks'])

    @staticmethod
    def write(path, data):
        with open(path, 'w') as f:
            json.dump(data, f)

    def test_shared_library_is_found_when_fusion_calls_it_htm(self):
        """Checked in Fusion 2707: "QuickStack library.json" has the file extension 'htm'."""
        for ext in ('htm', 'json'):
            self.assertEqual(self.hub('QuickStack library.json', ext), (False, ['a']))              # nothing new
            self.assertEqual(self.hub('QuickStack library.json', ext, version=8), (False, ['a', 'b']))  # downloaded
        self.assertEqual(self.hub('QuickStack library', 'json', version=8), (False, ['a', 'b']))

    def test_edits_here_are_merged_with_the_shared_library(self):
        ours = {'stacks': {'a': {'id': 'a'}, 'c': {'id': 'c'}}}
        self.assertEqual(self.hub('QuickStack library.json', 'htm', version=8, ours=ours), (True, ['a', 'b', 'c']))

    def test_shared_library_missing_from_the_list_is_not_uploaded_over(self):
        self.assertEqual(self.hub('QuickStack library.json', 'htm', listed=False), (False, ['a']))
        self.assertTrue(self.hub('QuickStack library.json', 'htm', listed=False, same_folder=False)[0])
        self.assertTrue(self.hub('QuickStack library.json', 'htm', listed=False, known=False)[0])   # really empty

    def test_shared_library_that_cannot_be_found_stops_the_upload(self):
        import importlib
        H = importlib.import_module('qs.fusion_hublib')
        for found in (RuntimeError('no connection'), lambda _id: None):
            with mock.patch.object(H, '_upload') as up:
                self.assertRaises(H.LostLibrary, self.hub, 'QuickStack library.json', 'htm', listed=False, found=found)
            up.assert_not_called()
        self.assertFalse(self.hub('QuickStack library.json', 'htm', found=RuntimeError('x'))[0])  # listed: not needed

    def test_turning_it_on_uploads_this_computers_library_and_says_so(self):
        """Settings used to say it was uploaded, with 0 fixtures, before anything was."""
        import importlib
        H = importlib.import_module('qs.fusion_hublib')
        disk, cache = os.path.join(self.home, 'disk.json'), os.path.join(self.home, 'hub', 'QuickStack library.json')
        self.write(disk, {'workholding': {'v': {}}, 'machines': {'m': {}}, 'stacks': {'a': {}, 'b': {}}})
        cfg, inside = {'library_path': disk, 'hub_library_folder_name': 'Shop'}, []
        df = MagicMock(id='f1', versionNumber=1, fileExtension='htm')
        df.name = 'QuickStack library.json'
        fold, app = MagicMock(id='folder'), MagicMock()
        fold.dataFiles.asArray.side_effect = lambda: list(inside)
        fold.uploadFile.side_effect = lambda p: inside.append(df) or MagicMock(
            uploadState=H.adsk.core.UploadStates.UploadFinished, dataFile=df)
        with mock.patch.object(H, 'CACHE', cache), mock.patch.object(H, 'META', cache + '.meta'), \
                mock.patch.object(H, 'BASE', cache + '.base'), mock.patch.object(H, 'folder', return_value=fold), \
                mock.patch.object(H, '_app', return_value=app):
            H._refresh(cfg)
            H._show_report(cfg, None)
            H._refresh(cfg)
        self.assertEqual(fold.uploadFile.call_count, 1)
        said = app.userInterface.messageBox.call_args[0][0]
        self.assertIn('version 1', said)
        self.assertIn('1 fixtures, 1 machines and 2 stacks', said)

    def test_turned_on_again_uses_the_library_that_was_in_use(self):
        import importlib
        H = importlib.import_module('qs.fusion_hublib')
        disk, cache = os.path.join(self.home, 'disk.json'), os.path.join(self.home, 'cache.json')
        with mock.patch.object(H, 'CACHE', cache), mock.patch.object(H, 'META', cache + '.meta'), \
                mock.patch.object(H, 'BASE', cache + '.base'), mock.patch.object(H, 'BEFORE_ON', cache + '.old'):
            for newer, turned_on, want in ((disk, True, 'disk'), (cache, True, 'cache'), (disk, False, 'cache')):
                for p, n in ((disk, 'disk'), (cache, 'cache'), (cache + '.base', 'cache'), (cache + '.meta', 'm')):
                    self.write(p, {'stacks': {n: {}}})
                    os.utime(p, (1000, 2000 if p == newer else 1000))
                H.start_again({'library_path': disk}, turned_on)
                H._first_copy({'library_path': disk})
                self.assertEqual(list(H._read(cache)['stacks']), [want])
                self.assertFalse(os.path.exists(cache + '.meta'))
                self.assertEqual(os.path.exists(cache + '.base'), want == 'cache')
            self.assertEqual(list(H._read(cache + '.old')['stacks']), ['cache'])        # nothing thrown away

    def test_other_files_are_never_taken_for_the_library(self):
        for name, ext in (('QuickStack library backup.json', 'json'), ('QuickStack library', 'f3d')):
            self.assertTrue(self.hub(name, ext, known=False)[0], name)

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


class PiecesFreedBeforeTheyMove(FusionStandIn):
    def test_every_piece_is_free_before_any_moves(self):
        """Freeing one after another has moved made Fusion put the moved one back at its file origin."""
        fs, did = self.load('fusion_stack'), []

        class Piece(object):
            def __init__(self, name):
                object.__setattr__(self, 'name', name)

            def __setattr__(self, attr, value):
                did.append(attr)
        px = {k: Piece(k) for k in ('holder', 'jaw1', 'stock')}
        self.adsk.core.Matrix3D = mock.MagicMock()
        with mock.patch.object(fs, '_unground', side_effect=lambda o: did.append('free')), \
                mock.patch.object(fs, '_capture'), mock.patch.object(fs, '_check_moved', return_value='ok'), \
                mock.patch.object(fs, '_inside', return_value=[]):
            fs._put(None, 'op1', px, {k: [[1, 0, 0, 0]] * 4 for k in px})
        self.assertEqual(did, ['free'] * 3 + ['transform2', 'isGrounded'] * 3)


class SoftJawSetupAtBuild(FusionStandIn):
    """Build makes the OP2 Softjaws setup before the jaws are cut."""
    def build(self, soft, kept=False, waiting=False, ops=0, same_stack=True):
        fs, group = self.load('fusion_setup'), mock.MagicMock()
        group.name = 'Workholding Op2:1'
        body = mock.MagicMock()
        body.assemblyContext.fullPathName = 'X:1+Workholding Op2{}:1+Jaw:1'.format('' if same_stack else ' (old 1)')
        setup = mock.MagicMock(models=[body]) if kept else None
        if setup:
            setup.allOperations.count = ops
        design = mock.MagicMock()
        design.attributes.itemByName.return_value = mock.MagicMock() if waiting else None
        with mock.patch.object(fs, '_cam'), mock.patch.object(fs, 'find_setup', return_value=setup), \
                mock.patch.object(self.load('fusion_stack'), '_group', return_value=group), \
                mock.patch.object(fs, 'build_softjaw_setup', return_value=[]) as made:
            fs.softjaw_setup_after_build(design, soft)
        return made.called, bool(setup and setup.deleteMe.called)

    def test_made_for_soft_jaws_only(self):
        self.assertEqual(self.build(True), (True, False))
        self.assertEqual(self.build(False), (False, False))

    def test_follows_a_stack_change_until_the_jaws_are_cut(self):
        self.assertEqual(self.build(True, kept=True, waiting=True), (False, False))
        self.assertEqual(self.build(True, kept=True, waiting=True, same_stack=False), (True, True))
        self.assertEqual(self.build(False, kept=True, waiting=True), (False, True))

    def test_never_touches_a_cut_or_programmed_one(self):
        self.assertEqual(self.build(True, kept=True, same_stack=False), (False, False))
        self.assertEqual(self.build(False, kept=True, waiting=True, ops=2, same_stack=False), (False, False))


class BoltsInTheJawFile(FusionStandIn):
    def test_only_the_jaw_is_cut(self):
        B = lambda name, volume: types.SimpleNamespace(name=name, volume=volume, isSolid=True)
        bodies = [B('Normal', 307.9), B('Body1', 4.0), B('Body2', 4.0), B('Uncut jaw (stock)', 307.9)]
        jaw, bolts = self.load('fusion_stack').split_jaw(bodies)
        self.assertEqual(([b.name for b in jaw], [b.name for b in bolts]), (['Normal'], ['Body1', 'Body2']))


class SoftJawSetupFollowsOp2(FusionStandIn):
    JAW_TOP = {'wcs_orientation_mode': 'axesZX', 'wcs_origin_mode': 'modelPoint', 'wcs_origin_boxPoint': 'top center',
               'job_workOffset': '1'}
    TABLE = {'wcs_orientation_mode': 'coordinateSystem', 'wcs_origin_mode': 'point', 'wcs_origin_boxPoint': 'top center',
             'job_workOffset': '2'}

    POINT = ('QS OP2 zero', 'Part:1')
    sloped = there = False
    BASE, TOP = ('FM_PlateMount', 'Op2:1+Plate:1'), ('FM_WCS', 'Op2:1+Plate:1')

    @staticmethod
    def origin(name, path):
        return types.SimpleNamespace(name=name, assemblyContext=types.SimpleNamespace(fullPathName=path), isValid=True,
                                     entityToken=name + path, objectType='adsk::fusion::JointOrigin')

    @contextlib.contextmanager
    def patched(self, now, on, at, point, offset):
        """(fusion_setup, design): a job whose setup has these parameters, for a `with`. on: the list QuickStack has it in,
        at: the joint origin it's on, offset: the one QuickStack gave it. OP 2's own zero can be used unless self.sloped;
        self.there: QuickStack's joint origin is at it."""
        fs = self.load('fusion_setup')
        setup = mock.MagicMock()
        setup.name = 'OP2 Softjaws'
        held = [self.origin(*at)] if at else []
        setup.parameters.itemByName.side_effect = lambda n: types.SimpleNamespace(
            value=types.SimpleNamespace(value=held)) if n == 'wcs_orientation_cSys' else types.SimpleNamespace(
            expression="'{}'".format(now[n]))
        design = mock.MagicMock()
        design.attributes.itemByName.side_effect = lambda g, n: types.SimpleNamespace(
            value=offset) if n == 'softjaw_offset' and offset else None
        jo = lambda spot: (lambda stack: self.origin(*spot) if point else None)
        patches = [mock.patch.object(fs, '_cam'), mock.patch.object(fs, 'find_setup', return_value=setup),
                   mock.patch.object(fs, '_pallet_setups', lambda d, attr='wcs_pallet': {'OP2 Softjaws'} if attr == on else set()),
                   mock.patch.object(fs, 'stack_base_origin', jo(self.BASE)),
                   mock.patch.object(fs, 'stack_plate_top', jo(self.TOP)),
                   mock.patch.object(fs, '_op2_frame', lambda stack: None if self.sloped else ((0, 0, 1), (1, 0, 0), (0, 0, -1))),
                   mock.patch.object(fs, '_point_at', lambda d, frame: self.origin(*self.POINT) if self.there else None),
                   mock.patch.object(self.load('fusion_stack'), 'workholding_occurrences', return_value=[])]
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            yield fs, design

    def moves(self, now, zero, on=None, point=True, at=BASE, offset=None):
        """Does a setup that's already there get `zero`? See patched()."""
        with self.patched(now, on, at, point, offset) as (fs, design), \
                mock.patch.object(fs, '_wcs_on_plate', return_value=True) as placed, \
                mock.patch.object(fs, '_place_wcs') as on_jaws, \
                mock.patch.object(fs, '_wcs_at', return_value=True) as at_point, \
                mock.patch.object(fs, '_new_point', return_value='new'), mock.patch.object(fs, '_remember_pallet') as lists, \
                mock.patch.object(fs, '_work_offset') as gave, \
                mock.patch.object(fs, 'queue_call') as queued:
            self.notes = fs.softjaw_wcs_later(design, zero)
            self.assertFalse(placed.called or on_jaws.called or at_point.called)       # never inside the command
            if queued.called:
                queued.call_args[0][0]()
                if zero is None or (zero[0] == 'op2_point' and self.sloped):
                    self.assertEqual(on_jaws.call_args[0][1], 'model_top')
                    self.assertFalse(placed.called or gave.called)
                else:
                    if zero[0] == 'op2_point':
                        self.assertTrue(at_point.called)
                        self.assertEqual([c[0][3] for c in lists.call_args_list if c[0][2]], ['wcs_op2_point'])
                    else:
                        self.assertEqual(placed.call_args[0][1], zero[0])
                    self.assertEqual(gave.call_args[0][1], zero[1])
                    design.attributes.add.assert_called_with('QuickStack', 'softjaw_offset', str(zero[1]))
        self.assertEqual(bool(self.notes), queued.called)
        return queued.called

    def test_one_on_the_jaws_goes_to_op2s_zero(self):
        self.assertTrue(self.moves(self.JAW_TOP, ('pallet', 2)))
        self.assertTrue(self.moves(self.JAW_TOP, ('op2_point', 2)))
        self.assertFalse(self.moves(self.JAW_TOP, None))
        # You were told to pick its offset yourself there: one you did pick stays.
        self.assertFalse(self.moves(dict(self.JAW_TOP, job_workOffset='5'), ('op2_point', 2)))
        self.assertTrue(self.moves(dict(self.JAW_TOP, job_workOffset='2'), ('op2_point', 3), offset='2'))
        self.assertFalse(self.moves(self.JAW_TOP, ('plate_top', 2), point=False))

    def test_one_on_the_table_follows_op2(self):
        self.assertFalse(self.moves(self.TABLE, ('pallet', 2), 'wcs_pallet'))
        self.assertTrue(self.moves(self.TABLE, ('pallet', 3), 'wcs_pallet'))
        self.assertTrue(self.moves(self.TABLE, ('plate_top', 2), 'wcs_pallet'))
        self.assertTrue(self.moves(self.TABLE, ('pallet', 3), 'wcs_pallet', offset='2'))

    def test_goes_with_op2s_zero_onto_the_part(self):
        """It stayed on the table, on the offset OP 2 now uses on the part, and nothing said so."""
        zero = ('op2_point', 2)
        self.assertTrue(self.moves(self.TABLE, zero, 'wcs_pallet'))
        self.assertIn('G55 on the part', self.notes[0])
        self.assertTrue(self.moves(self.TABLE, zero, 'wcs_plate_top', at=self.TOP, offset='2'))

    def test_one_on_op2s_point(self):
        zero = ('op2_point', 2)
        moves = lambda z: self.moves(self.TABLE, z, 'wcs_op2_point', at=self.POINT, offset='2')
        self.assertTrue(moves(zero))                                # OP 2's zero isn't where it was
        self.there = True
        self.assertFalse(moves(zero))
        other = ('QS OP2 zero 2', 'Part:1')                         # Top, Bottom, Top again: both points are in Part
        self.assertTrue(self.moves(self.TABLE, zero, 'wcs_op2_point', at=other, offset='2'))
        self.assertTrue(moves(('op2_point', 3)))
        self.assertTrue(moves(('pallet', 2)))                       # OP 2's went back to the table
        self.there = False
        self.assertTrue(self.moves(self.TABLE, zero, 'wcs_op2_point', at=None, offset='2'))        # its point was deleted
        self.assertFalse(self.moves(self.TABLE, zero, 'wcs_op2_point', at=('My zero', 'Part:1'), offset='2'))

    def test_goes_on_the_jaws_when_op2s_zero_cant_be_used(self):
        self.sloped = True
        self.assertTrue(self.moves(self.TABLE, ('op2_point', 2), 'wcs_pallet'))
        self.assertIn('top center of the jaws', self.notes[0])
        self.assertFalse(self.moves(self.JAW_TOP, ('op2_point', 2)))

    def test_one_picked_by_hand_stays(self):
        mine = ('My zero', 'Op2:1+Plate:1')
        for zero in (('pallet', 3), ('plate_top', 2), ('op2_point', 2), None):
            self.assertFalse(self.moves(self.TABLE, zero))                                      # never QuickStack's
            self.assertFalse(self.moves(self.TABLE, zero, 'wcs_pallet', at=mine))               # another joint origin
            self.assertFalse(self.moves(dict(self.TABLE, job_workOffset='5'), zero, 'wcs_pallet', offset='2'))   # its own G58
            self.assertFalse(self.moves(self.JAW_TOP, zero, 'wcs_pallet'))                      # off the plate, by hand
        self.assertFalse(self.moves(dict(self.JAW_TOP, wcs_origin_boxPoint='bottom center'), ('pallet', 2)))
        self.assertFalse(self.moves(dict(self.JAW_TOP, wcs_origin_mode='stockPoint'), ('pallet', 2), 'wcs_pallet'))

    def test_where_op2s_zero_is(self):
        def now(params, at=None, on=None):
            with self.patched(params, on, at, True, None) as (fs, design):
                return fs.op2_zero_now(design)
        self.assertEqual(now(self.TABLE, self.BASE), 'pallet')              # picked by hand or not
        self.assertEqual(now(self.TABLE, self.TOP), 'plate_top')
        self.assertEqual(now(self.TABLE, ('FM_WCS', 'CAM Component:1+Job:1+Op2:1+Plate:1')), 'plate_top')
        self.assertEqual(now(self.TABLE, ('My zero', 'Part:1')), 'op2_point')
        self.assertEqual(now(self.JAW_TOP), 'op2_point')                    # on the part
        old = ('FM_PlateMount', 'Old Op2:1+Plate:1')                        # the stack was just replaced
        self.assertEqual(now(self.TABLE, old, 'wcs_pallet'), 'pallet')
        self.assertEqual(now(self.TABLE, old), 'op2_point')

    def follows(self, machine, op1_default='model_top'):
        """Is an OP2 Softjaws setup that's already there looked at again on this machine?"""
        soft, fs = self.load('fusion_softjaw'), self.load('fusion_setup')
        lib = types.SimpleNamespace(machines={'m': machine})
        with mock.patch.object(soft, 'cutting_zero', return_value=('pallet', 3)), \
                mock.patch.object(self.load('fusion_register'), 'load_config', return_value={}), \
                mock.patch.object(self.load('defaults'), 'op1_wcs', return_value=op1_default), \
                mock.patch.object(fs, 'softjaw_wcs_later', return_value=['moved']) as later:
            soft.follow_op2(None, lib, {'machine': 'm'})
        return later.called

    def test_follows_op2_unless_it_uses_op1s_zero(self):
        self.assertTrue(self.follows({'id': 'm', 'wcs': {}}))
        self.assertFalse(self.follows({'id': 'm', 'wcs': {'op1': 'pallet', 'softjaw': 'op1'}}))
        # OP 1's zero is on the part, so the jaws are on OP 2's: they have to follow it.
        self.assertTrue(self.follows({'id': 'm', 'wcs': {'op1': 'model_top', 'softjaw': 'op1'}}))


class ZeroReadAfterTheRefresh(FusionStandIn):
    """OP 2's zero picked on a corner was read where the part used to be (checked in Fusion): the jaws' numbers were off by
    as far as the part had moved."""
    ROOT, PART = 'CAM Component:1+Job:1', 'CAM Component:1+Job:1+Part:1+Sub:1'

    @staticmethod
    def pick(kind, path):
        return types.SimpleNamespace(objectType='adsk::fusion::' + kind, assemblyContext=types.SimpleNamespace(
            fullPathName=path) if path else None)

    def unchecked(self, mode='axesZX', origin='modelPoint', box='top center', csys=(), axis=(), bodies=1,
                  zero=('op2_point', 2), in_command=True):
        fs = self.load('fusion_setup')
        setup = mock.MagicMock(models=[1])
        says = {'wcs_orientation_mode': mode, 'wcs_origin_mode': origin, 'wcs_origin_boxPoint': box}
        picks = {'wcs_orientation_cSys': list(csys), 'wcs_orientation_axisX': list(axis)}
        setup.parameters.itemByName.side_effect = lambda n: types.SimpleNamespace(
            expression="'{}'".format(says[n])) if n in says else types.SimpleNamespace(
            value=types.SimpleNamespace(value=picks.get(n, [])))
        v = types.SimpleNamespace(x=0, y=0, z=1)
        setup.workCoordinateSystem.getAsCoordinateSystem.return_value = (v, v, v, v)
        b = types.SimpleNamespace(centerPoint=v, length=1, width=1, height=1)
        self.app.measureManager.getOrientedBoundingBox.return_value = b
        self.adsk.core.Vector3D = mock.MagicMock()
        with mock.patch.object(fs, 'find_setup', return_value=setup), mock.patch.object(fs, '_cam_product'), \
                mock.patch.object(self.load('fusion_register'), 'active_design'), \
                mock.patch.object(self.load('fusion_softjaw'), '_part_bodies', return_value=[1] * bodies), \
                mock.patch.object(fs, '_IN_COMMAND', [in_command]):
            return fs.zero_unchecked(zero)

    def test_which_zeros_wait(self):
        self.assertFalse(self.unchecked())                                          # measured on the part
        self.assertFalse(self.unchecked(box='bottom center', axis=[self.pick('ConstructionAxis', self.ROOT)]))
        self.assertTrue(self.unchecked(origin='point'))                             # a corner
        self.assertTrue(self.unchecked(box='top 1'))                                # a corner of the model box
        self.assertTrue(self.unchecked(axis=[self.pick('BRepEdge', self.PART)]))    # turns with the part
        self.assertTrue(self.unchecked(axis=[self.pick('BRepEdge', None)]))
        self.assertTrue(self.unchecked(mode='modelOrientation'))
        self.assertTrue(self.unchecked(bodies=2))                                   # not the whole part
        self.assertFalse(self.unchecked('coordinateSystem', csys=[self.pick('JointOrigin', self.PART)]))
        self.assertTrue(self.unchecked('coordinateSystem'))

    def test_not_after_the_refresh_or_on_the_plate(self):
        self.assertFalse(self.unchecked(origin='point', in_command=False))
        self.assertFalse(self.unchecked(origin='point', zero=('pallet', 2)))
        self.assertFalse(self.unchecked(origin='point', zero=None))

    def test_soft_jaws_says_the_numbers_after_the_refresh(self):
        soft, fs = self.load('fusion_softjaw'), self.load('fusion_setup')
        with mock.patch.object(soft, 'follow_op2', return_value=['moves']) as follow, \
                mock.patch.object(soft, 'cutting_zero', return_value=('op2_point', 2)), \
                mock.patch.object(soft, 'touch_off', return_value=(['Z-37'], 'LINE')) as told, \
                mock.patch.object(fs, 'write_workholding', return_value=[]) as wrote, \
                mock.patch.object(fs, 'queue_call') as queued:
            first = soft.zero_later('design', 'lib', 'stack')
            self.assertFalse(follow.called or told.called or wrote.called)          # nothing is read in the command
            self.assertIn('after you close this message', first[0])
            queued.call_args[0][0]()
        self.assertEqual(self.boxes, ['OP2 Softjaws: moves\n\nOP2 Softjaws: Z-37'])
        self.assertEqual(wrote.call_args[0][2], {'softjaw': 'stack'})
        self.assertEqual(wrote.call_args[1], {'zero_line': 'LINE'})

    def test_a_new_setup_waits_on_the_jaws(self):
        fs, st = self.load('fusion_setup'), self.load('fusion_stack')
        design = mock.MagicMock()
        design.attributes.itemByName.return_value = None
        for waits in (True, False):
            with contextlib.ExitStack() as on:
                for name, back in (('_cam', None), ('find_setup', None), ('_jaws_and_rest', ([1], [])), ('_jaw_bodies', ([1], [])),
                                   ('_setup_input', None), ('_jaw_stock', None), ('stack_base_origin', None),
                                   ('zero_unchecked', waits), ('_usable_zero', ('op2_point', 2)), ('_softjaw_toolpaths', None)):
                    on.enter_context(mock.patch.object(fs, name, return_value=back) if name not in ('_cam', '_setup_input')
                                     else mock.patch.object(fs, name))
                on.enter_context(mock.patch.object(st, '_group'))
                on.enter_context(mock.patch.object(st, 'workholding_occurrences', return_value=[]))
                on.enter_context(mock.patch.object(self.load('fusion_register'), 'load_config', return_value={}))
                to = on.enter_context(mock.patch.object(fs, '_jaws_to', return_value=True))
                top = on.enter_context(mock.patch.object(fs, '_jaws_on_top'))
                notes = fs.build_softjaw_setup(design, ('op2_point', 2))
            self.assertEqual((top.called, to.called), (waits, not waits))
            self.assertEqual(notes, [])


class SoftJawsShowsItsOp(FusionStandIn):
    def show(self, only):
        """OP 2's stack was hidden by Build; what shows when Soft Jaws runs."""
        fs = self.load('fusion_stack')
        groups = {'op1': mock.MagicMock(isLightBulbOn=True), 'op2': mock.MagicMock(isLightBulbOn=False)}
        with mock.patch.object(fs, '_group', side_effect=lambda d, create, key: groups.get(key)):
            fs.show_op(None, 'op2', only)
        return sorted(k for k, g in groups.items() if g.isLightBulbOn)

    def test_op2_always_shows(self):
        """Hidden jaws were left out of the OP2 Softjaws setup, so it was never made."""
        self.assertEqual(self.show(False), ['op1', 'op2'])
        self.assertEqual(self.show(True), ['op2'])

    def test_shown_before_the_jaws_are_used(self):
        import inspect
        src = inspect.getsource(self.load('fusion_softjaw')._Controller.execute)
        self.assertLess(src.index('show_op('), src.index('cut_jaws('))
        self.assertLess(src.index('show_op('), src.index('build_softjaw_setup('))


class FirstOpShowing(FusionStandIn):
    def show(self, on, new):
        """on: {op key: is it showing}; what shows after Build added `new`."""
        fs = self.load('fusion_stack')
        groups = {k: mock.MagicMock(isLightBulbOn=v) for k, v in on.items()}
        with mock.patch.object(fs, '_group', side_effect=lambda d, create, key: groups.get(key)):
            self.first = fs.show_first(None, new)
        return sorted(k for k, g in groups.items() if g.isLightBulbOn)

    def test_a_new_job_shows_prep_or_op1(self):
        self.assertEqual(self.show({'op1': True, 'op2': True}, ['op2', 'op1']), ['op1'])
        self.assertEqual(self.first, 'op1')
        self.assertEqual(self.show({'prep': True, 'op1': True, 'op2': True}, ['prep', 'op2', 'op1']), ['prep'])
        self.assertEqual(self.first, 'prep')

    def test_later_builds_show_the_stack_you_swapped(self):
        self.assertEqual(self.show({'op1': False, 'op2': True}, []), ['op2'])
        self.assertIsNone(self.first)                                                 # nothing new: left as it was
        self.assertEqual(self.show({'op1': True, 'op2': True}, ['op2']), ['op2'])
        self.assertEqual(self.first, 'op2')
        self.assertEqual(self.show({'op1': False, 'op2': True, 'op3': True}, ['op3', 'op2']), ['op2'])


if __name__ == '__main__':
    unittest.main()
