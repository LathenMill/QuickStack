import os
import shutil
import tempfile
import unittest

from qs import pictures as pic

STACK = {'id': 'ksc3-pos-a', 'name': 'KSC3 position A', 'machine': 'mam42v', 'fixture': 'urn:vise',
         'plate': None, 'adapter': {'urn': 'urn:ap', 'position': 'Center', 'rotation': 0},
         'jaws': {'urn': 'urn:jaw', 'position': 'A', 'reversed': False}, 'mount': '', 'notes': '',
         'offsets': {'x_cm': 0.0, 'y_cm': 0.0, 'z_cm': 0.0, 'rot_deg': 0.0}}


class PicturesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.lib = os.path.join(self.dir, 'library.json')

    def tearDown(self):
        shutil.rmtree(self.dir)

    def _take(self, stack, stamp=None):
        p = pic.new_path(self.lib, stack, stamp)
        with open(p, 'wb') as f:
            f.write(b'png')
        return p

    def test_folder_is_beside_the_library(self):
        self.assertEqual(pic.folder(self.lib), os.path.join(self.dir, 'pictures'))

    def test_none_until_taken(self):
        self.assertIsNone(pic.find(self.lib, STACK))
        self.assertIsNone(pic.find(self.lib, None))
        p = self._take(STACK)
        self.assertEqual(pic.find(self.lib, STACK), p)
        self.assertTrue(os.path.isdir(pic.folder(self.lib)))

    def test_rename_and_notes_keep_the_picture(self):
        p = self._take(STACK)
        self.assertEqual(pic.find(self.lib, dict(STACK, name='New name', notes='hi')), p)

    def test_changed_setup_hides_the_old_picture(self):
        self._take(STACK)
        moved = dict(STACK, jaws=dict(STACK['jaws'], reversed=True))
        self.assertIsNone(pic.find(self.lib, moved))
        self.assertNotEqual(pic.fingerprint(moved), pic.fingerprint(STACK))
        self.assertEqual(pic.fingerprint(dict(STACK)), pic.fingerprint(STACK))

    def test_newest_wins_and_names_always_move_on(self):
        first = self._take(STACK, stamp=5000)
        second = self._take(STACK, stamp=1000)       # clock went back: still a newer, different name
        self.assertNotEqual(first, second)
        self.assertEqual(pic.find(self.lib, STACK), second)

    def test_other_stacks_are_separate(self):
        self._take(STACK)
        other = dict(STACK, id='ksc3-pos-b')
        self.assertIsNone(pic.find(self.lib, other))

    def test_odd_ids_make_safe_file_names(self):
        st = dict(STACK, id='a/b:c d')
        p = self._take(st)
        self.assertEqual(os.path.dirname(p), pic.folder(self.lib))
        self.assertEqual(pic.find(self.lib, st), p)

    def test_duplicate_copies_the_picture(self):
        self._take(STACK)
        dup = dict(STACK, id='ksc3-pos-a-2', name='Copy')
        p = pic.copy_picture(self.lib, STACK, dup)
        self.assertEqual(pic.find(self.lib, dup), p)
        self.assertIsNone(pic.copy_picture(self.lib, dict(STACK, id='none'), dup))

    def _library_saved(self, secs):
        with open(self.lib, 'w') as f:
            f.write('{}')
        os.utime(self.lib, (secs, secs))

    def test_prune_keeps_only_the_current_newest(self):
        self._library_saved(4_000_000_000.0)           # saved well after every picture
        old_setup = self._take(dict(STACK, mount='x'))
        older = self._take(STACK, stamp=1)
        newest = self._take(STACK, stamp=2)
        deleted_stack = self._take(dict(STACK, id='gone'))
        other = os.path.join(pic.folder(self.lib), 'readme.txt')
        with open(other, 'w') as f:
            f.write('not ours')
        gone = pic.prune(self.lib, {STACK['id']: STACK})
        self.assertEqual(sorted(gone), sorted([old_setup, older, deleted_stack]))
        self.assertEqual(pic.find(self.lib, STACK), newest)
        self.assertTrue(os.path.exists(other))        # only QuickStack's own picture files go
        self.assertEqual(pic.prune(self.lib, [STACK]), [])

    def test_prune_keeps_pictures_newer_than_the_library(self):
        # Shared library: another computer edited a stack and took its picture; the picture has
        # synced here, the library.json change not yet. This computer's copy doesn't know it.
        with open(self.lib, 'w') as f:
            f.write('{}')
        saved = 1_700_000_000.0
        os.utime(self.lib, (saved, saved))
        ms = int(saved * 1000)
        stale = self._take(dict(STACK, mount='x'), stamp=ms - pic.RECENT_MS - 1)
        syncing = self._take(dict(STACK, mount='y'), stamp=ms + 5000)
        unknown = self._take(dict(STACK, id='made-elsewhere'), stamp=ms + 6000)
        current = self._take(STACK, stamp=ms - pic.RECENT_MS - 10)
        gone = pic.prune(self.lib, [STACK])
        self.assertEqual(gone, [stale])
        for p in (syncing, unknown, current):
            self.assertTrue(os.path.exists(p))

    def test_prune_without_folder(self):
        self._library_saved(4_000_000_000.0)
        self.assertEqual(pic.prune(self.lib, [STACK]), [])

    def test_prune_deletes_nothing_while_the_library_is_being_replaced(self):
        # A sync client deletes library.json and writes the new one: read in between, the
        # library has no stacks and no file date. Every picture would look like a deleted stack's.
        mine = self._take(STACK, stamp=1)
        other = self._take(dict(STACK, id='other'), stamp=1)
        self.assertEqual(pic.prune(self.lib, {}), [])           # no file
        self._library_saved(4_000_000_000.0)
        self.assertEqual(pic.prune(self.lib, {}), [])           # file, but no stacks in it yet
        self.assertTrue(os.path.exists(mine) and os.path.exists(other))
        self.assertEqual(pic.prune(self.lib, [STACK]), [other])  # read properly: only the gone one


