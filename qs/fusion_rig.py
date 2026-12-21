"""Rig command: click through a workholding file and get its FM_ joint origins.

Replaces sending STEP files for RigFixture presets: the geometry comes from the user's picks.
"""

import os
import traceback

import adsk.core
import adsk.fusion

from . import names as nm
from . import rig as R
from .fusion_register import active_design

CMD_ID = 'QuickStack_Rig'
_handlers = []

KINDS = [(nm.PLATE, 'Zero-point plate'), (nm.ADAPTER, 'Adapter plate'), (nm.RISER, 'Riser'),
         (nm.VISE, 'Vise'), (nm.HARD_JAW, 'Jaw'),
         (nm.CARRIAGE, 'Sliding carrier'),
         (nm.FIXTURE, 'Fixture (one fixed spot)')]
NO_PATTERN = 'None (bolts down)'     # stud pattern choice for a vise / fixture with no zero-point studs
# Vise: where its jaws bolt on. Saved on the design so a re-rig opens on the same choice and
# Register can check the carrier and Both jaws move fit it.
ON_VISE, ON_CARRIER2, ON_CARRIERS = R.ON_VISE, R.ON_CARRIER2, R.ON_CARRIERS
JAWS_ON = [(ON_VISE, 'This vise (jaw mounts in this file)'),
           (ON_CARRIER2, 'Jaw 2 on a separate carrier (fixed jaw 1, Kurt-style)'),
           (ON_CARRIERS, 'Both jaws on separate carriers (self-centering)')]
JAWS_ON_ATTR = ('QuickStack', 'jaws_on')
LOC_FILTERS = ('PlanarFaces', 'CircularEdges', 'LinearEdges', 'Vertices', 'SketchPoints',
               'ConstructionPoints')

# id, label, prompt, kinds, min, max
PICKS = [
    ('mount', 'Mounting face (bottom)', 'Bottom face, or the locating bore/point it sits on',
     (nm.PLATE, nm.ADAPTER, nm.FIXTURE), 1, 1),
    ('wcs', 'Top face', 'Top face of the plate', (nm.PLATE, nm.ADAPTER), 1, 1),
    ('receivers', 'Receivers', 'Each receiver: its circular edge, top face or a point', (nm.PLATE, nm.RISER), 1, 10),
    ('spots', 'Mounting spots', 'Optional: where each thing bolts on (a point, circular edge or face). '
     'Empty = one spot at the middle of the top face', (nm.ADAPTER,), 0, 10),
    ('stud', 'Bottom center (studs)', 'The bottom face, or click each stud: their average is the pattern center',
     (nm.VISE, nm.RISER), 1, 8),
    ('center', 'Vise center (between jaws)', 'Top center of the vise (face, edge or point)', (nm.VISE,), 1, 1),
    ('seat1', 'Jaw 1 mount', 'Where jaw 1 mounts: a face/edge/point, or both jaw screw holes (averaged)',
     (nm.VISE,), 1, 4),
    ('seat2', 'Jaw 2 mount', 'Where jaw 2 mounts: a face/edge/point, or both jaw screw holes (averaged)',
     (nm.VISE,), 1, 4),
    ('travel', 'Jaw travel (edge)', 'Optional: a straight edge along the way the jaws move, if X along runs across the vise',
     (nm.VISE,), 0, 1),
    ('seat_face', 'Jaws sit on (face)', 'The flat face the jaws sit on (sets the jaw mounts\' height)',
     (nm.VISE,), 1, 1),
    ('bolt', 'Mounting point', 'Where it bolts on: the same spot as the jaw mount on the vise, e.g. both screw holes',
     (nm.HARD_JAW, nm.CARRIAGE), 1, 4),
    ('jaw_bottom', 'Bottom face', 'The jaw\'s flat bottom face, where it sits (sets the Mounting point\'s height)',
     (nm.HARD_JAW,), 1, 1),
    ('bolt_b', 'Mounting point, position B', 'Optional: the jaw\'s other mounting spot on the carrier, e.g. its other two screw holes',
     (nm.CARRIAGE,), 0, 4),
    ('car_top', 'Jaw sits on (face)', 'The carrier\'s top face the jaw sits on (sets the Mounting points\' height)',
     (nm.CARRIAGE,), 1, 1),
    ('jawface', 'Jaw face', 'The face the jaw bolts to (it faces the fixed jaw / the part)',
     (nm.CARRIAGE,), 1, 1),
    ('slide', 'Bottom face (slides on vise)', 'The carrier\'s bottom face that sits on the vise\'s slide surface',
     (nm.CARRIAGE,), 1, 1),
    ('ways', 'Slide surface', 'The top face the separate sliding carrier slides on', (nm.VISE,), 1, 1),
    ('grip', 'Clamping edge', 'Where the part sits: an edge/point, or for a dovetail the 45° face + jaw top face',
     (nm.HARD_JAW,), 1, 2),
    ('grip_rev', 'Clamping edge (jaw reversed)', 'Optional: the clamping edge on the other side when the jaw is turned around',
     (nm.HARD_JAW,), 0, 2),
    ('fstud', 'Studs (optional)', 'Optional: the bottom face or each stud, if it mounts on a plate',
     (nm.FIXTURE,), 0, 8),
]


