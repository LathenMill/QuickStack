"""Check for Updates: reads QuickStack's releases and installs one over this copy. No Fusion in here (see
fusion_update.py).

Only the add-in's own files are touched: never the library, the settings or anything else in the folder. A copy that
isn't exactly a release (your own changes, or a working copy from git) is never installed over."""

import collections
import hashlib
import http.client
import io
import json
import os
import re
import urllib.error
import urllib.request
import zipfile

REPO = 'LathenMill/QuickStack'
API = 'https://api.github.com/repos/{}/releases'.format(REPO)
DOWNLOADS = 'https://github.com/{}/releases/download/'.format(REPO)
PAGE = 'https://github.com/{}/releases/latest'.format(REPO)
TOP = 'QuickStack/'                     # the folder everything in the zip is in
MUST_HAVE = ('QuickStack.py', 'QuickStack.manifest', 'qs/__init__.py')
MAX_ZIP = 50 * 1024 * 1024
MAX_LINES = 12                          # of what changed, in one message
TIMEOUT = 8
PER_PAGE, MAX_PAGES = 100, 20           # releases asked for at a time, and how often at most

# notes: what changed, one line each. digest: the zip's sha256, as GitHub gives it.
Release = collections.namedtuple('Release', 'version notes url digest')


class UpdateError(Exception):
    """What to tell the user."""


def number(text):
    """(0, 59, 5) from '0.59.5' or 'v0.59.5', or None."""
    m = re.match(r'^v?(\d+)\.(\d+)\.(\d+)$', (text or '').strip())
    return tuple(int(g) for g in m.groups()) if m else None


def note_lines(body):
    """What changed, from a release's text: GitHub lists the pull requests as '* title by @who in link'."""
    out = []
    for line in (body or '').splitlines():
        m = re.match(r'^\* (.+) by @\S+ in https?://\S+$', line.strip())
        if m:
            out.append(re.sub(r'^\d+\.\d+\.\d+\s+', '', m.group(1)))      # the title starts with its version
    return out


def releases(data):
    """The releases that can be installed, newest first, from what GitHub answers."""
    out = []
    for r in data if isinstance(data, list) else []:
        v = number(r.get('tag_name'))
        if v is None or r.get('draft') or r.get('prerelease'):
            continue
        version = '.'.join(str(n) for n in v)
        for a in r.get('assets') or []:
            if (a.get('name') == 'QuickStack-{}.zip'.format(version) and a.get('digest')
                    and str(a.get('browser_download_url')).startswith(DOWNLOADS)):
                out.append(Release(version, note_lines(r.get('body')), a['browser_download_url'], a['digest']))
                break
    return sorted(out, key=lambda r: number(r.version), reverse=True)


def whats_new(found, old, new):
    """What changed after version old, up to new, as lines. [] when the releases don't say."""
    lo, hi = number(old), number(new)
    if lo is None or hi is None:
        return []
    lines = ['{}: {}'.format(r.version, n) for r in found if lo < number(r.version) <= hi for n in r.notes]
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES] + ['and {} more'.format(len(lines) - MAX_LINES)]
    return lines


def bullets(lines):
    return '\n'.join('• ' + n for n in lines)


def fetch(url, limit=MAX_ZIP):
    """The bytes at a web address. Nothing about the user or the shop is sent."""
    try:
        ask = urllib.request.Request(url, headers={'User-Agent': 'QuickStack'})
        with urllib.request.urlopen(ask, timeout=TIMEOUT) as r:
            data = r.read(limit + 1)
    except (OSError, ValueError, http.client.HTTPException) as ex:      # the last: cut off partway
        raise UpdateError('GitHub could not be reached ({}).'.format(ex))
    if len(data) > limit:
        raise UpdateError('What GitHub sent is too big to be QuickStack.')
    return data


def look(back_to, get=fetch):
    """The releases on GitHub, newest first, at least as far back as version back_to."""
    found, want = [], number(back_to)
    for page in range(1, MAX_PAGES + 1):
        try:
            data = json.loads(get('{}?per_page={}&page={}'.format(API, PER_PAGE, page)).decode('utf-8'))
        except ValueError:
            raise UpdateError('GitHub\'s answer could not be read.')
        found += releases(data)
        if (not isinstance(data, list) or len(data) < PER_PAGE or want is None
                or any(number(r.version) <= want for r in found)):
            break
    return sorted(found, key=lambda r: number(r.version), reverse=True)


def on_disk(folder):
    """The version in the add-in folder, which isn't the one running until Reload is clicked. None if it can't be read."""
    try:
        m = re.search(r"__version__ = '([^']+)'", _read(os.path.join(folder, 'qs', '__init__.py')).decode('utf-8'))
    except (OSError, ValueError):
        return None
    return m.group(1) if m else None


