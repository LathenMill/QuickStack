# QuickStack

Fusion add-in: drop a customer STEP, orient it, pick a machine and one of its saved workholding
stacks, and get a saved job with sized stock, the stack placed and jointed, and an `OP 1` setup
ready to program. Built on the named-joint-origin idea from Forefront's Fixture Manager (MIT),
reworked around machines, stacks and stock prep.

> **Want the toolpaths made too?** [QuickPath](https://github.com/samr350vt-beep/QuickPath) is a separate, optional
> add-in that picks the tools and makes the toolpaths for jobs set up with QuickStack. It does soft jaws for now. While
> it's running, **Soft Jaws** has a **Make toolpaths** box.

## Getting started
You need Autodesk Fusion on Windows or Mac.

### 1. Install
1. Download **QuickStack-(version).zip** from the
   [latest release](https://github.com/LathenMill/QuickStack/releases/latest), under *Assets*.
   Don't use the *Source code* downloads or the green *Code* button: their folder has the wrong name.
2. Unzip it, and copy the **QuickStack** folder (the one with `QuickStack.manifest` directly inside) into
   Fusion's AddIns folder:
   - **Windows:** paste `%appdata%\Autodesk\Autodesk Fusion 360\API\AddIns` into File Explorer's address bar.
   - **Mac:** in Finder, choose **Go > Go to Folder** and paste
     `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns`.
3. In Fusion, open **Utilities > Add-Ins > Scripts and Add-Ins**, find **QuickStack**, run it, and tick
   **Run on Startup**.

A **QUICKSTACK** tab appears in the Design and Manufacture workspaces. Its buttons are in two groups:
**Set up** and **Each job**.

**Updating:** download the new zip, copy its QuickStack folder over the old one, then click **Reload** in the
**Set up** group. Your library and settings are kept somewhere else, so they aren't touched.

### 2. Set up your workholding (once)
QuickStack comes with an empty library: you add your shop's own workholding. All of these are in the
**Set up** group. Start with one vise, its jaws and one machine; you can add the rest later.

1. **Settings**: choose where jobs are saved and where the library is kept.
2. **Rig**: open the vendor's model of a plate, vise or jaw, and click where it sits, bolts on and grips.
3. **Register**: add it to the library. Rig offers this when it's done. Give a vise and the jaws that fit it
   the same *Jaw type*.
4. **Machine**: name it, pick the plates on it, and set how much stock to add.
5. **Stack**: save a set that goes together on that machine, such as plate + vise + jaws.

Someone else at your shop already did this? Choose the same library folder in **Settings** and skip steps 2 to 5.

### 3. Run a job
These are in the **Each job** group.

1. **New Job**: choose the customer's STEP. **Build Job** then opens by itself.
2. **Build Job**: click a flat face and an edge to turn the part the right way, pick the stack, check the stock
   size, then click **Build**. You get a saved job with the stock, workholding and setups in place.
3. **Soft Jaws**: only if OP 2 holds the part in soft jaws.
4. Program the part in Manufacture as usual.

Stuck? Click **Help** in the **Each job** group. It explains every button and has a *Problems* tab.
[INSTALL.md](INSTALL.md) has more detail on installing and setting up.

## Commands (QUICKSTACK tab, Design and Manufacture workspaces)
New Job, Build Job and Soft Jaws are also in Manufacture > Milling > Setup, next to New Setup.
Choose which buttons show there in Settings > Defaults > Milling > Setup buttons.

| Command | What it does |
|---|---|
| Rig | Click through a plate / vise / jaw / fixture to create its FM_ joint origins (no STEP needed) |
| Add Studs | Cuts the four zero-point stud holes (52 or 96 mm) into a fixture you drew, and adds their FM_ZP_ joint origin. Every hole size can be changed, and saved as your own defaults |
| Register | Adds the open plate / vise / jaw / fixture design to the library |
| Machine | A machine: its zero point plates, stock sizing rule, Fusion machine, and where new OP 1 and OP 2 setups put the WCS (Table Top Center, Zero Point Top Center, Model Top Center or Model Bottom Center; OP 1 also Stock Top Center or Stock Bottom Center), OP 1's work offset, and whether soft jaw cutting uses OP 1's zero instead of OP 2's |
| Stack | A named stack of fixtures for a machine (plate, position, rotation, vise, jaws, where the stock sits), optionally with a second vise on the same plate holding one long stock. After saving it can show the stack in 3D, or Check fit: build it at the smallest and largest opening and list parts that run into each other |
| New Job | Pick a STEP (or a design): new Z-up design, part copied in, opens Build Job. Or work in the open design itself, no copy |
| New From Job | Start a new part from a programmed job (open, or an .f3d on your computer): same machine, stacks and stock settings, and the parent's operations in each new setup (not generated), with a list of what to re-pick. The parent is never changed |
| Build Job | Orient the part, pick the stacks and templates, size the stock, Build. Creates/updates the Prep (dovetail stacks) and OP 1 setups, plus OP 2 … OP 6 as set by **Setups** (a new job starts with 1, or the number in Settings), and saves. Each later op: its stack, which side of the part sits down (OP 1 top down = the usual flip, a side or end, or a face you pick, angled ones too; X along edge, Turn 0/90/180/270°), WCS (Table Top Center, Zero Point Top Center, Model Top Center or Model Bottom Center) and work offset (OP 1 starts at the machine's, G54 unless changed; OP 2 and later on the next ones up). Every op can also shift what it holds in X, Y and Z (**Adjust position**), which Build also makes as parameters (`OP1_X`, `OP2_Z` ...) to move it later in Change Parameters, and use its stack's jaws another way for that job only (which jaws, position, reversed, step, number of jaws). Lowering Setups never deletes a setup. Each setup's Template sits right under its stack. Dovetail jaws can also grip flat stock on their dovetail edge (OP 1 grip; no Prep) |
| Adjust Stock | Change the stock size or stacks of an oriented job without touching its orientation; stock is resized in place when its shape doesn't change |
| Soft Jaws | Cut OP 2's soft jaw blanks (OP 2 sitting OP 1 top down): zero-clearance pocket from the part at the level it sits on, clearance at its other levels, relief corners for the chosen end mill |
| Post | Post the job's setups into its work order folder: POSTED G-CODE by machine, CAMPLETE by op, tool lists in SETUP SHEETS. Won't post a setup with out-of-date toolpaths |
| Library | Look through stacks, machines and workholding; show a stack in 3D; rename, duplicate or delete them. A stack's picture (taken by Show in 3D, or Picture from this view) shows here and under its list in Build Job; pictures live in `pictures/` beside library.json |
| Settings | Jobs folder (Fusion), a folder for each work order, a shop settings file that sets up every computer the same, shared library location (disk), defaults for New Job, New From Job and Build Job (Part from, Face is, Setups, OP 2 offset, Stock mode, Jaw choices, OP 1 / OP 2 stacks and templates, prep template, jaw cut template), which buttons show in Milling > Setup |
| Help | Opens the guide (help/index.html) in a docked panel: tabs for Each job, Set up, Problems and Joint origins, and a search box |

## Starting a job from another add-in
Another add-in (an order list, say) can start New Job with a file, a name, a stack and the stock size already
chosen: `stacks()` and `new_job()` in `qs/fusion_api.py`. Build Job opens as usual and you Build there.
It can also choose the Fusion folder the job is saved in (`folder_id`); otherwise it's the jobs folder from Settings.
Keep jobs local wins over both.

## Joint origins (each with Z pointing up as the part sits in use)
| Kind | Joint origins |
|---|---|
| Plate | `FM_PlateMount` (bottom), `FM_WCS` (top centre), receivers `FM_ZP_<position>_<pattern>` |
| Adapter plate | `FM_PlateMount` (bottom, on the pallet), `FM_WCS` (top centre), mounting spots `FM_AP_<position>` where a vise, fixture or zero-point plate bolts on |
| Riser | stud `FM_ZP_<pattern>` underneath, receivers `FM_ZP_<position>_<pattern>` on top (sits between plate and vise) |
| Vise | `FM_Center`, `FM_JawSeat_<pos>1/2` (X toward centre), optional `FM_BaseTop`, stud `FM_ZP_<pattern>` or `FM_Bottom` (bolts down only) |
| Chuck | `FM_Center`, one `FM_JawSeat_A1`, stud; jaw counts entered at register. The jaws are spaced evenly about `FM_Center` and close on the bar's diameter |
| Hard jaw | `FM_Bolt` (matches the seat), `FM_Grip` (where the part sits), optional `FM_GripRev`, `FM_Grip2/3` |
| Soft jaw | `FM_Bolt`, `FM_Grip` (the jaw gap is set per job in Build Job) |
| Fixture | `FM_Mount` (bottom centre of the stock), stud (or `FM_Bottom`) if it goes on a plate or adapter plate |
| Sliding carrier | `FM_Bolt` (jaw position A), optional `FM_Bolt_B` (a second place the jaw bolts on), optional `FM_Slide` (its bottom on the vise ways) |

Vises can carry a **clamping range** per jaw position (e.g. `A 8.3-78, R 60.3-128` mm, A =
forward, R = reversed; with a two-position carrier `A, AR, B, BR`, where a trailing R is that
position reversed). Reversed jaws are turned 180° on their bolt and grip on `FM_GripRev`
(the 5th Axis V5 jaw has a dovetail on both sides of its rib). Build Job keeps the clamp width inside it, cutting a dovetail down to the
vise max when the stock is wide, and blocks stock the stack can't hold.

The range is entered for one jaw (Register > *Range above is for*, which lists what
each jaw gets). Register measures every jaw (bolt to
gripping face, and how far its body sticks out), and QuickStack shifts the range for the other jaws on
the same travel, never closer than where the jaws touch (`qs/reach.py`).

Jaws match a vise by **jaw type** text (only letters and digits count, case ignored). Jaws can be *flat* or
*5th Axis dovetail* (.080 deep, 75% of stock width, .250 min flats): dovetail stock is modeled
and seats on the jaw tops at the shoulders.

A *fixture* can hold the stock by a small 60° dovetail with a pin slot (Register > *Holds the stock by a
dovetail*; sizes per fixture, `qs/dovetail.py`). In OP 1 it gets its own Prep: the block upside down in a
vise with the facing, dovetail and slot modeled. Prep's toolpaths aren't filled in for these.

## Prep toolpaths
Prep's *Template* (Build Job, default in Settings > Defaults > Stacks and templates) is a template of the shop's prep ops, from Fusion's template library or a `.f3dhsm-template` file. On
dovetail jobs Build Job applies it to **Prep** and recognises each op by strategy and tool (no
naming needed): facing as-is; 2D contour with an end mill = flats rough on the dovetail point
edges, bottom = stock top - dovetail depth, roughing passes sized to the flat; 2D contour with a
dovetail mill = the shoulder edges; 2D chamfer = the point edges. Re-orienting refreshes the
selections on the same ops instead of adding new ones.

## tools/RigFixture
A script that adds the FM_ joint origins to known vendor models, recognised by size: RockLock
RL96A-4816, a Schunk PKL 160 + RL96A-3613 pallet, Lang Makro-Grip 125 + jaw, 5th Axis V562X, V510X and V510X-NJ + V5 dovetail jaw.

## Tests
`python -m unittest discover tests` (no Fusion needed: orientation, stock, dovetail, layout, library).

## License
MIT, see [LICENSE](LICENSE). Forefront Manufacturing's notice is in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
