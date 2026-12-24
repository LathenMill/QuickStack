# QuickStack: notes for Claude

QuickStack is a Fusion add-in (Python, `adsk` API) that turns a customer STEP into a programmed-ready
job: the part oriented, stock sized, a saved workholding stack placed and jointed, and Prep / Op 1 /
Op 2 setups. README.md lists the commands and the FM_ joint-origin naming; help/index.html is the
user guide.

## Who it's for
QuickStack must be easy to use for someone who is NOT using Claude. When something is confusing,
fix it in the add-in: clear labels, sensible defaults, warnings in the dialog, the "What to click"
text in Rig, tooltips. Update help/index.html (and README.md if a command or joint origin changes)
in the same change. Write UI text in plain shop-floor words, short, no jargon.

## Layout
- `qs/*.py` without a `fusion_` prefix (names, rig, xform, library, orient, ops, plan, prep, softjaw,
  newfrom, config_file, defaults, trail): pure Python, no `adsk`. Put the logic here so it can be unit tested.
- `qs/fusion_*.py`: the commands and dialogs (Fusion API). Not covered by the unit tests, so keep
  them thin and check them in Fusion.
- `names.py` owns every FM_ name and `validate()`; `rig.py` turns Rig picks into frames;
  `xform.py` (`layout`, `layout_stack`) places a stack; `library.py` is library.json.
- `tests/`: unittest. `tools/`: `make_icons.py`, and `RigFixture/`, the old standalone script with
  hard-coded presets for specific files (Rig replaced it).

## Checks before saying something is done
- `python3 -m unittest discover -s tests` (all must pass)
- `for f in qs/*.py; do python3 -m py_compile $f; done`
- For geometry changes, add a test with real numbers (the KSC3 frames in tests/test_adapter.py and
  tests/test_rig.py are good fixtures), and where possible compare whole `xform.layout` results.

## Versions, commits, pushing
- Every commit bumps the version in all three: `QuickStack.manifest`, `INSTALL.md` (title line),
  `qs/__init__.py`. Patch bump for fixes and small features, minor for a new kind or command.
  A commit that doesn't change the add-in (e.g. only CLAUDE.md) keeps the current version.
- Commit message: `0.x.y Short description of what changed for the user` (one line, no prefix).
- Commit only when the user says to (e.g. "commit it"). Push only when they say "push it", and
  then `git push origin main` (origin = the user's fork). Never push to `upstream`.
- Don't commit `.DS_Store` or `.vscode/`.

## Units and frames
- Internal units are cm. Frames are 4x4 row-major lists with the translation in column 3
  (`Matrix3D.asArray()` order). Vendor files are often Y-up: never assume Z-up in a file.
- Joint origins: Z up as the thing sits in use. Vise seats point X toward the vise centre; a jaw's
  FM_Bolt X points toward its grip; a carrier's X points out of its jaw face.
- Read a joint origin's frame with `jo.transform` (as `fusion_stack.frames_of` does), not
  `jo.geometry`: its axis vectors don't match the frame QuickStack uses.

## Fusion API behaviour to remember
- Fusion loads the add-in straight from this repo folder. Code changes take effect after
  Stop then Run in Scripts and Add-Ins (QuickStack.py drops cached `qs.*` modules). Tell the user
  when a change needs that.
- One entity can be selected in only one selection input of a dialog. Design around it (e.g.
  Up taken from the top face) instead of asking for the same face twice.
- Hidden selection inputs still enforce their minimum count: set limits to 0 when hiding.
- There's no API for the dialog's label-column width; put labels above fields if they get cut off.
- A document can't be opened reliably from inside a command: queue a custom event and do it after
  the dialog closes (`fusion_preview.queue`).
- Cloud files can't be inserted into an unsaved design, so previews (and offline / soft-jaw
  copies) are body copies: geometry only, no appearances. That's expected.
- `cam.setups.add` fails with "3 : Setup creation failed" unless `stockMode` is set on the
  SetupInput, even though it already reads Relative box (Fusion 2707). Make inputs with
  `fusion_setup._setup_input`, and set the real stock after the setup exists.
- After a Fusion API call fails, the next API call (even `ui.messageBox`) raises the same error.
  Call `fusion_setup.clear_api_error()` before carrying on.
