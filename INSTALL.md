# Installing QuickStack 0.44.0

## 1. Install the add-in
1. Unzip so the folder is at
   `%appdata%\Autodesk\Autodesk Fusion 360\API\AddIns\QuickStack`
   (Mac: `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/QuickStack`).
2. In Fusion: **Utilities > Add-Ins > Scripts and Add-Ins > Add-Ins**, select **QuickStack**,
   click **Run**, and tick **Run on Startup**.
3. A **QUICKSTACK** tab appears in the Design workspace.

Updating later: unzip over the folder, then Stop and Run the add-in.

Don't install it in `Documents/QuickStack`: that folder holds your library, settings and offline
fixtures, and replacing the add-in folder would take them with it (QuickStack warns if it finds
itself there). Only share the zip from a release or GitHub, never a copy of your installed folder.

## 2. Settings (once)
Settings is in the **Set up** dropdown on the QUICKSTACK tab.
- **Where jobs are saved**: tick *On this computer* and choose a folder, or open your Fusion jobs
  folder in the Data Panel and click *Use the folder open in the Data Panel*.
- **Where the library is kept**: *In Fusion* (a hub folder every computer can reach), or on disk
  with **Choose disk folder…** (pick a synced OneDrive/SharePoint folder to share it). When two
  computers edit it, each save merges the other's changes in (if both changed the same entry, the
  later save wins). A computer that joins a library already in Fusion keeps the shared version of any
  entry both have; its own old library is saved next to the copy as a backup.

## 3. Build your library
Every library entry points at a design in **your own** Fusion hub, so the library is built per
person/company.

**Workholding.** For each plate, vise and jaw:
- If you were sent rigged `.f3d` files: upload them to your hub, open each, click **Register**.
- From a vendor STEP: open it, delete the parts that aren't this piece, ground what's left,
  then click **Rig**: pick the type, a face pointing up, an edge along X, and the locations it
  asks for. Save, then say Yes when Rig offers **Register**. (tools/RigFixture still does the known models in one click.)
- Give a vise and its jaws the **same jaw type** text. Set dovetail jaws' How it grips to
  *5th Axis vise dovetail*.

**Machine.** Name, the plates on it, and stock sizing (per side, top, bottom, round-up).

**Stack.** Machine, plate position and rotation, vise, jaws, seat. The check at the bottom must
say Ready to save.

## 4. Run a job
**New Job** > pick a STEP > orient it (face down or up, edge along X, turn/flip) > pick machine
and stack > OK. You get the stock, the stack, and the setups (no toolpaths): **Prep** on dovetail stacks
(dovetailed stock from the raw block, upside down), **Op 1** (part, stock, fixtures, WCS from
Settings > Defaults, the part's top centre to start with) and **Op 2** (part flipped, stock from Op 1), saved to your jobs folder.

## Notes
- Library files live in a Fusion hub; inserting them needs the job in the same hub.
- If something fails, the message says which step and why. `op1_parameters.txt` is written next
  to the library only when an Op 1 setting didn't take.
