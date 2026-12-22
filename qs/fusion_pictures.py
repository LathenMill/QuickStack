"""Stack pictures in Fusion: take one from the 3D view, show one in a dialog. The file names and
folder are pictures.py's."""

import math
import os

import adsk.core
import adsk.fusion

from . import pictures as pic
from . import trail

# Looking from the front-right, a little above: the corner Fusion's Home view shows (front = -Y).
VIEW_DIR = (1.0, -1.0, 0.8)


def _placeholder():
    """Any PNG that exists: an image input can't be made without one. It's hidden until a picture
    is shown."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, 'resources', 'stack', '32x32.png')


def add_input(inputs, input_id):
    """A hidden picture spot, added where the next input would go (right under the stack list)."""
    img = inputs.addImageCommandInput(input_id, ' ', _placeholder())
    if img is None:
        return None
    img.isVisible = False
    return img


def show(inp, path, box):
    """Point a picture spot at path, as large as fits in box (width, height in dialog points);
    hidden when there's no picture (or no file). A picture saved before pictures were cropped is
    cropped now, once."""
    if inp is None:
        return
    ok = bool(path) and os.path.isfile(path)
    try:
        if ok:
            if inp.imageFile != path:
                try:
                    pic.crop_to_content(path)
                except OSError:
                    pass
                inp.imageFile = path
            inp.scaleFactor = pic.display_scale(pic.png_size(path), box)
        inp.isVisible = ok
    except Exception:
        inp.isVisible = False


def _box(design):
    """Min and max corners of everything visible in the root (world space), or None."""
    root = design.rootComponent
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    boxes = []
    for occ in root.occurrences:
        try:
            if occ.isLightBulbOn:
                boxes.append(occ.boundingBox)
        except Exception:
            pass
    for b in root.bRepBodies:
        try:
            if b.isVisible:
                boxes.append(b.boundingBox)
        except Exception:
            pass
    for bb in boxes:
        if bb is None:
            continue
        for k, v in enumerate(bb.minPoint.asArray()):
            lo[k] = min(lo[k], v)
        for k, v in enumerate(bb.maxPoint.asArray()):
            hi[k] = max(hi[k], v)
    return (lo, hi) if lo[0] < math.inf else None


def corner_view(design, viewport=None):
    """Turn the view to the front-right corner, Z up, and fit everything in."""
    vp = viewport or adsk.core.Application.get().activeViewport
    cam = vp.camera
    box = _box(design)
    c = [(a + b) / 2.0 for a, b in zip(*box)] if box else [0.0, 0.0, 0.0]
    size = max([b - a for a, b in zip(*box)] + [1.0]) if box else 10.0
    n = math.sqrt(sum(d * d for d in VIEW_DIR))
    eye = [c[k] + VIEW_DIR[k] / n * size * 3.0 for k in range(3)]
    cam.target = adsk.core.Point3D.create(*c)
    cam.eye = adsk.core.Point3D.create(*eye)
    cam.upVector = adsk.core.Vector3D.create(0, 0, 1)
    cam.isSmoothTransition = False
    cam.isFitView = True
    vp.camera = cam
    vp.refresh()
    adsk.doEvents()
    _room_for_picture(vp)


def _room_for_picture(vp, margin=1.06):
    """Fit works to the window's shape; the picture is wider than most windows, so it would cut off
    the top and bottom. Step back until it fits the picture's shape too, with a small margin."""
    try:
        window = float(vp.width) / float(vp.height)
    except Exception:
        return
    s = max(1.0, (float(pic.WIDTH) / pic.HEIGHT) / window) * margin
    cam = vp.camera
    cam.isSmoothTransition = False
    if cam.cameraType == adsk.core.CameraTypes.OrthographicCameraType:
        ok, w, h = cam.getExtents()
        if not ok:
            return
        cam.setExtents(w * s, h * s)
    else:
        t, e = cam.target, cam.eye
        cam.eye = adsk.core.Point3D.create(*[t.asArray()[k] + (e.asArray()[k] - t.asArray()[k]) * s
                                             for k in range(3)])
    vp.camera = cam
    vp.refresh()
    adsk.doEvents()


def take(lib, stack, viewport=None):
    """Save what the view shows now as this stack's picture. Returns its path. Raises RuntimeError
    when Fusion couldn't save it."""
    vp = viewport or adsk.core.Application.get().activeViewport
    if vp is None:
        raise RuntimeError('There is no 3D view to take a picture of. Open a design first.')
    path = pic.new_path(lib.path, stack)
    trail.step('picture: saving ' + path)
    ok = False
    try:
        opts = adsk.core.SaveImageFileOptions.create(path)
        opts.width, opts.height = pic.WIDTH, pic.HEIGHT
        opts.isBackgroundTransparent = True
        opts.isAntiAliased = True
        ok = vp.saveAsImageFileWithOptions(opts)
    except Exception:
        ok = False
    if not ok or not os.path.isfile(path):
        ok = vp.saveAsImageFile(path, pic.WIDTH, pic.HEIGHT)
    if not ok or not os.path.isfile(path):
        raise RuntimeError('Fusion could not save the picture to\n' + path)
    try:
        pic.crop_to_content(path)            # just the stack, no empty border
    except Exception as ex:
        trail.step('picture: not cropped ({})'.format(ex))
    tidy(lib)
    return path


def tidy(lib):
    """Delete pictures of deleted stacks and old setups. Never fails. The library is read again
    from disk first: a dialog's copy can be out of date when the library is shared, and pruning by
    it deleted pictures another computer had just taken. Skipped when the file reads back with no
    stacks but the dialog has some (a sync client in the middle of replacing it)."""
    try:
        from .library import Library
        stacks = Library(lib.path).stacks
        if lib.stacks and not stacks:
            return
        pic.prune(lib.path, stacks)
    except Exception:
        pass
