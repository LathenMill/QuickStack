"""Check for Updates: what's new, when it refuses, and putting the old version back."""

import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
import zipfile
from unittest import mock

from qs import updates as U
from standin import FusionStandIn


def files(version, **more):
    out = {'QuickStack.py': b'# ' + version.encode(), 'QuickStack.manifest': b'{}',
           'qs/__init__.py': "__version__ = '{}'\n".format(version).encode()}
    out.update({k.replace('__', '/') + '.py': v for k, v in more.items()})
    return out


def zipped(content, top='QuickStack/'):
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        for k, v in content.items():
            z.writestr(top + k, v)
    return b.getvalue()


class GitHub(object):
    """Stands in for GitHub: answers with these versions' zips."""
    def __init__(self, **content):
        self.zips, self.list, self.asked = {}, [], []
        for name, data in content.items():
            self.add(name[1:].replace('_', '.'), data)

    def add(self, version, data):
        url = U.DOWNLOADS + 'v{0}/QuickStack-{0}.zip'.format(version)
        self.zips[url] = data
        self.list.append({'tag_name': 'v' + version, 'draft': False, 'prerelease': False,
                          'body': "## What's Changed\n* {0} Did {0} by @a in https://github.com/x/y/pull/1\n\n"
                                  "## New Contributors\n* @b made their first contribution in https://github.com/x\n"
                                  '**Full Changelog**: https://github.com/x'.format(version),
                          'assets': [{'name': 'QuickStack-{}.zip'.format(version), 'browser_download_url': url,
                                      'digest': 'sha256:' + hashlib.sha256(data).hexdigest()}]})

    def __call__(self, url):
        self.asked.append(url)
        if not url.startswith(U.API):
            return self.zips[url]
        page = int(url.rsplit('page=', 1)[1]) - 1
        return json.dumps(self.list[page * U.PER_PAGE:(page + 1) * U.PER_PAGE]).encode()


class Reading(unittest.TestCase):
    def test_newest_first_by_number(self):
        g = GitHub(v0_9_0=b'a', v0_59_5=b'b', v0_59_12=b'c')
        self.assertEqual([r.version for r in U.look('0.0.1', g)], ['0.59.12', '0.59.5', '0.9.0'])

    def test_only_what_can_be_installed(self):
        g = GitHub(v0_1_0=b'a', v0_1_1=b'b', v0_1_2=b'c', v0_1_3=b'd', v0_1_4=b'e')
        g.list[1]['draft'] = True
        g.list[2]['assets'][0]['browser_download_url'] = 'https://elsewhere.test/QuickStack-0.1.2.zip'
        g.list[3]['assets'][0]['digest'] = None
        g.list[4]['tag_name'] = 'nightly'
        self.assertEqual([r.version for r in U.look('0.0.1', g)], ['0.1.0'])

    def test_what_changed_since_yours(self):
        found = U.look('0.0.1', GitHub(v0_1_0=b'a', v0_1_1=b'b', v0_1_2=b'c', v0_1_3=b'd'))
        self.assertEqual(U.whats_new(found, '0.1.0', '0.1.2'), ['0.1.2: Did 0.1.2', '0.1.1: Did 0.1.1'])
        self.assertEqual(U.whats_new(found, '', '0.1.2'), [])

    def test_long_list_is_cut(self):
        found = [U.Release('0.1.{}'.format(k), ['x'], '', '') for k in range(30, 0, -1)]
        lines = U.whats_new(found, '0.1.0', '0.1.30')
        self.assertEqual((len(lines), lines[-1]), (U.MAX_LINES + 1, 'and 18 more'))

    def test_answers_that_are_not_releases(self):
        self.assertEqual(U.look('0.0.1', lambda url: b'{"message": "rate limit"}'), [])
        with self.assertRaises(U.UpdateError):
            U.look('0.0.1', lambda url: b'<html>')

    def test_looks_back_to_yours_and_no_further(self):
        g = GitHub(**{'v0_{}_0'.format(k): b'x' for k in range(12, 0, -1)})
        with mock.patch.object(U, 'PER_PAGE', 5):
            for yours, pages in (('0.9.0', 1), ('0.7.0', 2), ('0.1.0', 3), ('0.64.25', 1)):
                g.asked = []
                found = U.look(yours, g)
                self.assertEqual((len(g.asked), found[0].version), (pages, '0.12.0'))
                self.assertTrue(yours == '0.64.25' or yours in [r.version for r in found])

    def test_cut_off_partway(self):
        answer = mock.MagicMock()
        answer.__enter__.return_value.read.side_effect = U.http.client.IncompleteRead(b'x')
        with mock.patch.object(U.urllib.request, 'urlopen', return_value=answer), \
                self.assertRaisesRegex(U.UpdateError, 'could not be reached'):
            U.look('0.1.0')

    def test_no_connection(self):
        with mock.patch.object(U.urllib.request, 'urlopen', side_effect=U.urllib.error.URLError('offline')):
            with self.assertRaisesRegex(U.UpdateError, 'could not be reached'):
                U.look('0.1.0')