def _png(w, h, pixel, filters=(0, 1, 2, 3, 4)):
    """An RGBA PNG whose rows use each filter type in turn (Fusion's writer mixes them)."""
    import struct
    import zlib
    rows = [bytearray(b''.join(bytes(pixel(x, y)) for x in range(w))) for y in range(h)]
    raw, prev = bytearray(), bytearray(w * 4)
    for y, r in enumerate(rows):
        ft = filters[y % len(filters)]
        out = bytearray()
        for i, v in enumerate(r):
            a = r[i - 4] if i >= 4 else 0
            b = prev[i]
            c = prev[i - 4] if i >= 4 else 0
            pred = {0: 0, 1: a, 2: b, 3: (a + b) >> 1, 4: pic._paeth(a, b, c)}[ft]
            out.append((v - pred) & 255)
        raw += bytes([ft]) + out
        prev = r

    def chunk(typ, body):
        return struct.pack('>I', len(body)) + typ + body + struct.pack('>I', zlib.crc32(typ + body) & 0xffffffff)
    data = (pic._SIG + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)) +
            chunk(b'IDAT', zlib.compress(bytes(raw))) + chunk(b'IEND', b''))
    return data, rows


def _stack_pixel(x, y):
    """A 20 x 10 'stack' at (30..49, 12..21) in a see-through 100 x 40 picture, with colour."""
    if 30 <= x < 50 and 12 <= y < 22:
        return (x * 3 % 256, y * 7 % 256, (x + y) % 256, 255)
    return (200, 200, 200, 0)


class CropTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'p.png')

    def tearDown(self):
        shutil.rmtree(self.dir)

    def _write(self, data):
        with open(self.path, 'wb') as f:
            f.write(data)

    def test_reads_every_filter(self):
        data, rows = _png(100, 40, _stack_pixel)
        w, h, got = pic.read_rgba(data)
        self.assertEqual((w, h), (100, 40))
        self.assertEqual([bytes(r) for r in got], [bytes(r) for r in rows])

    def test_box_around_what_shows(self):
        data, _ = _png(100, 40, _stack_pixel)
        self.assertEqual(pic.content_box(*pic.read_rgba(data)), (30, 12, 50, 22))

    def test_crop_keeps_the_stack_with_a_little_space(self):
        data, rows = _png(100, 40, _stack_pixel)
        self._write(data)
        self.assertEqual(pic.png_size(self.path), (100, 40))
        self.assertEqual(pic.crop_to_content(self.path, pad=0.1), (24, 14))   # 2 px all round
        self.assertEqual(pic.png_size(self.path), (24, 14))
        w, h, got = pic.read_rgba(open(self.path, 'rb').read())
        self.assertEqual(bytes(got[2][8:16]), bytes(rows[12][120:128]))      # same pixels, moved
        self.assertIsNone(pic.crop_to_content(self.path, pad=0.1))          # already cropped

    def test_crop_stops_at_the_edge(self):
        data, _ = _png(10, 10, lambda x, y: (0, 0, 0, 255 if x >= 8 else 0))
        self._write(data)
        # 5 px space (half the longer side) to the left, none past the right edge
        self.assertEqual(pic.crop_to_content(self.path, pad=0.5), (7, 10))

    def test_empty_or_not_rgba_is_left_alone(self):
        data, _ = _png(10, 10, lambda x, y: (0, 0, 0, 0))
        self._write(data)
        self.assertIsNone(pic.crop_to_content(self.path))
        self._write(b'not a png at all')
        self.assertIsNone(pic.crop_to_content(self.path))
        self.assertIsNone(pic.png_size(self.path))
        self.assertIsNone(pic.png_size(os.path.join(self.dir, 'missing.png')))

    def test_display_scale_fits_the_box_never_enlarges(self):
        self.assertAlmostEqual(pic.display_scale((560, 340), (280, 170)), 0.5)
        self.assertAlmostEqual(pic.display_scale((600, 260), (300, 130)), 0.5)
        self.assertAlmostEqual(pic.display_scale((100, 50), (280, 170)), 1.0)
        self.assertAlmostEqual(pic.display_scale(None, (280, 170)), 0.5)


if __name__ == '__main__':
    unittest.main()
