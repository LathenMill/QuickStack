"""What happens when Fusion is offline, with a stand-in for the Fusion API (runs everywhere)."""

import importlib
import sys
import types
import unittest
from unittest import mock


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
        self.userInterface = types.SimpleNamespace(
            activeCommand='SelectCommand', messageBox=lambda text, *rest: self.boxes.append(text))


class Offline(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
