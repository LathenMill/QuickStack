"""Stack pictures: a PNG of each stack, kept in a 'pictures' folder beside library.json so every
computer that shares the library sees them. No adsk here (fusion_pictures takes and shows them).

A picture belongs to the stack as it was when it was taken: its file name carries a short
fingerprint of the stack's setup (everything but its id, name and notes). Change the stack in
Stack and its old picture stops showing until a new one is taken. Rename keeps it; Duplicate
copies it (same setup, same picture).

File names also carry a time stamp: a Fusion dialog can keep showing the image it first loaded
from a path, so a new picture always gets a new name.
"""

import hashlib
import json
import os
import re
import shutil
import struct
import time
import zlib

FOLDER = 'pictures'
WIDTH, HEIGHT = 960, 600      # rendered size in pixels, before cropping to the stack
PAD = 0.04                    # space left around the stack after cropping, as a share of its size
# Largest the picture is shown, in dialog points (Fusion shows 1 pixel as 1 point at scale 1).
BOX_LIBRARY = (280, 170)
BOX_ORIENT = (300, 130)
IGNORED = ('id', 'name', 'notes')
# prune never deletes a picture taken this close to (or after) the library file's last save: on a
# shared library, another computer's new picture can sync before its library.json change does.
RECENT_MS = 10 * 60 * 1000

_NAME = re.compile(r'^(?P<id>.+)--(?P<fp>[0-9a-f]{8})--(?P<stamp>\d+)\.png$')


def folder(library_path):
    """The pictures folder for the library file at library_path."""
    return os.path.join(os.path.dirname(os.path.abspath(library_path)), FOLDER)


def fingerprint(stack):
    """8 hex digits that change when the stack's setup changes (not its name, id or notes)."""
    data = {k: v for k, v in stack.items() if k not in IGNORED}
    text = json.dumps(data, sort_keys=True, default=str)
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]


def _base(stack_id):
    return re.sub(r'[^A-Za-z0-9_-]+', '_', str(stack_id))


def _entries(library_path):
    """Every picture file in the folder: [(base id, fingerprint, stamp, path)], oldest first."""
    d = folder(library_path)
    try:
        names = os.listdir(d)
    except OSError:
        return []
    out = []
    for n in names:
        m = _NAME.match(n)
        if m:
            out.append((m.group('id'), m.group('fp'), int(m.group('stamp')), os.path.join(d, n)))
    return sorted(out, key=lambda e: e[2])


def find(library_path, stack):
    """The newest picture of this stack as it is now, or None."""
    if not stack or not stack.get('id'):
        return None
    base, fp = _base(stack['id']), fingerprint(stack)
    hits = [p for b, f, _, p in _entries(library_path) if b == base and f == fp]
    return hits[-1] if hits else None


def new_path(library_path, stack, stamp=None):
    """Where to save a new picture of this stack (makes the folder)."""
    d = folder(library_path)
    if not os.path.isdir(d):
        os.makedirs(d)
    stamp = int(time.time() * 1000) if stamp is None else int(stamp)
    base = _base(stack['id'])
    mine = [s for b, _, s, _ in _entries(library_path) if b == base]
    if mine:
        stamp = max(stamp, mine[-1] + 1)     # always newer than the last one, whatever the clock says
    return os.path.join(d, '{}--{}--{}.png'.format(base, fingerprint(stack), stamp))


def copy_picture(library_path, src_stack, dst_stack):
    """Duplicate: the copy starts with the original's picture. Returns the new path or None."""
    src = find(library_path, src_stack)
    if not src:
        return None
    dst = new_path(library_path, dst_stack)
    shutil.copyfile(src, dst)
    return dst


def prune(library_path, stacks):
    """Delete pictures nobody will see again: of stacks no longer in the library, of a stack's
    old setup, and older copies of its current one. stacks: the library's stacks (dict by id or
    a list), as just read from library_path. Pictures taken from RECENT_MS before the library
    file's last save onwards are kept (they may belong to a change still syncing); a later prune
    takes them. Files that can't be deleted (open, syncing) are left. Returns the paths deleted.
    Deletes nothing when library_path can't be read or there are no stacks: a sync client
    replaces library.json by deleting it and writing a new one, and read in that moment it has
    no stacks, so every picture would look like a deleted stack's."""
    try:
        recent = os.path.getmtime(library_path) * 1000.0 - RECENT_MS
    except OSError:
        return []
    live = {}
    for st in (stacks.values() if isinstance(stacks, dict) else stacks):
        if st and st.get('id'):
            live[_base(st['id'])] = fingerprint(st)
    if not live:
        return []
    newest = {}
    for b, f, _, p in _entries(library_path):
        if live.get(b) == f:
            newest[b] = p                     # oldest first, so the last one wins
    gone = []
    for b, f, stamp, p in _entries(library_path):
        if newest.get(b) != p and stamp < recent:
            try:
                os.remove(p)
                gone.append(p)
            except OSError:
                pass
    return gone


