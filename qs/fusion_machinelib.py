"""Fusion's machine library: list the shop's machines and fetch one by its URL."""

import adsk.core
import adsk.cam

LOCATIONS = (('Local', 'LocalLibraryLocation'), ('Cloud', 'CloudLibraryLocation'),
             ('Hub', 'HubLibraryLocation'))


def _library():
    return adsk.cam.CAMManager.get().libraryManager.machineLibrary


def list_machines():
    """[(label, url string)] for every machine in the Local, Cloud and Hub libraries."""
    lib = _library()
    out = []
    for where, attr in LOCATIONS:
        loc = getattr(adsk.cam.LibraryLocations, attr, None)
        if loc is None:
            continue
        try:
            root = lib.urlByLocation(loc)
        except Exception:
            continue
        _collect(lib, root, 4, out, where)
    # childAssetURLs() of a library root already includes the assets inside its folders, and
    # _collect() then walks into those folders too, so each machine arrives more than once.
    seen, unique = set(), []
    for label, url in out:
        if url not in seen:
            seen.add(url)
            unique.append((label, url))
    unique.sort(key=lambda x: x[0].lower())
    return unique


def _collect(lib, url, depth, out, where):
    try:
        assets = lib.childAssetURLs(url) or []
    except Exception:
        assets = []
    for aurl in assets:
        try:
            m = lib.machineAtURL(aurl)
        except Exception:
            m = None
        if m is None:
            continue
        label = ' '.join(x for x in (m.vendor, m.model) if x) or (m.description or 'Machine')
        if m.description and m.description not in label:
            label += ' (' + m.description + ')'
        url = aurl.toString()
        # Same-named machines in different folders (cloud://KAD/ and cloud://HEB/) stay apart.
        folder = url.split('://', 1)[-1].split('/')[0] if '/' in url.split('://', 1)[-1] else ''
        out.append(('{}  [{}]'.format(label, where + '/' + folder if folder else where), url))
    if depth <= 0:
        return
    try:
        for sub in lib.childFolderURLs(url) or []:
            _collect(lib, sub, depth - 1, out, where)
    except Exception:
        pass


def machine_at(url_string):
    if not url_string:
        return None
    try:
        return _library().machineAtURL(adsk.core.URL.create(url_string))
    except Exception:
        return None


def label_for(url_string, machines=None):
    for label, url in machines or []:
        if url == url_string:
            return label
    m = machine_at(url_string)
    if m is None:
        return None
    return ' '.join(x for x in (m.vendor, m.model) if x) or m.description