class Unpacking(unittest.TestCase):
    def rel(self, data, version='0.1.1'):
        return U.Release(version, [], '', 'sha256:' + hashlib.sha256(data).hexdigest())

    def test_the_files(self):
        data = zipped(files('0.1.1'))
        self.assertEqual(U.unpack(data, self.rel(data)), files('0.1.1'))

    def test_wrong_checksum(self):
        data = zipped(files('0.1.1'))
        with self.assertRaisesRegex(U.UpdateError, 'damaged'):
            U.unpack(data + b'x', self.rel(data))

    def test_never_outside_the_folder(self):
        for bad in ('../x.py', 'qs/../../x.py', '/x.py', 'C:/x.py', 'a\\..\\x.py', '.git/config'):
            data = zipped(dict(files('0.1.1'), **{bad: b''}))
            with self.assertRaisesRegex(U.UpdateError, 'outside', msg=bad):
                U.unpack(data, self.rel(data))
        data = zipped(files('0.1.1'), top='Other/')
        with self.assertRaises(U.UpdateError):
            U.unpack(data, self.rel(data))

    def test_not_a_whole_quickstack(self):
        for content in ({'QuickStack.py': b''}, files('0.1.2')):
            data = zipped(content)
            with self.assertRaisesRegex(U.UpdateError, 'complete'):
                U.unpack(data, self.rel(data))
        with self.assertRaisesRegex(U.UpdateError, 'opened'):
            U.unpack(b'nope', self.rel(b'nope'))


