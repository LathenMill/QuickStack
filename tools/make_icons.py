"""Draw QuickStack's toolbar icons at 8x and downsample, so they stay crisp at 16 and 32 px."""
import math, os, sys
from PIL import Image, ImageDraw

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "resources")
S = 512                       # working canvas; drawn in a 64-unit grid (u = 8 px)
u = S / 64.0
OUTLINE = (24, 30, 40, 255)
BLUE = (74, 144, 217, 255)
BLUE_D = (44, 98, 160, 255)
GOLD = (232, 170, 40, 255)
GOLD_D = (176, 122, 18, 255)
GRAY = (170, 180, 194, 255)
GRAY_D = (112, 122, 138, 255)
GREEN = (63, 185, 80, 255)
WHITE = (250, 250, 250, 255)
LW = int(3.2 * u)             # outline width


def P(*pts):
    return [(x * u, y * u) for x, y in pts]


def rect(d, x0, y0, x1, y1, fill, r=1.5):
    d.rounded_rectangle([x0 * u, y0 * u, x1 * u, y1 * u], radius=r * u, fill=fill, outline=OUTLINE, width=LW)


def poly(d, pts, fill):
    d.polygon(P(*pts), fill=fill, outline=OUTLINE)
    d.line(P(*(pts + [pts[0]])), fill=OUTLINE, width=LW, joint='curve')


