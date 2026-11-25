"""QuickStack: rig FM_ joint origins on a workholding file.

Run it from Utilities > Add-Ins > Scripts with the library file open. It measures the
design, recognises which file it is (RockLock base, Makro-Grip 125 vise, or one Makro-Grip
jaw), and creates the joint origins at the coordinates taken from your STEP exports.
Nothing is created if the geometry doesn't match; it tells you what it measured instead.
Safe to re-run: existing joint origins with the same names are replaced.
"""

import traceback

import adsk.core
import adsk.fusion

TOL_MM = 1.5   # Fusion body bounding boxes can be a little loose on curved faces

UP_Y = (0, 1, 0)
UP_Z = (0, 0, 1)
X_POS = (1, 0, 0)
Y_POS = (0, 1, 0)
Y_NEG = (0, -1, 0)
X_NEG = (-1, 0, 0)
Z_POS = (0, 0, 1)
Z_NEG = (0, 0, -1)

# name: (point mm, z direction, x direction)
PRESETS = [
    {
        'label': 'RockLock 96 base D_RL96A-4816 (Y-up file)',
        'bbox': ((-200, 0, -100), (200, 100, 100)),
        'origins': {
            'FM_PlateMount':   ((0, 0, 0), UP_Y, X_POS),
            'FM_WCS':          ((0, 100, 0), UP_Y, X_POS),
            'FM_ZP_Left_96':   ((-96, 100, 0), UP_Y, X_POS),
            'FM_ZP_Center_96': ((0, 100, 0), UP_Y, X_POS),
            'FM_ZP_Right_96':  ((96, 100, 0), UP_Y, X_POS),
        },
    },
    {
        'label': 'Lang Makro-Grip 125 vise 48205-125 (Z-up file)',
        'bbox': ((-62.5, -109, -22), (62.5, 105, 57)),
        'origins': {
            'FM_ZP_96':      ((0, 0, 0), UP_Z, X_POS),
            'FM_Center':     ((0, 0, 57), UP_Z, X_POS),
            'FM_JawSeat_A1': ((0, 24, 24.01), UP_Z, Y_NEG),
            'FM_JawSeat_A2': ((0, -24, 24.01), UP_Z, Y_POS),
        },
    },
    {
        'label': 'Makro-Grip jaw 48125-2520, +Y side (Z-up file)',
        'bbox': ((-62.5, 0, 24.01), (62.5, 47, 89.01)),
        'origins': {
            'FM_Bolt': ((0, 24, 24.01), UP_Z, Y_NEG),
            'FM_Grip': ((0, 3, 86.01), UP_Z, Y_NEG),
        },
    },
    {
        'label': 'Makro-Grip jaw 48125-2520, -Y side (Z-up file)',
        'bbox': ((-62.5, -47, 24.01), (62.5, 0, 89.01)),
        'origins': {
            'FM_Bolt': ((0, -24, 24.01), UP_Z, Y_POS),
            'FM_Grip': ((0, -3, 86.01), UP_Z, Y_POS),
        },
    },
    # 5th Axis V562X (Y-up SolidWorks file). Vise file = body, screw and centre parts only:
    # both V562X-2 master jaws, both V562X-5 top jaws, their bolts and pins deleted.
    {
        'label': '5th Axis V562X vise (Y-up file)',
        'bbox': ((-76.2, 0.635, -62.865), (76.2, 41.91, 62.865)),
        'origins': {
            'FM_ZP_96':      ((0, 0.635, 0), UP_Y, X_POS),
            'FM_Center':     ((0, 41.91, 0), UP_Y, X_POS),
            'FM_JawSeat_A1': ((53.7, 41.91, 0), UP_Y, X_NEG),
            'FM_JawSeat_A2': ((-53.7, 41.91, 0), UP_Y, X_POS),
            # Jaws reversed = top jaw turned 180 deg on the same pin and holes, so the R seats are
            # the A seats; the jaw's FM_GripRev does the rest.
            'FM_JawSeat_R1': ((53.7, 41.91, 0), UP_Y, X_NEG),
            'FM_JawSeat_R2': ((-53.7, 41.91, 0), UP_Y, X_POS),
        },
    },
    # 5th Axis V510X (Y-up, off-origin SolidWorks file). Vise file = D_V510X-1 body only.
    {
        'label': '5th Axis V510X vise (Y-up file)',
        'bbox': ((-16.068, 61.759, 41.998), (109.662, 103.034, 300.316)),
        'origins': {
            'FM_ZP_96':      ((46.8, 61.759, 171.157), UP_Y, Z_POS),
            'FM_Center':     ((46.8, 103.034, 171.157), UP_Y, Z_POS),
            'FM_JawSeat_A1': ((46.8, 103.034, 275.651), UP_Y, Z_NEG),
            'FM_JawSeat_A2': ((46.8, 103.034, 66.663), UP_Y, Z_POS),
            'FM_JawSeat_R1': ((46.8, 103.034, 275.651), UP_Y, Z_NEG),
            'FM_JawSeat_R2': ((46.8, 103.034, 66.663), UP_Y, Z_POS),
        },
    },
    # V5 dovetail jaw unit from the V562X file: V562X-2 master jaw + V562X-5 top jaw (+ bolts/pin).
    # FM_Grip: where the 45 deg undercut meets the jaw top (the dovetail shoulder line).
    {
        'label': '5th Axis V5 dovetail jaw, +X side (V562X file)',
        'bbox': ((28.2, 14.592, -62.865), (76.2, 74.274, 62.865)),
        'origins': {
            'FM_Bolt': ((53.7, 41.91, 0), UP_Y, X_NEG),
            'FM_Grip': ((31.188, 74.274, 0), UP_Y, X_NEG),
            # Second dovetail on the other side of the rib (used with the jaw turned around).
            'FM_GripRev': ((52.212, 74.274, 0), UP_Y, X_POS),
        },
    },
    {
        'label': '5th Axis V5 dovetail jaw, -X side (V562X file)',
        'bbox': ((-76.2, 14.592, -62.865), (-28.2, 74.274, 62.865)),
        'origins': {
            'FM_Bolt': ((-53.7, 41.91, 0), UP_Y, X_POS),
            'FM_Grip': ((-31.188, 74.274, 0), UP_Y, X_POS),
            'FM_GripRev': ((-52.212, 74.274, 0), UP_Y, X_NEG),
        },
    },
    # Top jaw only (V562X-5, no master jaw). Same FM_Bolt / FM_Grip as the jaw unit, so it seats
    # on the same vise seats; only the master jaw isn't drawn.
    {
        'label': '5th Axis V5 dovetail top jaw only, +X side (V562X file)',
        'bbox': ((28.2, 42.024, -62.865), (76.2, 74.274, 62.865)),
        'origins': {
            'FM_Bolt': ((53.7, 41.91, 0), UP_Y, X_NEG),
            'FM_Grip': ((31.188, 74.274, 0), UP_Y, X_NEG),
            # Second dovetail on the other side of the rib (used with the jaw turned around).
            'FM_GripRev': ((52.212, 74.274, 0), UP_Y, X_POS),
        },
    },
    {
        'label': '5th Axis V5 dovetail top jaw only, -X side (V562X file)',
        'bbox': ((-76.2, 42.024, -62.865), (-28.2, 74.274, 62.865)),
        'origins': {
            'FM_Bolt': ((-53.7, 41.91, 0), UP_Y, X_POS),
            'FM_Grip': ((-31.188, 74.274, 0), UP_Y, X_POS),
            'FM_GripRev': ((-52.212, 74.274, 0), UP_Y, X_NEG),
        },
    },
    # Pallet assembly (Z-up): 370 clamp plate, 350 pallet, Schunk PKL 160, and a
    # RockLock RL96A-3613 on top (338 long, same 4 x 2 receiver grid as the RL96A-4816).
    {
        'label': 'Schunk PKL 160 pallet + RockLock RL96A-3613 (Z-up file)',
        'bbox': ((-244.491, -185.0, -0.4), (185.0, 185.0, 138.906)),
        'origins': {
            'FM_PlateMount':   ((0, 0, -0.4), UP_Z, X_POS),
            'FM_WCS':          ((0, 0, 138.906), UP_Z, X_POS),
            'FM_ZP_Left_96':   ((-96, 0, 138.906), UP_Z, X_POS),
            'FM_ZP_Center_96': ((0, 0, 138.906), UP_Z, X_POS),
            'FM_ZP_Right_96':  ((96, 0, 138.906), UP_Z, X_POS),
        },
    },
    # 5th Axis V510X-NJ ("no jaws" website model, Y-up, centred like the V562X). Seats sit where
    # the V5 top jaw bolts to its master jaw: 17.5 mm in from the master's inner face (as on the
    # V562X), i.e. X +/-104.5. Works with or without the V562X-2 master jaws left in the file.
    {
        'label': '5th Axis V510X-NJ vise, with master jaws (Y-up file)',
        'bbox': ((-129.159, 0.635, -62.865), (129.159, 45.024, 62.865)),
        'origins': {
            'FM_ZP_96':      ((0, 0.635, 0), UP_Y, X_POS),
            'FM_Center':     ((0, 41.91, 0), UP_Y, X_POS),
            'FM_JawSeat_A1': ((104.5, 41.91, 0), UP_Y, X_NEG),
            'FM_JawSeat_A2': ((-104.5, 41.91, 0), UP_Y, X_POS),
            'FM_JawSeat_R1': ((104.5, 41.91, 0), UP_Y, X_NEG),
            'FM_JawSeat_R2': ((-104.5, 41.91, 0), UP_Y, X_POS),
        },
    },
    {
        'label': '5th Axis V510X-NJ vise, master jaws deleted (Y-up file)',
        'bbox': ((-129.159, 0.635, -62.865), (129.159, 41.91, 62.865)),
        'origins': {
            'FM_ZP_96':      ((0, 0.635, 0), UP_Y, X_POS),
            'FM_Center':     ((0, 41.91, 0), UP_Y, X_POS),
            'FM_JawSeat_A1': ((104.5, 41.91, 0), UP_Y, X_NEG),
            'FM_JawSeat_A2': ((-104.5, 41.91, 0), UP_Y, X_POS),
            'FM_JawSeat_R1': ((104.5, 41.91, 0), UP_Y, X_NEG),
            'FM_JawSeat_R2': ((-104.5, 41.91, 0), UP_Y, X_POS),
        },
    },
]