- Work queued for after a dialog closes (`fusion_setup.queue_call` / `queue_fixtures` / `queue_last`):
  Fusion can still report the command as open when the event arrives. Don't give up after a few
  tries: `_tick` fires the event again every second until the queues are empty. Work left in a queue
  turned up in a later run as "You switched to another document". A command that queues work runs
  its execute inside `fusion_setup.executing()`.
- Manufacture works on its own copy of the job. Pieces an add-in moves while Manufacture is the active
  workspace don't reach that copy: setups read the new position, but operations use the old one
  (toolpaths at the old height still marked valid, 3D ones fail with "Model is empty"). Switching to
  Design and back updates it (checked in Fusion). `fusion_setup._refresh_cam` does that before any
  queued setup work or toolpath generation.
- A CAM choice parameter's `value.value` can be stale after it's set: `wcs_origin_mode` set to
  'point' still reads the orientation's 'coordinateSystem', even through a fresh lookup, while
  `expression` reads `'point'`. Read choices with `fusion_setup._current` (a plain quoted
  expression first). CadObject parameters read back as a `BaseVector` (iterate it, no `.item()`),
  with a different entityToken and a 'CAM Component:1+<doc>:1+' path prefix
  (`fusion_setup._same_joint_origin`).
- A bare body moved into a component from the root (`BRepBody.moveToComponent`) loses face / edge
  picks in a command once the preview moves that occurrence: the pick turns into the whole
  BRepBody, and OK then closes the dialog without firing execute (no error). New Job "work in it"
  first gives each top-level body its own component (`BRepBody.createComponent`) and moves that
  occurrence instead. Orient still maps a body pick's click point back through the preview's
  transform (`OrientController._body_pick_item`) so validation doesn't fail.
- `ops.py` owns the op count (OP 1 .. OP 6, a new job starts with 1) and how OP 2+ hold the part
  (`held_pose`: which side sits down, Turn in quarter turns; Face I pick or an X along edge:
  `face_axes` + `held_point`, with the part measured along those axes by Orient's `_extents`, the
  face and edge saved in part space). OP 1 top down without a turn must stay exactly
  `xform.flipped_frame`, so existing OP 2 stacks are kept on re-orient. Soft Jaws only handles that pose.
- A face picked in a dialog, read again after execute has changed the model (part jointed, stacks
  placed), gives a wrong direction. Read picks once at the start of execute (Orient freezes each
  op's Face and X along in `_picks_frozen`). A saved X along is used while that op's
  Last X along box is ticked (it shows only when the X along box is empty).
- Don't put saved picks back in a dialog's selection boxes with `addSelection`. In commandCreated it
  isn't valid (the pick lands in the first box that takes it). In activate it lands in the box
  named, but Fusion keeps all a dialog's picks in one list (`ui.activeSelections`), and when an
  empty box gets focus it copies matching picks from that list: OP 1's empty Face and X along took
  OP 2's face and edge. Use the saved value with a tick box instead.
- A setup's WCS orientation 'Coordinate system' pins the origin to that coordinate system's origin
  (a model / stock box point is ignored). For axes not square to the job (a stack tilted onto an
  angled face) use 'Z axis & X axis' with flat faces whose normals run along them
  (`fusion_setup._orient_faces`), as you would pick by hand, or a straight edge along it: an edge
  as a WCS axis points from its start vertex to its end vertex, Flip reverses it (checked in Fusion).
- Setups are found by name ignoring case and spaces (`fusion_setup.find_setup`): QuickStack names
  them 'OP 1' / 'OP 2' since 0.41, older jobs have 'Op 1' / 'Op 2'.
- Startup log: `$TMPDIR/QuickStack_startup.log`. Step log for New Job / Orient (last step before a
  failure or crash): `$TMPDIR/QuickStack_orient.log`.

## Checking in Fusion (Fusion MCP)
- Use read-only scripts to inspect files (`readOnly: true`); don't save documents unless asked.
- Check a stack fits: run `sys.modules['qs.fusion_preview'].show(stack_id, opening_cm)` (builds it
  in a new unsaved design), then `design.analyzeInterference` over all bodies with coincident faces
  excluded, and split each result into lumps. Bolts in tapped holes modelled at tap-drill size and
  lead screws through nuts are normal; a thin slab between a jaw and what it sits on is a rig error.
- When the user says a file is rigged, read its FM_ frames and run them through `xform.layout`
  before calling it right.
