# Working on QuickStack together

**LathenMill/QuickStack `main` is the one official version.** Everyone installs from it and
every change goes back into it through a pull request. If it isn't merged into main, it isn't
QuickStack yet.

## Setting up (once)
1. Fork LathenMill/QuickStack on GitHub, then clone your fork.
2. Add the official repo as `upstream`:
   `git remote add upstream https://github.com/LathenMill/QuickStack`
3. Keep your fork's `main` exactly like upstream's. Don't do work on it.

## Making a change
1. **Start from the latest main.**
   ```
   git checkout main
   git pull upstream main
   git push origin main
   git checkout -b short-name-of-change
   ```
2. **One change per branch** (one feature or one fix). Small pull requests get reviewed and
   merged quickly; a big one sits and goes stale.
3. **Bump the version** if the add-in changes (anything in `qs/`, `help/`, `resources/`,
   `QuickStack.py`, the manifest). Set the same number in all three:
   `QuickStack.manifest`, `qs/__init__.py`, and the title line of `INSTALL.md`.
   Patch (0.43.**3**) for fixes and small features, minor (0.**44**.0) for a new command or kind
   of workholding. Docs, tests and tools alone don't need a bump.
4. **Commit message**: `0.x.y What changed, in plain shop words` (one line).
5. **Check before pushing**:
   ```
   python3 -m unittest discover -s tests
   python3 tools/check_version.py --base upstream/main
   ```
   For anything that touches Fusion (`qs/fusion_*.py`), also try it in Fusion: Stop then Run the
   add-in.
6. **Push your branch and open a pull request** into LathenMill/QuickStack `main`. Say what it
   does and how you checked it.

## When the checks fail
Every pull request runs the tests automatically (the **Tests** check on the pull request).
- **"Version is not newer than main"**: someone else's change merged first and took your number.
  Update your branch and take the next number:
  ```
  git fetch upstream
  git rebase upstream/main
  # set the next free version in the three files, then
  git push --force-with-lease
  ```
- **"Version numbers do not match"**: one of the three files has a different number.
- **A test failed**: run the tests on your computer, fix, push again.

## Merging and releases
- Only merge when the **Tests** check is green.
- When main gets a new version, a **release** is made automatically: tag `v0.x.y` and a
  `QuickStack-0.x.y.zip` under Releases. **Install from that zip** (see INSTALL.md), never from
  someone's copied folder. That way everyone can tell exactly which version a computer has.

## Repo settings (owner, once)
In GitHub > Settings > Branches, add a rule for `main`:
- Require a pull request before merging
- Require status checks to pass: **test**
- Don't allow force pushes

## License
QuickStack is under the MIT License (LICENSE). By opening a pull request you agree that your change is
under it too.