SKETCH_NAME = 'QS rig points'


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _vec(v):
    return (v.x, v.y, v.z)


def _measure(root):
    """World bounding box (mm) of every visible solid body in the design."""
    lo, hi = [1e9] * 3, [-1e9] * 3
    bodies = list(root.bRepBodies)
    for occ in root.allOccurrences:
        bodies.extend(occ.bRepBodies)
    found = False
    for b in bodies:
        if not b.isSolid or not b.isVisible:
            continue
        bb = b.boundingBox
        found = True
        for i, (mn, mx) in enumerate(zip(_vec(bb.minPoint), _vec(bb.maxPoint))):
            lo[i] = min(lo[i], mn * 10.0)
            hi[i] = max(hi[i], mx * 10.0)
    return (tuple(lo), tuple(hi)) if found else None


def _matches(measured, expected):
    return all(abs(m - e) <= TOL_MM
               for pair in zip(measured, expected) for m, e in zip(*pair))


def _axis_entity(root, v):
    i = max(range(3), key=lambda k: abs(v[k]))
    return (root.xConstructionAxis, root.yConstructionAxis, root.zConstructionAxis)[i]


def _rig_sketch(root):
    for sk in root.sketches:
        if sk.name == SKETCH_NAME:
            return sk
    sk = root.sketches.add(root.xYConstructionPlane)
    sk.name = SKETCH_NAME
    return sk


