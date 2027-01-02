# Installing QuickStack 0.60.0

## 1. Install the add-in
1. Download `QuickStack-(version).zip` from the
   [latest release](https://github.com/LathenMill/QuickStack/releases/latest), under *Assets*, and unzip it
   so the folder is at
   `%appdata%\Autodesk\Autodesk Fusion 360\API\AddIns\QuickStack`
   (Mac: `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/QuickStack`).
2. In Fusion: **Utilities > Add-Ins > Scripts and Add-Ins > Add-Ins**, select **QuickStack**,
   click **Run**, and tick **Run on Startup**.
3. A **QUICKSTACK** tab appears in the Design and Manufacture workspaces.

Updating later: click **Check for Updates** in the **Set up** group on the QUICKSTACK tab. It lists what changed and
installs it. Older than 0.60.0, or it can't install? Unzip over the folder, then click **Reload** in the same group.
No Reload button (older than 0.58.4)? Use Stop and Run in Scripts and Add-Ins that one time.

Don't install it in `Documents/QuickStack`: that folder holds your library, settings and offline
fixtures, and replacing the add-in folder would take them with it (QuickStack warns if it finds
itself there). Only share the zip from a release, never a copy of your installed folder.

## 2. Settings (once)
Settings is in the **Set up** group on the QUICKSTACK tab. Both of these are on its **Folders** tab.
- **Where jobs are saved**: tick *On this computer (never the cloud)* and choose a folder, or open your Fusion jobs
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

**Stack.** Machine, plate position and rotation, vise, jaws, seat. *Check* at the bottom must
say Ready to save.

## 4. Run a job
1. **New Job**: pick a STEP. **Build Job** then opens by itself.
2. **Build Job**: click a flat *Face* (sitting down on the jaws or pointing up) and an edge for *X along*,
   pick the *OP 1 stack* (it sets the machine too), check the stock size, then click **Build**.

You get the stock, the workholding and these setups, saved to your jobs folder:
- **Prep**, only on dovetail stacks: the dovetailed stock cut from the raw block, upside down.
- **OP 1**: part, stock, fixtures, and the WCS and work offset from the machine (the part's top center and G54
  unless you change them).
- **OP 2** up to **OP 6**, only if you raise *Setups* in Build Job. A new job starts with OP 1 only; change that in
  Settings > Defaults. Each one takes its stock from the setup before it.

A setup has toolpaths only if you pick a *Template* for it, and they're generated when you say so. If OP 2 holds
the part in soft jaws, run **Soft Jaws** next. Then program the rest in Manufacture as usual.

**Help** in the **Each job** group explains every button.

## Notes
- Library files live in a Fusion hub; inserting them needs the job in the same hub.
- If something fails, the message says which step and why. The **Problems** tab in Help lists what to do.