def plus_badge(d, cx=50, cy=14, r=12):
    d.ellipse([(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u], fill=GREEN, outline=OUTLINE, width=LW)
    w = 3.2
    d.rectangle([(cx - 7) * u, (cy - w / 2) * u, (cx + 7) * u, (cy + w / 2) * u], fill=WHITE)
    d.rectangle([(cx - w / 2) * u, (cy - 7) * u, (cx + w / 2) * u, (cy + 7) * u], fill=WHITE)


def arc_arrow(d, cx, cy, r, a0, a1, color, width=6, head=12, ccw=False):
    """Arc from a0 to a1 (PIL degrees, a0 < a1, clockwise on screen). The arrow head sits at a1
    pointing clockwise, or at a0 pointing counter-clockwise when ccw."""
    box = [(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u]
    d.arc(box, a0, a1, fill=OUTLINE, width=int((width + 3.2) * u))
    d.arc(box, a0, a1, fill=color, width=int(width * u))
    a = math.radians(a0 if ccw else a1)
    ex, ey = cx + r * math.cos(a), cy + r * math.sin(a)
    tx, ty = -math.sin(a), math.cos(a)            # clockwise tangent (y down)
    if ccw:
        tx, ty = -tx, -ty
    nx, ny = math.cos(a), math.sin(a)
    half = head * 0.8
    tip = (ex + tx * head, ey + ty * head)
    b1 = (ex + nx * half - tx * 2, ey + ny * half - ty * 2)
    b2 = (ex - nx * half - tx * 2, ey - ny * half - ty * 2)
    poly(d, [tip, b1, b2], color)


def vise(d, x0=6, y0=26, scale=1.0, jaws=True):
    s = scale
    rect(d, x0, y0 + 14 * s, x0 + 44 * s, y0 + 26 * s, BLUE)                 # body
    if jaws:
        rect(d, x0 + 3 * s, y0, x0 + 15 * s, y0 + 15 * s, GOLD)              # fixed jaw
        rect(d, x0 + 29 * s, y0, x0 + 41 * s, y0 + 15 * s, GOLD)             # moving jaw
    rect(d, x0 + 44 * s, y0 + 17 * s, x0 + 54 * s, y0 + 23 * s, GRAY, r=1)   # screw handle


def block(d, x, y, w, h, depth, top=GOLD, front=GOLD_D, side=None):
    side = side or front
    poly(d, [(x, y), (x + depth, y - depth), (x + w + depth, y - depth), (x + w, y)], top)
    poly(d, [(x + w, y), (x + w + depth, y - depth), (x + w + depth, y + h - depth), (x + w, y + h)], side)
    rect(d, x, y, x + w, y + h, front, r=0.5)


def icon_register(d):
    vise(d, 4, 28)
    plus_badge(d, 49, 15)


def icon_machine(d):
    rect(d, 6, 6, 18, 56, GRAY)                     # column
    rect(d, 14, 8, 50, 20, GRAY)                    # head
    rect(d, 34, 20, 44, 32, BLUE)                   # spindle
    poly(d, [(37, 32), (41, 32), (40.5, 42), (37.5, 42)], GOLD)   # tool
    rect(d, 22, 46, 60, 54, BLUE_D)                 # table
    rect(d, 30, 40, 50, 46, GOLD, r=0.5)            # part on the table


def icon_stack(d):
    rect(d, 4, 48, 60, 58, GRAY)                    # zero point plate
    rect(d, 10, 34, 54, 48, BLUE)                   # vise body
    rect(d, 12, 16, 26, 34, GOLD)                   # jaws
    rect(d, 38, 16, 52, 34, GOLD)
    rect(d, 26, 22, 38, 34, GRAY_D, r=0.5)          # stock between the jaws


def icon_newjob(d):
    poly(d, [(8, 4), (36, 4), (48, 16), (48, 60), (8, 60)], WHITE)      # page
    poly(d, [(36, 4), (36, 16), (48, 16)], GRAY)                       # fold
    block(d, 14, 34, 18, 14, 6)                                         # part
    plus_badge(d, 48, 46, 12)


def arrow_badge(d, cx=50, cy=14, r=12):
    d.ellipse([(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u], fill=GREEN, outline=OUTLINE, width=LW)
    w = 3.2
    d.rectangle([(cx - 7) * u, (cy - w / 2) * u, (cx + 1) * u, (cy + w / 2) * u], fill=WHITE)
    d.polygon(P((cx + 7.5, cy), (cx, cy - 6.5), (cx, cy + 6.5)), fill=WHITE)


def icon_newfrom(d):
    poly(d, [(4, 2), (28, 2), (38, 12), (38, 46), (4, 46)], GRAY)       # the programmed job, behind
    poly(d, [(14, 12), (38, 12), (48, 22), (48, 60), (14, 60)], WHITE)  # the new job
    poly(d, [(38, 12), (38, 22), (48, 22)], GRAY)                      # fold
    block(d, 19, 38, 16, 12, 5)                                         # part
    arrow_badge(d, 48, 46, 12)


def icon_orient(d):
    block(d, 21, 32, 18, 14, 7)                                         # part
    arc_arrow(d, 32, 34, 24, 160, 380, BLUE, width=5.5, head=12)       # 3/4 turn around it


def _arrow(d, x0, y0, x1, y1, color=BLUE, width=5, head=9):
    d.line(P((x0, y0), (x1, y1)), fill=OUTLINE, width=int((width + 3) * u))
    d.line(P((x0, y0), (x1, y1)), fill=color, width=int(width * u))
    a = math.atan2(y1 - y0, x1 - x0)
    tip = (x1 + math.cos(a) * head * 0.6, y1 + math.sin(a) * head * 0.6)
    l = (x1 + math.cos(a + 2.2) * head * 0.7, y1 + math.sin(a + 2.2) * head * 0.7)
    r = (x1 + math.cos(a - 2.2) * head * 0.7, y1 + math.sin(a - 2.2) * head * 0.7)
    poly(d, [tip, l, r], color)


def icon_adjuststock(d):
    block(d, 8, 26, 30, 30, 10)                                         # stock
    _arrow(d, 36, 30, 52, 14)                                           # grow up / right
    _arrow(d, 30, 46, 52, 46)


def icon_library(d):
    rect(d, 4, 54, 60, 60, GRAY_D, r=0.5)           # shelf
    rect(d, 8, 14, 20, 54, BLUE)                    # books
    rect(d, 21, 8, 33, 54, GOLD)
    rect(d, 34, 18, 44, 54, GREEN)
    poly(d, [(46, 22), (55, 19), (61, 52), (52, 55)], GRAY)            # leaning book
    for x in (10, 23):
        d.line(P((x + 1, 22), (x + 9, 22)), fill=OUTLINE, width=int(2 * u))


def icon_settings(d):
    cx, cy, r0, r1, n = 32, 32, 18, 27, 8
    pts = []
    for k in range(n * 2):
        a0 = math.pi * 2 * k / (n * 2)
        r = r1 if k % 2 == 0 else r0
        for da in (-0.16, 0.16):
            a = a0 + da
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    poly(d, pts, GRAY)
    d.ellipse([(cx - 8) * u, (cy - 8) * u, (cx + 8) * u, (cy + 8) * u], fill=GOLD, outline=OUTLINE, width=LW)


def icon_rig(d):
    vise(d, 4, 34, scale=0.8)                                   # workholding
    ox, oy = 30, 30                                            # an FM_ joint origin triad on it
    RED, GRN = (226, 72, 72, 255), (63, 185, 80, 255)
    for (tx, ty), col in (((ox + 24, oy), RED), ((ox, oy - 26), BLUE), ((ox - 14, oy + 12), GRN)):
        d.line(P((ox, oy), (tx, ty)), fill=OUTLINE, width=int(8.4 * u))
        d.line(P((ox, oy), (tx, ty)), fill=col, width=int(5 * u))
        d.ellipse([(tx - 4) * u, (ty - 4) * u, (tx + 4) * u, (ty + 4) * u], fill=col, outline=OUTLINE, width=int(2.4 * u))
    d.ellipse([(ox - 4.5) * u, (oy - 4.5) * u, (ox + 4.5) * u, (oy + 4.5) * u], fill=GOLD, outline=OUTLINE, width=LW)


def icon_help(d):
    d.ellipse([5 * u, 5 * u, 59 * u, 59 * u], fill=BLUE, outline=OUTLINE, width=LW)
    # question mark: hook + stem + dot
    d.arc([20 * u, 13 * u, 44 * u, 37 * u], 180, 405, fill=WHITE, width=int(6.5 * u))
    d.rectangle([29 * u, 33 * u, 35.5 * u, 41 * u], fill=WHITE)
    d.ellipse([28.5 * u, 45 * u, 36 * u, 52.5 * u], fill=GOLD)


def icon_softjaws(d):
    # Two soft jaw blocks with the part's pocket cut between them, relief circles at the corners.
    SOFT = (196, 205, 216, 255)
    rect(d, 4, 18, 28, 52, SOFT, r=1)
    rect(d, 36, 18, 60, 52, SOFT, r=1)
    d.rectangle([20 * u, 26 * u, 44 * u, 44 * u], fill=GOLD, outline=OUTLINE, width=LW)
    for cx, cy in ((20, 26), (44, 26), (20, 44), (44, 44)):
        d.ellipse([(cx - 3.5) * u, (cy - 3.5) * u, (cx + 3.5) * u, (cy + 3.5) * u], fill=BLUE, outline=OUTLINE,
                  width=int(2 * u))


def icon_reload(d):
    # Two arrows chasing each other round.
    arc_arrow(d, 32, 32, 20, 190, 310, BLUE, width=6, head=14)
    arc_arrow(d, 32, 32, 20, 10, 130, BLUE, width=6, head=14)


def icon_update(d):
    # An arrow coming down into a tray.
    poly(d, [(25, 5), (39, 5), (39, 25), (51, 25), (32, 45), (13, 25), (25, 25)], GREEN)
    poly(d, [(5, 39), (13, 39), (13, 51), (51, 51), (51, 39), (59, 39), (59, 59), (5, 59)], GRAY)


def icon_post(d):
    # A program page going into a folder.
    rect(d, 14, 4, 42, 34, WHITE)
    for y in (11, 17, 23):
        d.rectangle([19 * u, y * u, 37 * u, (y + 2.5) * u], fill=BLUE)
    poly(d, [(4, 26), (22, 26), (27, 32), (60, 32), (60, 58), (4, 58)], GOLD)


def icon_studs(d):
    # A plate from above with its four stud holes.
    rect(d, 6, 6, 58, 58, GRAY, r=4)
    for x, y in ((19, 19), (45, 19), (19, 45), (45, 45)):
        d.ellipse([(x - 8) * u, (y - 8) * u, (x + 8) * u, (y + 8) * u], fill=BLUE, outline=OUTLINE, width=LW)
        d.ellipse([(x - 3) * u, (y - 3) * u, (x + 3) * u, (y + 3) * u], fill=OUTLINE)


ICONS = {'studs': icon_studs, 'reload': icon_reload, 'update': icon_update, 'post': icon_post, 'softjaws': icon_softjaws, 'help': icon_help, 'rig': icon_rig, 'register': icon_register, 'machine': icon_machine, 'stack': icon_stack,
         'newjob': icon_newjob, 'orient': icon_orient, 'adjuststock': icon_adjuststock, 'library': icon_library,
         'newfrom': icon_newfrom, 'settings': icon_settings}

SIZES = (('16x16.png', 16), ('32x32.png', 32), ('16x16@2x.png', 32), ('32x32@2x.png', 64))

if __name__ == '__main__':
    only = sys.argv[2:]
    for name, fn in ICONS.items():
        if only and name not in only:
            continue
        im = Image.new('RGBA', (S, S), (0, 0, 0, 0))
        fn(ImageDraw.Draw(im))
        folder = os.path.join(OUT, name)
        os.makedirs(folder, exist_ok=True)
        for fname, px in SIZES:
            im.resize((px, px), Image.LANCZOS).save(os.path.join(folder, fname))
    print('ok')
