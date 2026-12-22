import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from qs import config_file as C


class ConfigFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.data = os.path.join(self.dir, 'data')
        self.addin = os.path.join(self.dir, 'addin')
        os.makedirs(self.data)
        os.makedirs(self.addin)
        self.cfg = os.path.join(self.data, 'config.json')
        self.old = os.path.join(self.addin, 'config.json')

    def write(self, path, data):
        with open(path, 'w') as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def test_normal(self):
        self.write(self.cfg, {'local_jobs': True, 'local_folder': self.dir})
        cfg, note = C.load(self.cfg, self.old)
        self.assertEqual(cfg['local_folder'], self.dir)
        self.assertIsNone(note)

    def test_damaged_file_is_kept_not_overwritten(self):
        self.write(self.cfg, '{"local_jobs": tr')
        cfg, note = C.load(self.cfg, self.old)
        self.assertEqual(cfg, {C.LOST: True})
        self.assertIn('damaged', note)
        kept = [n for n in os.listdir(self.data) if n.startswith('config.damaged-')]
        self.assertEqual(len(kept), 1)
        # Still known the next time, until Settings is saved: jobs must not go to the cloud meanwhile.
        cfg, note = C.load(self.cfg, self.old)
        self.assertEqual(C.where_jobs_go(cfg)[0], C.BLOCKED)
        self.assertIsNone(note)

    def test_locked_file(self):
        self.write(self.cfg, {'local_jobs': True, 'local_folder': self.dir})
        with mock.patch.object(C, 'READ_WAIT', 0), mock.patch('builtins.open', side_effect=PermissionError):
            cfg, note = C.load(self.cfg, self.old)
        self.assertTrue(cfg[C.UNREADABLE])
        self.assertIn('read', note)
        self.assertEqual(C.where_jobs_go(cfg)[0], C.BLOCKED)
        self.assertEqual(C.load(self.cfg, self.old)[0]['local_folder'], self.dir)    # file untouched

    def test_locked_for_a_moment_is_read(self):
        self.write(self.cfg, {'local_jobs': True, 'local_folder': self.dir})
        real, calls = open, []

        def busy_twice(*a, **k):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError
            return real(*a, **k)
        with mock.patch.object(C, 'READ_WAIT', 0), mock.patch('builtins.open', busy_twice):
            cfg, note = C.load(self.cfg, self.old)
        self.assertEqual((cfg['local_folder'], note), (self.dir, None))

    def test_where_jobs_go(self):
        go = lambda *a, **k: C.where_jobs_go(*a, **k)[0]
        self.assertEqual(go({}), C.CLOUD)
        self.assertEqual(go({'local_folder': 'x'}), C.CLOUD)
        self.assertEqual(C.where_jobs_go({'local_jobs': True, 'local_folder': 'x'}), (C.LOCAL, 'x'))
        self.assertEqual(go({'local_jobs': True}), C.BLOCKED)                       # no folder chosen
        self.assertEqual(go({}, job_is_local=True), C.BLOCKED)                      # setting turned off since
        self.assertEqual(go({}, job_is_local=True, job_in_cloud=True), C.CLOUD)     # the user put it there
        self.assertEqual(go({C.UNREADABLE: True}, job_in_cloud=True), C.BLOCKED)
        self.assertEqual(go({C.UNREADABLE: True, 'local_jobs': True, 'local_folder': 'x'}), C.LOCAL)

    def test_someone_elses_settings_are_not_used(self):
        self.write(self.old, {'local_jobs': True, 'prep_generate': True,
                              'local_folder': 'C:/Users/Someone Else/OneDrive - Shop/Jobs',
                              'library_path': self.cfg})          # this one exists here
        cfg, note = C.load(self.cfg, self.old)
        self.assertNotIn('local_folder', cfg)
        self.assertEqual(C.where_jobs_go(cfg)[0], C.BLOCKED)      # still never the cloud
        self.assertEqual(cfg['library_path'], self.cfg)
        self.assertTrue(cfg['prep_generate'])
        self.assertIn('local_folder', note)
        self.assertFalse(os.path.exists(self.old))               # moved out of the add-in folder
        self.assertTrue(os.path.exists(self.cfg))

    def test_stale_copy_in_addin_folder_removed(self):
        self.write(self.cfg, {'local_jobs': False})
        self.write(self.old, {'local_jobs': True})
        cfg, _ = C.load(self.cfg, self.old)
        self.assertFalse(cfg['local_jobs'])                       # the real settings win
        self.assertFalse(os.path.exists(self.old))

    def test_installed_in_data_folder(self):
        self.assertTrue(C.installed_in_data_folder(self.data, self.data + os.sep))
        self.assertFalse(C.installed_in_data_folder(self.addin, self.data))
        cfg, note = C.load(self.cfg, self.cfg)                    # same file: nothing moved or removed
        self.assertEqual(cfg, {})


if __name__ == '__main__':
    unittest.main()
