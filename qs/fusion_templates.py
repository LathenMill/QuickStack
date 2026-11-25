"""Toolpath templates from Fusion's Manufacture template library, picked per setup in New Job.

Choices are stored on the job (design attribute 'templates': {setup key: template URL}) and
applied when Orient / Soft Jaws first create that setup. Existing setups are never touched."""

import json

import adsk.core
import adsk.cam

from . import trail

ATTR = 'QuickStack'
NONE = '(none)'
# setup key -> (label in New Job, setup name)
SETUPS = (('prep', 'Prep (dovetail)', 'Prep'), ('op1', 'Op 1', 'Op 1'),
          ('softjaw', 'OP2 Softjaws', 'OP2 Softjaws'), ('op2', 'Op 2', 'Op 2'))
SOFTJAW_SETUP = 'OP2 Softjaws'


def _library():
    return adsk.cam.CAMManager.get().libraryManager.templateLibrary


def _walk(lib, url, prefix, out, depth=0):
    try:
        for t_url in lib.childAssetURLs(url) or []:
            try:
                t = lib.templateAtURL(t_url)
                name = t.name if t is not None else t_url.leafName
            except Exception:
                name = t_url.leafName
            out.append(('{}{}'.format(prefix, name), t_url.toString()))
    except Exception:
        pass
    if depth > 4:
        return
    try:
        for f_url in lib.childFolderURLs(url) or []:
            _walk(lib, f_url, '{}{} / '.format(prefix, f_url.leafName), out, depth + 1)
    except Exception:
        pass


def list_templates():
    """[(label, url string)] for every template in the local and cloud template libraries."""
    out = []
    try:
        lib = _library()
    except Exception as ex:
        trail.step('templates: library not available ({})'.format(ex))
        return out
    locs = [('Local', 'LocalLibraryLocation'), ('Cloud', 'CloudLibraryLocation')]
    for label, attr in locs:
        loc = getattr(adsk.cam.LibraryLocations, attr, None)
        if loc is None:
            continue
        try:
            root = lib.urlByLocation(loc)
        except Exception:
            continue
        _walk(lib, root, label + ' / ', out)
    seen, uniq = set(), []
    for lab, url in out:
        if url not in seen:
            seen.add(url)
            uniq.append((lab, url))
    return uniq


def job_choices(design):
    """{setup key: template url} saved on the job by New Job."""
    try:
        return json.loads(design.attributes.itemByName(ATTR, 'templates').value)
    except Exception:
        return {}


def save_job_choices(design, choices):
    design.attributes.add(ATTR, 'templates', json.dumps(choices))


def template_at(url):
    if not url:
        return None
    try:
        return _library().templateAtURL(adsk.core.URL.create(url))
    except Exception:
        return None


def apply(cam, setup, url, generate, notes, label=None):
    """Apply the template at `url` to a (new) setup; generate its toolpaths if asked.
    Returns the operations made."""
    if not url:
        return []
    label = label or setup.name
    tpl = template_at(url)
    if tpl is None:
        notes.append('{}: template not found in your template library ({}).'.format(label, url))
        return []
    trail.step('templates: applying {} to {}'.format(tpl.name, setup.name))
    try:
        inp = adsk.cam.CreateFromCAMTemplateInput.create()
        inp.camTemplate = tpl
        made = setup.createFromCAMTemplate2(inp)
    except Exception as ex:
        notes.append('{}: template "{}" not applied: {}'.format(label, tpl.name, ex))
        return []
    ops = [adsk.cam.Operation.cast(x) for x in made]
    ops = [o for o in ops if o is not None]
    if generate and ops:
        try:
            coll = adsk.core.ObjectCollection.create()
            for op in ops:
                coll.add(op)
            trail.step('templates: generating {} toolpath(s) in {}'.format(len(ops), setup.name))
            cam.generateToolpath(coll)
        except Exception as ex:
            notes.append('{}: toolpaths not generated: {}'.format(label, ex))
    return ops