def _remove_existing(root, name):
    for jo in list(root.jointOrigins):
        if jo.name == name:
            jo.deleteMe()


def _final_axes(jo):
    """(x, z, source) of a joint origin AFTER flip/angle, or None if Fusion won't say.

    jo.geometry is the reference the origin was built from, before flip and angle, so it
    can't be used to check orientation."""
    try:
        t = jo.transform
        x = (t.getCell(0, 0), t.getCell(1, 0), t.getCell(2, 0))
        z = (t.getCell(0, 2), t.getCell(1, 2), t.getCell(2, 2))
        return x, z, 'transform'
    except Exception:
        pass
    try:
        return _vec(jo.primaryAxisVector), _vec(jo.thirdAxisVector), 'axis vectors'
    except Exception:
        return None


def _add(root, sp, want_z, want_x, flip, ang):
    geo = adsk.fusion.JointGeometry.createByPoint(sp)
    inp = root.jointOrigins.createInput(geo)
    try:
        inp.zAxisEntity = _axis_entity(root, want_z)
        inp.xAxisEntity = _axis_entity(root, want_x)
    except Exception:
        pass
    inp.isFlipped = flip
    inp.angle = adsk.core.ValueInput.createByString('{} deg'.format(ang))
    return root.jointOrigins.add(inp)


def _ok(axes, want_z, want_x):
    x, z, _ = axes
    return _dot(z, want_z) > 0.999 and _dot(x, want_x) > 0.999


