# QuickStack

Fusion add-in: drop a customer STEP, orient it, pick a machine and one of its saved workholding
stacks, and get a saved job with sized stock, the stack placed and jointed, and an `OP 1` setup
ready to program. Built on the named-joint-origin idea from Forefront's Fixture Manager (MIT),
reworked around machines, stacks and stock prep.

## Commands (QUICKSTACK tab, Design and Manufacture workspaces)
New Job, Orient Part and Soft Jaws are also in Manufacture > Milling > Setup, next to New Setup.
Choose which buttons show there in Settings > Defaults > Milling > Setup buttons.

| Command | What it does |
|---|---|
| Rig | Click through a plate / vise / jaw / fixture to create its FM_ joint origins (no STEP needed) |
| Register | Adds the open plate / vise / jaw / fixture design to the library |
| Machine | A machine: its zero point plates, stock sizing rule, Fusion machine, and where new OP 1 setups put the WCS (Stock Top Center, Stock Bottom Center, Model Top Center or Pallet Top Center), unless Settings sets it |
| Stack | A named stack of fixtures for a machine (plate, position, rotation, vise, jaws, where the stock sits), optionally with a second vise on the same plate holding one long stock. After saving it can show the stack in 3D, or Check fit: build it at the smallest and largest opening and list parts that run into each other |
| New Job | Pick a STEP (or a design): new Z-up design, part copied in, opens Orient. Or work in the open design itself, no copy |
| New From Job | Start a new part from a programmed job (open, or an .f3d on your computer): same machine, stacks and stock settings, and the parent's operations in each new setup (not generated), with a list of what to re-pick. The parent is never changed |
| Orient Part | Orient the part, pick the machine, stacks and templates, size the stock, Build. Creates/updates the Prep (dovetail stacks) and OP 1 setups, plus OP 2 … OP 6 as set by **Setups** (a new job starts with 1, or the number in Settings), and saves. Each later op: its stack, which side of the part sits down (OP 1 top down = the usual flip, a side or end, or a face you pick, angled ones too; X along edge, Turn 0/90/180/270°), WCS (Pallet Top Center, Model Top Center or Model Bottom Center) and work offset (OP 2 G55, OP 3 G56 …; OP 1 is G54). Lowering Setups never deletes a setup. Each setup's Template sits right under its stack. Dovetail jaws can also grip flat stock on their dovetail edge (OP 1 grip; no Prep) |
| Adjust Stock | Change the stock size or stacks of an oriented job without touching its orientation; stock is resized in place when its shape doesn't change |
| Soft Jaws | Cut OP 2's soft jaw blanks (OP 2 sitting OP 1 top down): zero-clearance pocket from the part, relief corners for the chosen end mill |
| Library | Look through stacks, machines and workholding; show a stack in 3D; rename, duplicate or delete them. A stack's picture (taken by Show in 3D, or Picture from this view) shows here and under its list in Orient Part; pictures live in `pictures/` beside library.json |
| Settings | Jobs folder (Fusion), shared library location (disk), defaults for New Job, New From Job and Orient Part (Part from, Face is, Setups, OP 1 WCS, OP 2 WCS and offset, Stock mode, OP 1 / OP 2 stacks and templates, jaw cut template), which buttons show in Milling > Setup, dovetail prep template |
| Help | Opens the guide (help/index.html) in a docked panel: tabs for Each job, Set up, Problems and Joint origins, and a search box |

## Starting a job from another add-in
Another add-in (an order list, say) can start New Job with a file, a name, a stack and the stock size already
chosen: `stacks()` and `new_job()` in `qs/fusion_api.py`. Orient Part opens as usual and you Build there.

## Joint origins (each with Z pointing up as the part sits in use)
| Kind | Joint origins |
|---|---|
| Plate | `FM_PlateMount` (bottom), `FM_WCS` (top centre), receivers `FM_ZP_<position>_<pattern>` |
| Adapter plate | `FM_PlateMount` (bottom, on the pallet), `FM_WCS` (top centre), mounting spots `FM_AP_<position>` where a vise, fixture or zero-point plate bolts on |
| Riser | stud `FM_ZP_<pattern>` underneath, receivers `FM_ZP_<position>_<pattern>` on top (sits between plate and vise) |
| Vise | `FM_Center`, `FM_JawSeat_<pos>1/2` (X toward centre), optional `FM_BaseTop`, stud `FM_ZP_<pattern>` or `FM_Bottom` (bolts down only) |
| Chuck | `FM_Center`, one `FM_JawSeat_A1`, stud; jaw counts entered at register (chucks can be registered, but chuck stacks can't be built yet) |
| Hard jaw | `FM_Bolt` (matches the seat), `FM_Grip` (where the part sits), optional `FM_GripRev`, `FM_Grip2/3` |
| Soft jaw | `FM_Bolt`, `FM_Grip` (the jaw gap is set per job in Orient Part) |
| Fixture | `FM_Mount` (bottom centre of the stock), stud (or `FM_Bottom`) if it goes on a plate or adapter plate |
| Sliding carrier | `FM_Bolt` (jaw position A), optional `FM_Bolt_B` (a second place the jaw bolts on), optional `FM_Slide` (its bottom on the vise ways) |

Vises can carry a **clamping range** per jaw position (e.g. `A 8.3-78, R 60.3-128` mm, A =
forward, R = reversed; with a two-position carrier `A, AR, B, BR`, where a trailing R is that
position reversed). Reversed jaws are turned 180° on their bolt and grip on `FM_GripRev`
(the 5th Axis V5 jaw has a dovetail on both sides of its rib). Orient keeps the clamp width inside it, cutting a dovetail down to the
vise max when the stock is wide, and blocks stock the stack can't hold.

The range is entered for one jaw (Register > *Range above is for*, which lists what
each jaw gets). Register measures every jaw (bolt to
gripping face, and how far its body sticks out), and QuickStack shifts the range for the other jaws on
the same travel, never closer than where the jaws touch (`qs/reach.py`).

Jaws match a vise by **jaw type** text (only letters and digits count, case ignored). Jaws can be *flat* or
*5th Axis dovetail* (.080 deep, 75% of stock width, .250 min flats): dovetail stock is modeled
and seats on the jaw tops at the shoulders.

## Prep toolpaths
Settings > *Dovetail prep template* points at a `.f3dhsm-template` of the shop's prep ops. On
dovetail jobs Orient applies it to **Prep** and recognises each op by strategy and tool (no
naming needed): facing as-is; 2D contour with an end mill = flats rough on the dovetail point
edges, bottom = stock top - dovetail depth, roughing passes sized to the flat; 2D contour with a
dovetail mill = the shoulder edges; 2D chamfer = the point edges. Re-orienting refreshes the
selections on the same ops instead of adding new ones.

## tools/RigFixture
A script that adds the FM_ joint origins to known vendor models, recognised by size: RockLock
RL96A-4816, a Schunk PKL 160 + RL96A-3613 pallet, Lang Makro-Grip 125 + jaw, 5th Axis V562X, V510X and V510X-NJ + V5 dovetail jaw.

## Tests
`python -m unittest discover tests` (no Fusion needed: orientation, stock, dovetail, layout, library).