# The face where the jaw and what it bolts to touch, per type: it sets every jaw mount's height,
# so the vise, carrier and jaw meet exactly however the screw holes or key edges were clicked.
REST_PICK = {nm.VISE: 'seat_face', nm.HARD_JAW: 'jaw_bottom', nm.CARRIAGE: 'car_top'}
# The mount picks whose height it sets. Mounts picked as faces already have their height, so the
# face is only required when one was picked with edges or points (a face can't go in two boxes).
REST_MOUNTS = {nm.VISE: ('seat1', 'seat2'), nm.HARD_JAW: ('bolt',), nm.CARRIAGE: ('bolt', 'bolt_b')}

# What each box is asking for, in plain words: shown as the numbered steps under the picks and
# as the hover description of each box. Keys are pick ids; (kind, id) overrides per type.
EXPLAIN = {
    'up': 'Click a flat face that points UP when this sits on the machine, usually the top face. '
          'It tells QuickStack which way is up.',
    'xdir': 'Click a straight edge that runs along machine X: the long way of the plate, or the '
            'direction the jaws move on a vise.',
    (nm.VISE, 'xdir'): 'Click a straight edge that will run along machine X when the vise sits on the '
                       'machine (stack rotation 0). On most setups that is the way the jaws move. If the '
                       'vise sits turned so the jaws move along machine Y, click an edge ACROSS the vise '
                       'instead. Re-rigging: click the same way as last time, or stacks that use this '
                       'vise turn 90\u00b0.',
    (nm.HARD_JAW, 'xdir'): 'Click a straight edge that runs along the jaw\'s length (across the vise, '
                           'parallel to the clamping face).',
    'pattern': 'The zero-point stud spacing this uses (96 or 52 mm).',
    'mount': 'Click the bottom face, or the bore / point it locates on. This is where it sits on the '
             'machine table (or on whatever it mounts to).',
    (nm.FIXTURE, 'mount'): 'Click where the bottom center of the stock (or part) sits on the fixture: '
                           'a face, edge or point. The stock is placed there.',
    'wcs': 'Click the top face of the plate. Its center becomes the plate\'s top-center point.',
    (nm.ADAPTER, 'up'): 'Optional: leave it empty and the Top face tells QuickStack which way is up.',
    (nm.ADAPTER, 'mount'): 'Click the bottom face where it sits on the machine pallet, or the locating '
                           'bore / spigot edge it sits on (better when the bottom face isn\'t symmetric).',
    'spots': 'Optional: leave it empty for ONE mounting spot at the middle of the top face (named '
             'Center), where a vise, fixture or zero-point plate bolts on. For more than one, click a '
             'point or circular edge at the middle of each spot on the top face; they are named '
             'Left / Center / Right along X.',
    (nm.VISE, 'pattern'): 'The zero-point stud spacing on its underside (96 or 52 mm), or None if it '
                          'only bolts down (onto an adapter plate or the table).',
    (nm.FIXTURE, 'pattern'): 'The zero-point stud spacing on its underside (96 or 52 mm), or None if it '
                             'only bolts down (onto an adapter plate or the table).',
    (nm.PLATE, 'up'): 'Optional for a plate: leave it empty and the Top face tells QuickStack which way is '
                      'up. (Fusion lets a face be clicked in one box only, so this saves hunting for '
                      'another upward face.)',
    (nm.PLATE, 'receivers'): 'Click every receiver hole at its top edge (the circle). Each group of 4 holes '
                             'on the pattern square becomes one receiver, named Left / Center / Right '
                             'along X. Leave it empty for ONE receiver at the center of the Top face '
                             '(named Center), e.g. a plate a vise bolts down on the middle of.',
    'receivers': 'Click every receiver hole at its top edge (the circle). Each group of 4 holes on '
                 'the pattern square becomes one receiver, named Left / Center / Right along X.',
    'stud': 'Click the bottom face, or click each stud where it meets the bottom. With studs, their '
            'average is the pattern center, so click all of them. This is also where it sits when it '
            'bolts onto an adapter plate.',
    'center': 'Click the top of the vise body in the middle, halfway between the jaws (a face, edge '
              'or point there). It marks the vise\'s center.',
    'seat1': 'Where JAW 1 bolts onto the vise: click both jaw screw holes (their average is used), or '
             'an edge or point in the middle of where the jaw mounts. On a Kurt-style vise, jaw 1 is '
             'the FIXED jaw. You\'ll click the same spot on the jaw file as its Mounting point. '
             'Self-centering vise with no jaw mounts: click the end of the lead screw on jaw 1\'s side '
             '(its circular edge).',
    'seat2': 'Where JAW 2 bolts onto the vise: same as Jaw 1 mount, on the other jaw carrier (or the '
             'other end of the lead screw on a self-centering vise).',
    'bolt': 'Where this bolts on: click both screw holes (averaged), or an edge or point in the '
            'middle of the mounting face. It must be the SAME spot you clicked as the jaw mount on '
            'the vise, seen from this side. Its height comes from the Bottom face below, so the holes '
            'or key edges can be clicked at any height.',
    (nm.CARRIAGE, 'bolt'): 'Jaw position A: where the jaw bolts on in its first position. Click both '
                           'screw holes (averaged), or an edge or point in the middle of that mount. It '
                           'must be the same spot as the Mounting point on the jaw file.',
    'bolt_b': 'Optional, for a carrier with a second place the jaw bolts on: click that mount the same '
              'way (both screw holes). Stacks can then pick jaw position B, and the carrier is placed '
              'so the jaw sits on those holes. Leave empty for a carrier with one jaw position.',
    'jawface': 'Click the face the jaw bolts against (the face that points toward the fixed jaw and '
               'the part).',
    'slide': 'Click the carrier\'s bottom face, the one that sits on the vise\'s slide surface.',
    'ways': 'Click the top face of the vise that the separate sliding carrier slides on.',
    'grip': 'Where the part sits in the jaw: click the step edge the part sits on (inside corner of '
            'the step). For a dovetail jaw, click the 45\u00b0 face AND the jaw top face.',
    'grip_rev': 'Optional, for jaws that can be turned around: the same as Clamping edge, on the '
                'other side of the jaw.',
    'seat_face': 'Click the flat face the jaws sit on (the jaw seat face where the jaw\'s bottom rests, '
                 'not the floor of a key slot). The jaw mounts are put at this height. Up can be left '
                 'empty: it is taken from this face.'
                 ' Not needed if the mounts were clicked as faces (they already have their height).',
    'jaw_bottom': 'Click the jaw\'s flat bottom face, the face that rests on the vise or carrier. Not the '
                  'bottom of a key or tenon: that sits in a slot and usually doesn\'t touch its floor. The '
                  'Mounting point is put at this height. Up can be left empty: it is taken from this face.'
                  ' Not needed if the mounts were clicked as faces (they already have their height).',
    'car_top': 'Click the carrier\'s top face, where the jaw\'s bottom face sits (not the floor of its key '
               'slot). Both Mounting points (A and B) are put at this height. Up can be left empty: it is '
               'taken from this face.'
               ' Not needed if the mounts were clicked as faces (they already have their height).',
    'jaws_on': 'Where the jaws bolt on. This vise: the jaw mounts are in this file (click them below). '
               'Jaw 2 on a separate carrier: Kurt-style, jaw 1 is fixed on this vise and jaw 2 bolts to a '
               'sliding carrier that is its own file. Both jaws on separate carriers: a self-centering vise '
               'whose two carriers are their own file; nothing on the carriers is clicked here, so they '
               'don\'t need to be inserted into this file.',
    'travel': 'Optional: leave it empty if the jaws move along X along. If X along runs ACROSS the '
              'vise (so the vise sits turned on the machine), click any straight edge that runs the way '
              'the jaws move. It is only used to tell which way that is.',
    'seat_face_carriers': 'Click the vise face level with the carriers\' tops, the height the jaws sit '
                          'at (on most vises its top face; it must be flat and level). The jaw mounts are '
                          'made on the vise\'s center line at this height, so nothing on the carriers is '
                          'clicked. Up can be left empty: it is taken from this face.',
    'fstud': 'Optional: if it mounts on a zero-point plate or bolts onto an adapter plate, click the '
             'bottom face or each stud (pattern None if it only bolts down).',
}