def _create(root, sketch, name, pt_mm, want_z, want_x):
    """Create a joint origin at pt_mm with the wanted Z and X directions.

    Returns (error or None, note or None)."""
    p = adsk.core.Point3D.create(pt_mm[0] / 10.0, pt_mm[1] / 10.0, pt_mm[2] / 10.0)
    sp = sketch.sketchPoints.add(sketch.modelToSketchSpace(p))

    # 1. Reference frame (before flip/angle).
    # The real transform includes the X/Z axis entities; jo.geometry does not.
    probe = _add(root, sp, want_z, want_x, False, 0)
    real = _final_axes(probe)
    if real is not None:
        bx, bz = real[0], real[1]
        by = (bz[1] * bx[2] - bz[2] * bx[1], bz[2] * bx[0] - bz[0] * bx[2],
              bz[0] * bx[1] - bz[1] * bx[0])
    else:
        g = probe.geometry
        bx, by, bz = _vec(g.primaryAxisVector), _vec(g.secondaryAxisVector), _vec(g.thirdAxisVector)
    if real is not None and _ok(real, want_z, want_x):
        probe.name = name          # already right at flip=False, angle=0
        return None, None
    probe.deleteMe()

    # 2. Flip if the reference Z points the wrong way (flip turns Z and Y over, keeps X).
    flip = _dot(bz, want_z) < 0
    if flip:
        by = (-by[0], -by[1], -by[2])
    if abs(abs(_dot(bz, want_z)) - 1.0) > 1e-3:
        return '{}: reference Z {} is not along the wanted Z {}.'.format(
            name, tuple(round(c, 3) for c in bz), want_z), None

    # 3. Angle about Z that turns the reference X onto the wanted X.
    import math
    ang = round(math.degrees(math.atan2(_dot(want_x, by), _dot(want_x, bx)))) % 360
    tried = []
    for a in (ang, (-ang) % 360):
        jo = _add(root, sp, want_z, want_x, flip, a)
        axes = _final_axes(jo)
        if axes is None:
            jo.name = name
            return None, '{}: flip={} angle={} computed; Fusion gave no read-back, check its triad.'.format(
                name, flip, a)
        if _ok(axes, want_z, want_x):
            jo.name = name
            return None, None
        tried.append('flip={} angle={} gave X={} Z={} ({})'.format(
            flip, a, tuple(round(c, 3) for c in axes[0]), tuple(round(c, 3) for c in axes[1]),
            axes[2]))
        jo.deleteMe()
        if a == (-ang) % 360:
            break
    return '{}: reference X={} Y={} Z={}\n  '.format(
        name, tuple(round(c, 3) for c in bx), tuple(round(c, 3) for c in by),
        tuple(round(c, 3) for c in bz)) + '\n  '.join(tried), None


def run(context):
    app = adsk.core.Application.get()
    ui = app.userInterface
    try:
        design = adsk.fusion.Design.cast(app.activeProduct)
        if not design:
            ui.messageBox('Open the workholding design (Design workspace) first.')
            return
        root = design.rootComponent
        measured = _measure(root)
        if measured is None:
            ui.messageBox('No visible solid bodies found in this design.')
            return
        preset = next((p for p in PRESETS if _matches(measured, p['bbox'])), None)
        if preset is None:
            lo, hi = measured
            ui.messageBox(
                'This design does not match any file the script knows, so nothing was changed.\n\n'
                'Measured bounding box (mm):\n  min {}\n  max {}\n\n'
                'Send these numbers to Claude.'.format(
                    tuple(round(v, 3) for v in lo), tuple(round(v, 3) for v in hi)),
                'QuickStack Rig')
            return
        if ui.messageBox('Recognised: {}\n\nCreate {} joint origins?\n  {}'.format(
                preset['label'], len(preset['origins']), '\n  '.join(preset['origins'])),
                'QuickStack Rig', adsk.core.MessageBoxButtonTypes.OKCancelButtonType) \
                != adsk.core.DialogResults.DialogOK:
            return

        sketch = _rig_sketch(root)
        errors, notes = [], []
        for name, (pt, z, x) in preset['origins'].items():
            _remove_existing(root, name)
            err, note = _create(root, sketch, name, pt, z, x)
            if err:
                errors.append(err)
            if note:
                notes.append(note)
        sketch.isVisible = False

        if errors:
            ui.messageBox('Some joint origins could not be oriented. Send this to Claude:\n\n'
                          + '\n\n'.join(errors), 'QuickStack Rig')
        else:
            ui.messageBox('Done: {} joint origins created. Check the triads (Z up, X as '
                          'expected), then save.{}'.format(
                              len(preset['origins']),
                              ('\n\nNot verified by Fusion:\n' + '\n'.join(notes)) if notes else ''),
                          'QuickStack Rig')
    except Exception:
        ui.messageBox('Failed:\n{}'.format(traceback.format_exc()), 'QuickStack Rig')
