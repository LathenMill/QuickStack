"""Check QuickStack's version number.

    python3 tools/check_version.py                 # the three files agree
    python3 tools/check_version.py --base origin/main
                                                   # ...and the version is newer than on that branch
    python3 tools/check_version.py --print         # print the version and stop

The version lives in three places and they must match:
QuickStack.manifest ("version"), qs/__init__.py (__version__), INSTALL.md (title line).
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(rel, ref=None):
    if ref is None:
        return (ROOT / rel).read_text(encoding='utf-8')
    return subprocess.run(['git', 'show', f'{ref}:{rel}'], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout


def versions(ref=None):
    found = {}
    found['QuickStack.manifest'] = json.loads(_read('QuickStack.manifest', ref)).get('version')
    m = re.search(r"__version__\s*=\s*['\"]([^'\"]+)['\"]", _read('qs/__init__.py', ref))
    found['qs/__init__.py'] = m.group(1) if m else None
    m = re.search(r'^#\s*Installing QuickStack\s+(\S+)', _read('INSTALL.md', ref), re.M)
    found['INSTALL.md'] = m.group(1) if m else None
    return found


ADDIN_PATHS = ('qs/', 'help/', 'resources/', 'QuickStack.py', 'QuickStack.manifest')


def addin_changed(ref):
    """True when anything the add-in ships changed since ref (docs, tests, tools don't count)."""
    out = subprocess.run(['git', 'diff', '--name-only', f'{ref}...HEAD'], cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout.split()
    return any(f.startswith(ADDIN_PATHS) for f in out)


def as_tuple(v):
    return tuple(int(p) for p in v.split('.'))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', help='git ref to compare against (e.g. origin/main)')
    ap.add_argument('--print', action='store_true', help='print the version and exit')
    args = ap.parse_args(argv)

    found = versions()
    values = set(found.values())
    if None in values or len(values) != 1:
        print('Version numbers do not match:')
        for f, v in found.items():
            print(f'  {f}: {v}')
        print('Set the same version in all three files.')
        return 1
    version = values.pop()
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        print(f'Version {version!r} is not in the form 0.x.y')
        return 1
    if args.print:
        print(version)
        return 0

    if args.base:
        base = versions(args.base)['qs/__init__.py']
        if not addin_changed(args.base):
            print(f'Version {version}: OK (add-in not changed, no bump needed)')
            return 0
        if base and as_tuple(version) <= as_tuple(base):
            print(f'Version {version} is not newer than {args.base} ({base}).')
            print('Someone else probably took that number. Update your branch from main and '
                  'bump to the next free version (see CONTRIBUTING.md).')
            return 1
        print(f'Version {version} (base {base}): OK')
    else:
        print(f'Version {version}: OK')
    return 0


if __name__ == '__main__':
    sys.exit(main())