# ------------------------------------------------------------------ PNG cropping
# Fusion saves the view with a transparent background but fits it loosely, so the stack sits in a
# wide empty border. Cropping to the pixels that aren't see-through makes the picture all stack.
# Only 8-bit RGBA, non-interlaced PNGs (what Fusion writes) are read; anything else is left alone.

_SIG = b'\x89PNG\r\n\x1a\n'


def _chunks(data):
    if data[:8] != _SIG:
        raise ValueError('not a PNG')
    pos = 8
    while pos + 8 <= len(data):
        n, = struct.unpack('>I', data[pos:pos + 4])
        yield data[pos + 4:pos + 8], data[pos + 8:pos + 8 + n]
        pos += 12 + n


def png_size(path):
    """(width, height) in pixels, or None when it can't be read."""
    try:
        with open(path, 'rb') as f:
            head = f.read(24)
        if head[:8] != _SIG or head[12:16] != b'IHDR':
            return None
        return struct.unpack('>II', head[16:24])
    except (OSError, struct.error):
        return None


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def read_rgba(data):
    """(width, height, rows) from 8-bit RGBA PNG bytes; rows are bytearrays of width*4."""
    ihdr, idat = None, []
    for typ, body in _chunks(data):
        if typ == b'IHDR':
            ihdr = struct.unpack('>IIBBBBB', body)
        elif typ == b'IDAT':
            idat.append(body)
    if ihdr is None:
        raise ValueError('no IHDR')
    w, h, depth, ctype, _, _, interlace = ihdr
    if depth != 8 or ctype != 6 or interlace:
        raise ValueError('not 8-bit RGBA')
    raw = zlib.decompress(b''.join(idat))
    stride, bpp = w * 4, 4
    rows, prev = [], bytearray(stride)
    pos = 0
    for _ in range(h):
        ft = raw[pos]
        cur = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if ft == 1:
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 255
        elif ft == 2:
            cur = bytearray((x + y) & 255 for x, y in zip(cur, prev))
        elif ft == 3:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((left + prev[i]) >> 1)) & 255
        elif ft == 4:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                up_left = prev[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + _paeth(left, prev[i], up_left)) & 255
        elif ft != 0:
            raise ValueError('bad PNG filter')
        rows.append(cur)
        prev = cur
    return w, h, rows


def write_rgba(w, h, rows):
    """8-bit RGBA PNG bytes (no filtering: small pictures, simple and safe)."""
    def chunk(typ, body):
        return struct.pack('>I', len(body)) + typ + body + struct.pack('>I', zlib.crc32(typ + body) & 0xffffffff)
    raw = b''.join(b'\x00' + bytes(r) for r in rows)
    return (_SIG + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)) +
            chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def content_box(w, h, rows, alpha_min=8):
    """(x0, y0, x1, y1), end-exclusive, around every pixel that isn't (nearly) see-through; None
    when the picture is empty."""
    x0, y0, x1, y1 = w, h, -1, -1
    for y, r in enumerate(rows):
        alpha = r[3::4]
        hits = [x for x, a in enumerate(alpha) if a >= alpha_min]
        if hits:
            y0, y1 = min(y0, y), y
            x0, x1 = min(x0, hits[0]), max(x1, hits[-1])
    if x1 < 0:
        return None
    return x0, y0, x1 + 1, y1 + 1


def crop_to_content(path, pad=PAD):
    """Crop the PNG at path to what's in it plus a little space. Returns the new (width, height),
    or None when it was left as it was (not RGBA, empty, no background to crop)."""
    with open(path, 'rb') as f:
        data = f.read()
    try:
        w, h, rows = read_rgba(data)
    except (ValueError, zlib.error, struct.error):
        return None
    box = content_box(w, h, rows)
    if box is None:
        return None
    x0, y0, x1, y1 = box
    m = int(round(max(x1 - x0, y1 - y0) * pad))
    x0, y0, x1, y1 = max(0, x0 - m), max(0, y0 - m), min(w, x1 + m), min(h, y1 + m)
    if (x0, y0, x1, y1) == (0, 0, w, h):
        return None
    out = [r[x0 * 4:x1 * 4] for r in rows[y0:y1]]
    with open(path, 'wb') as f:
        f.write(write_rgba(x1 - x0, y1 - y0, out))
    return x1 - x0, y1 - y0


def display_scale(size, box):
    """Scale that shows a picture of size (w, h) pixels as large as fits in box (w, h) points,
    never larger than its own pixels (it would go blurry)."""
    if not size or not size[0] or not size[1]:
        return 0.5
    return min(1.0, float(box[0]) / size[0], float(box[1]) / size[1])
