"""Toolpath templates from Fusion's Manufacture template library, picked per setup in New Job.

Choices are stored on the job (design attribute 'templates': {setup key: template URL}) and
applied when Orient / Soft Jaws first create that setup. Existing setups are never touched."""

import json
import os

import adsk.core
import adsk.cam

from . import trail

ATTR = 'QuickStack'
NONE = '(none)'
# setup key -> (label in New Job, setup name)
SETUPS = (('prep', 'Prep (dovetail)', 'Prep'), ('op1', 'OP 1', 'OP 1'),
          ('softjaw', 'OP2 Softjaws', 'OP2 Softjaws')) + tuple(
    ('op{}'.format(n), 'OP {}'.format(n), 'OP {}'.format(n)) for n in range(2, 7))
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


from .newfrom import PARENT  # noqa: E402  (saved choice: use the parent job's operations)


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


# ---------------------------------------------------------------- New From Job: captured operations

# seed id -> {slot: CAMTemplate}, for this session. Each one is also saved as a template file, so
# OP2 Softjaws (made later, by Soft Jaws) still gets it after Fusion restarts.
CAPTURED = {}


def _captured_dir(seed_id):
    return os.path.join(os.path.expanduser('~'), 'Documents', 'QuickStack', 'new-from-job', seed_id)


def capture(setup, seed_id, slot):
    """A template of every operation in `setup` (the parent's real operations, so tool and feed
    edits come over), kept in memory and saved to a file. Returns the operation count."""
    ops = [op for op in setup.allOperations]
    if not ops:
        return 0
    tpl = adsk.cam.CAMTemplate.createFromOperations(ops)
    CAPTURED.setdefault(seed_id, {})[slot] = tpl
    try:
        d = _captured_dir(seed_id)
        os.makedirs(d, exist_ok=True)
        tpl.save(os.path.join(d, slot + '.f3dhsm-template'))
    except Exception as ex:
        trail.step('templates: captured {} kept in memory only ({})'.format(slot, ex))
    return len(ops)


def _seed(design):
    try:
        return json.loads(design.attributes.itemByName(ATTR, 'seed').value)
    except Exception:
        return None


def captured_for(design, slot):
    """The parent's operations for this setup slot, if this job was made with New From Job."""
    seed = _seed(design)
    if not seed:
        return None, None
    tpl = CAPTURED.get(seed.get('id'), {}).get(slot)
    if tpl is None:
        path = os.path.join(_captured_dir(seed.get('id', '')), slot + '.f3dhsm-template')
        if os.path.exists(path):
            try:
                tpl = adsk.cam.CAMTemplate.createFromFile(path)
            except Exception as ex:
                trail.step('templates: could not reload captured {} ({})'.format(slot, ex))
    return tpl, seed


def apply_captured(setup, design, slot, notes):
    """Apply the parent's operations to a NEW setup (never generated). True when applied."""
    choice = job_choices(design).get(slot)
    if choice not in (None, PARENT):          # Orient picked a template, or None, for this setup
        return False
    tpl, seed = captured_for(design, slot)
    if tpl is None:
        return False
    from . import newfrom
    trail.step('templates: applying the parent job\'s operations to {}'.format(setup.name))
    try:
        inp = adsk.cam.CreateFromCAMTemplateInput.create()
        inp.camTemplate = tpl
        setup.createFromCAMTemplate2(inp)
    except Exception as ex:
        notes.append('{}: the parent job\'s operations were not applied: {}'.format(setup.name, ex))
        return False
    notes.append('Operations from {} added to {} (not generated): delete the ones this part doesn\'t '
                 'need, then right-click > Generate.'.format(seed.get('parent', 'the parent job'), setup.name))
    notes.extend(newfrom.repick_notes(seed, slot))
    return True