def unpack(data, release):
    """{path in the add-in folder: bytes} of a release's zip, once it's the one GitHub lists."""
    if release.digest != 'sha256:' + hashlib.sha256(data).hexdigest():
        raise UpdateError('The download of {} is damaged or isn\'t the one GitHub lists.'.format(release.version))
    files = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                name = info.filename
                path = name[len(TOP):]
                if (not name.startswith(TOP) or '\\' in name or ':' in name
                        or any(p in ('', '.', '..', '.git') for p in path.split('/'))):
                    raise UpdateError('The download of {} has a file outside QuickStack: {}'.format(release.version, name))
                files[path] = z.read(info)
    except (zipfile.BadZipFile, RuntimeError, EOFError) as ex:
        raise UpdateError('The download of {} could not be opened ({}).'.format(release.version, ex))
    missing = [p for p in MUST_HAVE if p not in files]
    if missing or "'{}'".format(release.version).encode() not in files['qs/__init__.py']:
        raise UpdateError('The download of {} isn\'t a complete QuickStack.'.format(release.version))
    return files


def _read(path):
    with open(path, 'rb') as f:
        return f.read()


def changed(folder, files):
    """The files of a release that were changed in the folder. A missing one isn't: the update puts it back."""
    out = []
    for path, data in sorted(files.items()):
        at = os.path.join(folder, *path.split('/'))
        if os.path.exists(at) and _read(at) != data:
            out.append(path)
    return out


def _same_name(path, others):
    """Is it one of the others but for upper and lower case? On Windows and most Macs that's the same file."""
    return path.lower() in {p.lower() for p in others}


def in_the_way(folder, old, new):
    """Files someone added to the folder that the new release has too, with something else in them."""
    return changed(folder, {p: data for p, data in new.items() if not _same_name(p, old)})


def refusal(folder, current, found):
    """Why this copy can't be updated here, or None. Before anything is downloaded."""
    if os.path.exists(os.path.join(folder, '.git')):
        return 'This is a working copy with its own changes (it has a .git folder), so nothing is installed over it.'
    if not any(r.version == current for r in found):
        return 'This copy isn\'t one of the releases on GitHub, so it may have its own changes and nothing is installed over it.'
    return None


def backup(folder, paths, to):
    """Zip the files that are about to be changed or taken out."""
    os.makedirs(os.path.dirname(to), exist_ok=True)
    with zipfile.ZipFile(to + '.tmp', 'w', zipfile.ZIP_DEFLATED) as z:
        for path in sorted(paths):
            at = os.path.join(folder, *path.split('/'))
            if os.path.exists(at):
                z.write(at, TOP + path)
    os.replace(to + '.tmp', to)


def _put(folder, path, data):
    at = os.path.join(folder, *path.split('/'))
    os.makedirs(os.path.dirname(at), exist_ok=True)
    try:
        with open(at + '.new', 'wb') as f:
            f.write(data)
        os.replace(at + '.new', at)
    except OSError:
        try:
            os.remove(at + '.new')
        except OSError:
            pass
        raise


def install(folder, old, new, save_to):
    """Put release files `new` over `old` in the folder. If any of it fails, everything is put back."""
    added = [p for p in new if not _same_name(p, old)]
    try:
        backup(folder, list(old) + added, save_to)
    except OSError as ex:
        raise UpdateError('The version you have could not be backed up ({}), so nothing was changed.'.format(ex))
    did = []                                # [(path, what it was)], only what was really changed
    try:
        # Out first, then in: a file renamed only from upper to lower case is one and the same file to Windows.
        for path in sorted(set(old) - set(new)) + sorted(new):
            at = os.path.join(folder, *path.split('/'))
            was = _read(at) if os.path.exists(at) else None
            if path in new:
                _put(folder, path, new[path])
            elif was is not None:
                os.remove(at)
            did.append((path, was))
    except OSError as ex:
        left = []
        for path, was in reversed(did):
            at = os.path.join(folder, *path.split('/'))
            try:
                if was is not None:
                    _put(folder, path, was)
                elif os.path.exists(at):
                    os.remove(at)
            except OSError:
                left.append(path)
        if left:
            raise UpdateError('The update failed ({}) and {} file(s) could not be put back. Unzip this over the QuickStack '
                              'folder to get the version you had:\n{}'.format(ex, len(left), save_to))
        raise UpdateError('The update failed ({}). The version you had was put back.'.format(ex))


def update(folder, current, found, backups, get=fetch):
    """Install the newest of `found` over version `current`. Returns where the old version is saved."""
    why = refusal(folder, current, found)
    if why:
        raise UpdateError(why)
    have, newest = next(r for r in found if r.version == current), found[0]
    old, new = unpack(get(have.url), have), unpack(get(newest.url), newest)
    own = changed(folder, old) + in_the_way(folder, old, new)
    if own:
        raise UpdateError('This copy has its own changes, so nothing was installed over it. Changed or added: {}{}'.format(
            ', '.join(own[:5]), ' and {} more'.format(len(own) - 5) if len(own) > 5 else ''))
    save_to = os.path.join(backups, 'QuickStack-{}.zip'.format(current))
    install(folder, old, new, save_to)
    return save_to