def _html(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _explain(kind, pid):
    return EXPLAIN.get((kind, pid)) or EXPLAIN.get(pid, '')


def _ui():
    return adsk.core.Application.get().userInterface


def _vec(p):
    return (p.x, p.y, p.z)


def _normal(face):
    ok, n = face.evaluator.getNormalAtPoint(face.pointOnFace)
    return _vec(n)


def _location(ent):
    """A point (cm, root coordinates) for a picked entity."""
    face = adsk.fusion.BRepFace.cast(ent)
    if face is not None:
        return _vec(face.centroid)
    edge = adsk.fusion.BRepEdge.cast(ent)
    if edge is not None:
        g = edge.geometry
        if hasattr(g, 'center'):
            return _vec(g.center)
        s, e = edge.startVertex.geometry, edge.endVertex.geometry
        return ((s.x + e.x) / 2, (s.y + e.y) / 2, (s.z + e.z) / 2)
    v = adsk.fusion.BRepVertex.cast(ent)
    if v is not None:
        return _vec(v.geometry)
    sp = adsk.fusion.SketchPoint.cast(ent)
    if sp is not None:
        return _vec(sp.worldGeometry)
    cp = adsk.fusion.ConstructionPoint.cast(ent)
    if cp is not None:
        return _vec(cp.geometry)
    raise R.RigError('Cannot get a location from that pick.')


def _center(ents):
    """Average location of several picks (e.g. each stud of a pattern = the pattern center)."""
    pts = [_location(e) for e in ents]
    return tuple(sum(p[k] for p in pts) / len(pts) for k in range(3))


def _grip_point(ents, up):
    """One pick = its location; two planar faces = the line where they meet (dovetail)."""
    if len(ents) == 1:
        return _location(ents[0])
    faces = [adsk.fusion.BRepFace.cast(e) for e in ents]
    if any(f is None for f in faces):
        raise R.RigError('For a dovetail grip pick two flat faces: the jaw top and the 45° face.')
    from . import orient as om
    a, b = faces
    na, nb = _normal(a), _normal(b)
    top, flank = (a, b) if abs(om.dot(na, up)) > abs(om.dot(nb, up)) else (b, a)
    return R.grip_from_faces((_vec(top.centroid), _normal(top)), (_vec(flank.centroid), _normal(flank)))


def _saved_jaws_on():
    """The Jaws mount on choice this file was last rigged with; for a file rigged before it existed,
    worked out from its joint origins (FM_Slide = jaw 2 on a carrier)."""
    try:
        design = active_design()
        attr = design.attributes.itemByName(*JAWS_ON_ATTR)
        if attr is not None and attr.value in dict(JAWS_ON):
            return attr.value
        if any(jo.name == nm.SLIDE for jo in design.rootComponent.jointOrigins):
            return ON_CARRIER2
    except Exception:
        pass
    return ON_VISE


class _Controller(object):
    def __init__(self, cmd):
        self.cmd = cmd
        self.inputs = cmd.commandInputs

    def build(self):
        i = self.inputs
        dd = i.addDropDownCommandInput('kind', 'Type', adsk.core.DropDownStyles.TextListDropDownStyle)
        for k, (key, label) in enumerate(KINDS):
            dd.listItems.add(label, key == nm.VISE)
        jo = i.addDropDownCommandInput('jaws_on', 'Jaws mount on', adsk.core.DropDownStyles.TextListDropDownStyle)
        cur = _saved_jaws_on()
        for key, label in JAWS_ON:
            jo.listItems.add(label, key == cur)
        up = i.addSelectionInput('up', 'Up', 'Click a flat face that points up (usually the top face)')
        up.addSelectionFilter('PlanarFaces')
        up.setSelectionLimits(1, 1)
        xs = i.addSelectionInput('xdir', 'X along', 'Click a straight edge along machine X')
        xs.addSelectionFilter('LinearEdges')
        xs.setSelectionLimits(1, 1)
        i.addDropDownCommandInput('pattern', 'Stud pattern', adsk.core.DropDownStyles.TextListDropDownStyle)
        for pid, label, prompt, kinds, lo, hi in PICKS:
            s = i.addSelectionInput(pid, label, prompt)
            for f in LOC_FILTERS:
                s.addSelectionFilter(f)
            s.setSelectionLimits(lo, hi)
        for pid in REST_PICK.values():
            s_ = i.itemById(pid)
            s_.clearSelectionFilter()
            s_.addSelectionFilter('PlanarFaces')
        tr = i.itemById('travel')
        tr.clearSelectionFilter()
        tr.addSelectionFilter('LinearEdges')
        i.addBoolValueInput('reversible', 'Jaws can be reversed (adds reversed jaw mounts)', True, '', False)
        i.addTextBoxCommandInput('help', 'What to click', '', 14, True)
        self.cmd.setDialogInitialSize(460, 760)
        self._show()

    def _kind(self):
        name = self.inputs.itemById('kind').selectedItem.name
        return next(k for k, label in KINDS if label == name)

    def _jaws_on(self):
        """The vise's Jaws mount on choice (ON_VISE for anything else)."""
        if self._kind() != nm.VISE:
            return ON_VISE
        name = self.inputs.itemById('jaws_on').selectedItem.name
        return next(k for k, label in JAWS_ON if label == name)

    def _show(self):
        kind, i = self._kind(), self.inputs
        for pid, label, prompt, kinds, lo, hi in PICKS:
            inp = i.itemById(pid)
            inp.isVisible = kind in kinds
            # Fusion enforces selection minimums even on hidden boxes, which would keep OK grey.
            inp.setSelectionLimits(lo if kind in kinds else 0, hi)
        # A plate's Top face can stand in for Up and for a single center receiver, since Fusion
        # won't let one face be picked in two boxes.
        i.itemById('up').setSelectionLimits(0 if kind in (nm.PLATE, nm.ADAPTER) or kind in REST_PICK else 1, 1)
        i.itemById('receivers').setSelectionLimits(1 if kind == nm.RISER else 0, 10)
        for pid in REST_PICK.values():
            i.itemById(pid).setSelectionLimits(0, 1)
        on = self._jaws_on()
        sep = on == ON_CARRIER2
        i.itemById('jaws_on').isVisible = kind == nm.VISE
        i.itemById('seat1').isVisible = kind == nm.VISE and on != ON_CARRIERS
        i.itemById('seat1').setSelectionLimits(1 if kind == nm.VISE and on != ON_CARRIERS else 0, 4)
        i.itemById('seat2').isVisible = kind == nm.VISE and on == ON_VISE
        i.itemById('seat2').setSelectionLimits(1 if kind == nm.VISE and on == ON_VISE else 0, 4)
        i.itemById('travel').isVisible = kind == nm.VISE and on == ON_CARRIERS
        i.itemById('ways').isVisible = sep
        i.itemById('ways').setSelectionLimits(1 if sep else 0, 1)
        pat = i.itemById('pattern')
        pat.isVisible = kind in (nm.PLATE, nm.RISER, nm.VISE, nm.FIXTURE)
        # Only something that can bolt down may have no stud pattern.
        want = ['96', '52'] + ([NO_PATTERN] if kind in (nm.VISE, nm.FIXTURE) else [])
        have = [pat.listItems.item(k).name for k in range(pat.listItems.count)]
        if have != want:
            cur = pat.selectedItem.name if pat.selectedItem else '96'
            pat.listItems.clear()
            for name in want:
                pat.listItems.add(name, name == (cur if cur in want else '96'))
        xs = i.itemById('xdir')
        xs.isVisible = kind != nm.CARRIAGE
        xs.setSelectionLimits(0 if kind == nm.CARRIAGE else 1, 1)
        i.itemById('reversible').isVisible = kind == nm.VISE
        steps = []
        for pid in ['jaws_on', 'up', 'xdir', 'pattern'] + [p[0] for p in PICKS]:
            inp = i.itemById(pid)
            if inp is None or not inp.isVisible:
                continue
            txt = _explain(kind, pid)
            if pid == 'seat_face' and on == ON_CARRIERS:
                txt = EXPLAIN['seat_face_carriers']
            try:
                inp.tooltip = inp.name
                inp.tooltipDescription = txt
            except Exception:
                pass
            steps.append('{}. {}: {}'.format(len(steps) + 1, inp.name, txt))
        tip = {
            nm.PLATE: 'Rig the plate as it sits on the table. Hide anything that isn\'t the plate so '
                      'clicks land on the right faces.',
            nm.ADAPTER: 'An adapter plate bolts to the machine pallet, and a vise, fixture or zero-point '
                        'plate bolts to it (no zero-point pattern of its own). Rig it as it sits on the '
                        'pallet. Fusion lets a face be clicked in one box only, so leave Up and Mounting '
                        'spots empty to take both from the Top face.',
            nm.RISER: 'Rig it as it sits on the plate. The top receiver is where the vise studs go.',
            nm.VISE: {
                ON_VISE: 'Self-centering vise without jaw mounts (e.g. Lang): use the two ends of the '
                         'lead screw as Jaw 1 and Jaw 2 mount. Both jaws are slid to the opening, so where '
                         'the mount sits along the screw doesn\'t matter, but its height and centerline '
                         'do: check the jaws sit right with Library > Show in 3D. (Not for Kurt-style '
                         'vises: there the fixed jaw stays exactly on its mount.) If the model has the '
                         'jaws built in, hide or delete them first.',
                ON_CARRIER2: 'Rig the base only (no jaws, no carrier). Click jaw 1\'s mount on the base and '
                             'the Slide surface jaw 2\'s carrier slides on. Rig the carrier in its own file '
                             '(type Sliding carrier), register it first, then pick it as this vise\'s '
                             'Sliding carrier in Register.',
                ON_CARRIERS: 'Rig the base only: if the model has the carriers or jaws in it, hide or delete '
                             'them first. Nothing on the carriers is clicked here: the jaw mounts are made '
                             'on the center line through Vise center, at the height of Jaws sit on. Rig the '
                             'carrier in its own file (type Sliding carrier) and register it first; then in '
                             'Register pick it as this vise\'s Sliding carrier and tick Both jaws move. '
                             'Check the result with Stack > Show in 3D after saving.',
            }[self._jaws_on()],
            nm.HARD_JAW: 'Rig one jaw as it sits on the vise. Its Mounting point must be the same spot as '
                         'the jaw mount you clicked on the vise. Its height comes from the Bottom face, '
                         'so a keyed jaw lands with its face on the vise or carrier, not its key on the '
                         'slot floor.',
            nm.FIXTURE: 'A fixture holds the stock in one fixed spot (no moving jaws). If it sits on a '
                        'zero-point plate, also click its studs so it lands on the plate.',
            nm.CARRIAGE: 'The carrier\'s Mounting point must be the same spot as the jaw mount on the '
                         'vise and the Mounting point on the jaw. If the jaw can bolt on in two places, '
                         'click the second one as position B: register the vise with this carrier and '
                         'stacks can pick A or B (and Reversed on either).',
        }[kind]
        i.itemById('help').formattedText = '<br><br>'.join(
            [_html(x) for x in steps] + ['<b>Tip:</b> ' + _html(tip)])

    def changed(self, inp):
        if inp.id in ('kind', 'jaws_on'):
            self._show()

    def _ents(self, pid):
        s = self.inputs.itemById(pid)
        return [s.selection(k).entity for k in range(s.selectionCount)]

    def _rest_needed(self, kind):
        """True when a jaw mount was picked with an edge or point, so its height must come from the
        face the jaw sits on."""
        if kind == nm.VISE and self._jaws_on() == ON_CARRIERS:
            return True                          # no mounts clicked: the face is the only height
        for pid in REST_MOUNTS.get(kind, ()):
            inp = self.inputs.itemById(pid)
            if inp is None or not inp.isVisible:
                continue
            if any(adsk.fusion.BRepFace.cast(e) is None for e in self._ents(pid)):
                return True
        return False

    def valid(self):
        kind, i = self._kind(), self.inputs
        # Up can come from the plate's Top face, or from the face the jaw sits on.
        up_from = 'wcs' if kind in (nm.PLATE, nm.ADAPTER) else REST_PICK.get(kind)
        if not i.itemById('up').selectionCount and not (up_from and i.itemById(up_from).selectionCount):
            return False
        if kind != nm.CARRIAGE and not i.itemById('xdir').selectionCount:
            return False
        on = self._jaws_on()
        sep = on == ON_CARRIER2
        for pid, label, prompt, kinds, lo, hi in PICKS:
            if kind not in kinds:
                continue
            need = lo
            if pid == 'seat2' and on != ON_VISE:
                need = 0
            if pid == 'seat1' and on == ON_CARRIERS:
                need = 0
            if pid == 'ways':
                need = 1 if sep else 0
            if pid == 'receivers' and kind == nm.PLATE:
                need = 0                         # empty = one Center receiver on the Top face
            if pid in REST_PICK.values():
                need = 1 if self._rest_needed(kind) else 0
            if i.itemById(pid).selectionCount < need:
                return False
        return True

    def execute(self):
        from .fusion_job import _seat_origin
        design = active_design()
        root = design.rootComponent
        if design.attributes.itemByName('QuickStack', 'job'):
            if _ui().messageBox('This looks like a QuickStack job, not a workholding file. Rig it anyway?',
                                'QuickStack Rig', adsk.core.MessageBoxButtonTypes.YesNoButtonType) \
                    != adsk.core.DialogResults.DialogYes:
                return
        kind = self._kind()
        ups = self._ents('up')
        rest_ents = self._ents(REST_PICK[kind]) if kind in REST_PICK else []
        rest_face = adsk.fusion.BRepFace.cast(rest_ents[0]) if rest_ents else None
        rest = (_vec(rest_face.pointOnFace), _normal(rest_face)) if rest_face is not None else None
        # No Up pick: a plate takes it from its Top face, a vise / carrier / jaw from the face the
        # jaw sits on (a jaw's bottom face points down) -- a face can't be clicked in two boxes.
        if ups:
            up_face = adsk.fusion.BRepFace.cast(ups[0])
            up = _normal(up_face) if up_face is not None else None
        elif rest is not None:
            up = R.rest_up(rest, flips=kind == nm.HARD_JAW)
        else:
            up_face = adsk.fusion.BRepFace.cast(self._ents('wcs')[0])
            up = _normal(up_face) if up_face is not None else None
        if up is None:
            _ui().messageBox('Up needs a flat face: click the top face.', 'QuickStack Rig: nothing created')
            return
        picks = {'up': up}
        if rest is not None:
            picks['rest'] = rest
        if kind != nm.CARRIAGE:
            edge = adsk.fusion.BRepEdge.cast(self._ents('xdir')[0])
            picks['x'] = tuple(b - a for a, b in zip(_vec(edge.startVertex.geometry),
                                                     _vec(edge.endVertex.geometry)))
        try:
            if kind == nm.PLATE:
                picks['mount'] = _location(self._ents('mount')[0])
                picks['wcs'] = _location(self._ents('wcs')[0])
                recv = self._ents('receivers')
                picks['receivers'] = [_location(e) for e in recv] if recv else [picks['wcs']]
            elif kind == nm.ADAPTER:
                picks['mount'] = _location(self._ents('mount')[0])
                picks['wcs'] = _location(self._ents('wcs')[0])
                picks['spots'] = [_location(e) for e in self._ents('spots')]
            elif kind == nm.RISER:
                picks['stud'] = _center(self._ents('stud'))
                picks['receivers'] = [_location(e) for e in self._ents('receivers')]
            elif kind == nm.VISE:
                picks['stud'] = _center(self._ents('stud'))
                picks['center'] = _location(self._ents('center')[0])
                on = self._jaws_on()
                if on == ON_CARRIERS:
                    picks['carriers'] = True
                    tr = self._ents('travel')
                    if tr:
                        e = adsk.fusion.BRepEdge.cast(tr[0])
                        picks['travel'] = tuple(q - p_ for p_, q in zip(_vec(e.startVertex.geometry),
                                                                         _vec(e.endVertex.geometry)))
                else:
                    picks['seat1'] = _center(self._ents('seat1'))
                if on == ON_CARRIER2:
                    picks['ways'] = _location(self._ents('ways')[0])
                elif on == ON_VISE:
                    picks['seat2'] = _center(self._ents('seat2'))
            elif kind == nm.CARRIAGE:
                picks['bolt'] = _center(self._ents('bolt'))
                bolt_b = self._ents('bolt_b')
                picks['bolt_b'] = _center(bolt_b) if bolt_b else None
                picks['face_normal'] = _normal(adsk.fusion.BRepFace.cast(self._ents('jawface')[0]))
                picks['slide'] = _location(self._ents('slide')[0])
            elif kind == nm.HARD_JAW:
                picks['bolt'] = _center(self._ents('bolt'))
                picks['grip'] = _grip_point(self._ents('grip'), up)
                rev = self._ents('grip_rev')
                picks['grip_rev'] = _grip_point(rev, up) if rev else None
            else:
                picks['mount'] = _location(self._ents('mount')[0])
                st = self._ents('fstud')
                picks['stud'] = _center(st) if st else None
            pattern = self.inputs.itemById('pattern').selectedItem.name
            pattern = None if pattern == NO_PATTERN else pattern
            plan = R.plan(kind, picks, pattern, self.inputs.itemById('reversible').value)
        except R.RigError as ex:
            _ui().messageBox(str(ex), 'QuickStack Rig: nothing created')
            return

        made, errors = [], []
        if kind in (nm.PLATE, nm.ADAPTER, nm.RISER, nm.CARRIAGE, nm.VISE):
            # Re-rigging: receivers / spots / carrier positions no longer in the plan (e.g.
            # FM_ZP_P1..P4, or FM_Bolt_B when position B was left empty this time) are removed. A
            # plate re-rigged as an adapter plate loses its receivers, and the other way round. A
            # vise loses jaw mounts and the slide surface its new Jaws mount on choice doesn't make.
            if kind == nm.VISE:
                old_pos = lambda n: n.startswith('FM_JawSeat_') or n == nm.SLIDE
            elif kind == nm.CARRIAGE:
                old_pos = lambda n: n != nm.BOLT and nm.carrier_positions([n]) != []
            else:
                old_pos = lambda n: bool(nm.plate_receivers([n]) or nm.adapter_spots([n]))
            stale = [jo for jo in root.jointOrigins if old_pos(jo.name) and jo.name not in plan]
            for jo in stale:
                for sk in list(root.sketches):
                    if sk.name == 'QS rig ' + jo.name:
                        sk.deleteMe()
                made.append('removed old ' + jo.name)
                jo.deleteMe()
        for name, (origin, xd, zd) in plan.items():
            for jo in list(root.jointOrigins):
                if jo.name == name:
                    jo.deleteMe()
            for sk in list(root.sketches):
                if sk.name == 'QS rig ' + name:
                    sk.deleteMe()
            jo, err = _seat_origin(root, origin, xd, zd, sketch_name='QS rig ' + name, jo_name=name)
            (made if jo is not None else errors).append(name if jo is not None else '{}: {}'.format(name, err))
        if kind == nm.VISE:
            design.attributes.add(JAWS_ON_ATTR[0], JAWS_ON_ATTR[1], self._jaws_on())
        msg = 'Created {} joint origins:\n  {}'.format(len(made), '\n  '.join(made))
        if errors:
            msg += '\n\nNot created:\n  ' + '\n  '.join(errors)
        msg += ('\n\nCheck the triads (Z up, X as expected) and save the design.\n\n'
                'Add it to the library now (Register)?')
        if _ui().messageBox(msg, 'QuickStack Rig', adsk.core.MessageBoxButtonTypes.YesNoButtonType) == \
                adsk.core.DialogResults.DialogYes:
            cd = _ui().commandDefinitions.itemById('QuickStack_Register')
            if cd is not None:
                cd.execute()                       # opens once Rig has closed


class _Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            ctl = _Controller(args.command)
            ctl.build()

            class Changed(adsk.core.InputChangedEventHandler):
                def notify(self, a):
                    try:
                        ctl.changed(a.input)
                    except Exception:
                        _ui().messageBox(traceback.format_exc())

            class Validate(adsk.core.ValidateInputsEventHandler):
                def notify(self, a):
                    try:
                        a.areInputsValid = ctl.valid()
                    except Exception:
                        a.areInputsValid = False

            class Execute(adsk.core.CommandEventHandler):
                def notify(self, a):
                    try:
                        ctl.execute()
                    except Exception:
                        _ui().messageBox(traceback.format_exc(), 'QuickStack Rig')

            hs = [Changed(), Validate(), Execute()]
            args.command.inputChanged.add(hs[0])
            args.command.validateInputs.add(hs[1])
            args.command.execute.add(hs[2])
            _handlers.extend(hs)
        except Exception:
            _ui().messageBox(traceback.format_exc(), 'QuickStack')


def start(panel, resources):
    ui = _ui()
    from .fusion_ui import clear_command
    clear_command(ui, CMD_ID)
    cd = ui.commandDefinitions.itemById(CMD_ID) or ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'Rig', 'Click through a plate, vise, jaw or fixture to create its FM_ joint origins.',
        os.path.join(resources, 'rig'))
    h = _Created()
    cd.commandCreated.add(h)
    _handlers.append(h)
    ctrl = panel.controls.itemById(CMD_ID) or panel.controls.addCommand(cd)
    ctrl.isPromoted = True


def stop(panel):
    ui = _ui()
    if panel:
        c = panel.controls.itemById(CMD_ID)
        if c:
            c.deleteMe()
    cd = ui.commandDefinitions.itemById(CMD_ID)
    if cd:
        cd.deleteMe()
    _handlers.clear()