class Installing(unittest.TestCase):
    def setUp(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        self.at, self.backups = os.path.join(root, 'QuickStack'), os.path.join(root, 'old')
        self.old, self.new = files('0.1.0', qs__gone=b'1', qs__same=b'2'), files('0.1.1', qs__same=b'2', qs__sub__added=b'3')
        for k, v in dict(self.old, **{'qs/__pycache__/x.pyc': b'c', 'mine.txt': b'mine'}).items():
            p = os.path.join(self.at, *k.split('/'))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'wb') as f:
                f.write(v)
        self.g = GitHub(v0_1_0=zipped(self.old), v0_1_1=zipped(self.new))

    def now(self):
        out = {}
        for d, _, names in os.walk(self.at):
            for n in names:
                p = os.path.join(d, n)
                with open(p, 'rb') as f:
                    out[os.path.relpath(p, self.at).replace(os.sep, '/')] = f.read()
        return out

    def go(self, current='0.1.0'):
        return U.update(self.at, current, U.look('0.0.1', self.g), self.backups, self.g)

    def test_installs_and_keeps_the_old_one(self):
        before = self.now()
        saved = self.go()
        self.assertEqual(self.now(), dict(self.new, **{'qs/__pycache__/x.pyc': b'c', 'mine.txt': b'mine'}))
        with zipfile.ZipFile(saved) as z:
            self.assertEqual({n[len(U.TOP):]: z.read(n) for n in z.namelist()}, self.old)
        self.assertNotEqual(before, self.now())

    def refused(self, why, **kw):
        before = self.now()
        with self.assertRaisesRegex(U.UpdateError, why):
            self.go(**kw)
        self.assertEqual(self.now(), before)
        self.assertFalse(os.path.exists(self.backups))

    def test_own_changes(self):
        with open(os.path.join(self.at, 'qs', 'same.py'), 'wb') as f:
            f.write(b'my change')
        self.refused('own changes.*qs/same.py')

    def test_an_added_file_the_release_has_too(self):
        os.mkdir(os.path.join(self.at, 'qs', 'sub'))
        with open(os.path.join(self.at, 'qs', 'sub', 'added.py'), 'wb') as f:
            f.write(b'mine')
        self.refused('own changes.*qs/sub/added.py')

    def test_a_locked_file(self):
        before, real = self.now(), os.replace

        def replace(a, b):
            if b.endswith('QuickStack.py'):
                raise PermissionError('in use')
            real(a, b)
        with mock.patch.object(U.os, 'replace', replace), self.assertRaisesRegex(U.UpdateError, 'was put back'):
            self.go()
        self.assertEqual(self.now(), before)                        # and no .new file is left behind

    def test_renamed_from_lower_to_upper_case(self):
        for a, b in (('qs__name', 'qs__Name'), ('qs__Name', 'qs__name')):
            old, new = files('0.1.1', **{a: b'1'}), files('0.1.2', **{b: b'2'})
            g = GitHub(v0_1_1=zipped(old), v0_1_2=zipped(new))
            root = os.path.join(self.backups + a, 'QuickStack')
            for k, v in old.items():
                os.makedirs(os.path.dirname(os.path.join(root, k)), exist_ok=True)
                with open(os.path.join(root, k), 'wb') as f:
                    f.write(v)
            found, self.at, real = U.look('0.1.1', g), root, U._put

            def fail(folder, path, data):
                if path == 'qs/__init__.py' and b'0.1.2' in data:
                    raise OSError('full')
                real(folder, path, data)
            with mock.patch.object(U, '_put', fail), self.assertRaisesRegex(U.UpdateError, 'was put back'):
                U.update(root, '0.1.1', found, self.backups, g)
            self.assertEqual(self.now(), old)
            U.update(root, '0.1.1', found, self.backups, g)
            self.assertEqual(self.now(), new)

    def test_version_in_the_folder(self):
        self.assertEqual(U.on_disk(self.at), '0.1.0')
        self.assertIsNone(U.on_disk(self.backups))

    def test_working_copy_or_private_version(self):
        self.refused('isn\'t one of the releases', current='0.1.5')
        os.mkdir(os.path.join(self.at, '.git'))
        before = len(self.g.asked)
        with self.assertRaisesRegex(U.UpdateError, 'working copy'):
            self.go()
        self.assertEqual(len(self.g.asked), before + 1)             # the list, and nothing downloaded

    def test_damaged_download(self):
        self.g.zips[U.look('0.0.1', self.g)[0].url] += b'x'
        self.refused('damaged')

    def test_a_missing_file_is_put_back(self):
        os.remove(os.path.join(self.at, 'qs', 'same.py'))
        self.go()
        self.assertIn('qs/same.py', self.now())

    def test_failing_partway_puts_everything_back(self):
        before, real = self.now(), U._put
        for stop in range(1, len(self.new) + 1):
            did = []

            def put(folder, path, data):
                did.append(path)
                if len(did) == stop:
                    raise OSError('disk full')
                real(folder, path, data)
            with mock.patch.object(U, '_put', put), self.assertRaisesRegex(U.UpdateError, 'was put back'):
                self.go()
            self.assertEqual(self.now(), before)

    def test_no_room_for_the_old_version_changes_nothing(self):
        before = self.now()
        with mock.patch.object(U, 'backup', side_effect=OSError('full')), \
                self.assertRaisesRegex(U.UpdateError, 'nothing was changed'):
            self.go()
        self.assertEqual(self.now(), before)


class Button(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.fu = self.load('fusion_update')
        self.reg = self.load('fusion_register')
        self.U = self.fu.U
        self.look = self.put(mock.patch.object(self.U, 'look', return_value=[
            self.U.Release('0.2.0', ['Faster Build'], '', ''), self.U.Release('0.1.0', ['First'], '', '')]))
        self.put(mock.patch.object(self.U, 'refusal', return_value=None))
        self.disk = self.put(mock.patch.object(self.U, 'on_disk', return_value=None))
        self.update = self.put(mock.patch.object(self.U, 'update'))
        self.again = mock.MagicMock()
        self.put(mock.patch.dict(sys.modules, {'quickstack_reload': self.again}))
        self.put(mock.patch.object(self.fu.importlib, 'reload', side_effect=lambda m: m))
        self.says = []
        self.adsk.core.DialogResults = types.SimpleNamespace(DialogYes='yes')
        self.adsk.core.MessageBoxButtonTypes = mock.MagicMock()
        self.answer = 'yes'
        self.app.userInterface.messageBox.side_effect = lambda text, *a: self.says.append(text) or self.answer

    def check(self, current):
        import importlib
        with mock.patch.object(importlib.import_module('qs'), '__version__', current):
            self.fu.check()

    def test_yes_installs_and_reloads(self):
        self.check('0.1.0')
        self.assertIn('0.2.0 is out. You have 0.1.0.', self.says[0])
        self.assertIn('• 0.2.0: Faster Build', self.says[0])
        self.assertNotIn('First', self.says[0])
        self.assertTrue(self.update.called and self.again.ask.called)

    def test_newer_in_the_folder_only_needs_a_reload(self):
        self.disk.return_value = '0.2.0'
        self.check('0.1.0')
        self.assertIn('Click Reload', self.says[0])
        self.assertFalse(self.update.called or self.look.called)

    def test_no_does_nothing(self):
        self.answer = 'no'
        self.check('0.1.0')
        self.assertFalse(self.update.called or self.again.ask.called)

    def test_newest_or_newer(self):
        self.check('0.2.0')
        self.check('0.9.0')
        self.assertIn('newest version', self.says[0])
        self.assertIn('newest release is 0.2.0', self.says[1])
        self.assertFalse(self.update.called)

    def test_refused_still_says_what_is_new(self):
        self.U.refusal.return_value = 'A working copy.'
        self.check('0.1.0')
        self.assertIn('Faster Build', self.says[0])
        self.assertIn('A working copy.', self.says[0])
        self.assertFalse(self.update.called)

    def test_failed_install_does_not_reload(self):
        self.update.side_effect = self.U.UpdateError('It was put back.')
        self.check('0.1.0')
        self.assertIn('was not installed', self.says[-1])
        self.assertFalse(self.again.ask.called)

    def test_offline(self):
        self.look.side_effect = self.U.UpdateError('GitHub could not be reached.')
        self.check('0.1.0')
        self.assertIn('could not be reached', self.says[0])
        self.assertEqual(self.fu.news('0.1.0', '0.2.0'), '')

    def test_news_after_a_reload(self):
        self.assertIn('What changed since 0.1.0:\n• 0.2.0: Faster Build', self.fu.news('0.1.0', '0.2.0'))
        self.look.reset_mock()
        for old, new in (('0.2.0', '0.2.0'), ('0.2.0', '0.1.0'), ('', '0.2.0')):
            self.assertEqual(self.fu.news(old, new), '')
        self.assertFalse(self.look.called)                         # an ordinary reload doesn't go online


if __name__ == '__main__':
    unittest.main()
