"""Every Fusion API name QuickStack uses must exist in Fusion's own API files.

A misspelled name inside a try/except looks like a normal answer: 'isOffline' (it's isOffLine) made
QuickStack think Fusion was never offline. This reads the API files Fusion installs, so it's skipped
where Fusion isn't installed (GitHub)."""

import ast
import builtins
import glob
import importlib
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Wrong names already in the code, to be fixed on their own. Don't add new ones: fix the name.
KNOWN_WRONG = {
    ('fusion_manage.py', 'isCancelButtonVisible'),      # Command has no such property: does nothing
}


def api_folder():
    """The adsk Python files of the newest Fusion on this computer, or None."""
    local = os.environ.get('LOCALAPPDATA') or ''
    found = []
    for pattern in (
            os.path.expanduser('~/Library/Application Support/Autodesk/webdeploy/production/*/'
                               'Autodesk Fusion*.app/Contents/Api/Python/packages/adsk/core.py'),
            os.path.join(local, 'Autodesk', 'webdeploy', 'production', '*', 'Api', 'Python', 'packages',
                         'adsk', 'core.py') if local else ''):
        found += glob.glob(pattern) if pattern else []
    return os.path.dirname(max(found, key=os.path.getmtime)) if found else None


def parse(path):
    with open(path, 'r', encoding='utf-8') as f:
        return ast.parse(f.read())


def api_names(folder):
    """Every class, method, property and enum value name in Fusion's API, plus its modules."""
    names = set()
    for path in glob.glob(os.path.join(folder, '*.py')):
        names.add(os.path.splitext(os.path.basename(path))[0])
        for n in ast.walk(parse(path)):
            if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                names.add(n.name)
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    if isinstance(t, ast.Attribute):
                        names.add(t.attr)                    # Application.isOffLine = property(...)
                    elif isinstance(t, ast.Name):
                        names.add(t.id)
    return names


def own_names(trees):
    """Names QuickStack defines itself: functions, classes, variables, and what it sets on self or
    on its own functions and classes."""
    names = set()
    for tree in trees:
        ours = {'self'} | {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                names.add(n.name)
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                names.add(n.id)
            elif isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store) and \
                    isinstance(n.value, ast.Name) and n.value.id in ours:
                names.add(n.attr)                            # not self.cmd.x: that's Fusion's
    return names


def python_names(trees):
    """Names from Python itself: the built-in types and the standard modules the files import."""
    names = set()
    for v in vars(builtins).values():
        if isinstance(v, type):
            names |= set(dir(v))
    modules = {'io'}
    for tree in trees:
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                modules |= {a.name for a in n.names if a.name.split('.')[0] not in ('adsk', 'qs')}
    for name in modules:
        mod = importlib.import_module(name)
        names |= set(dir(mod))
        for v in vars(mod).values():
            if isinstance(v, (type, type(os))):              # its classes, and modules like os.path
                names |= set(dir(v))
    return names


def used_names(tree):
    """[(name, line)] read or set on some object, getattr(x, 'name') and hasattr included."""
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute):
            out.append((n.attr, n.lineno))
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and \
                n.func.id in ('getattr', 'hasattr', 'setattr') and len(n.args) > 1 and \
                isinstance(n.args[1], ast.Constant) and isinstance(n.args[1].value, str):
            out.append((n.args[1].value, n.lineno))
    return out


FOLDER = api_folder()


@unittest.skipIf(FOLDER is None, 'Fusion is not installed here, so its API names can\'t be checked')
class ApiNames(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = api_names(FOLDER)
        cls.trees = {p: parse(p) for p in glob.glob(os.path.join(ROOT, 'qs', '*.py')) +
                     [os.path.join(ROOT, 'QuickStack.py')]}
        cls.fine = cls.api | own_names(cls.trees.values()) | python_names(cls.trees.values())

    def unknown(self, tree):
        return [(name, line) for name, line in used_names(tree) if name not in self.fine]

    def test_every_name_exists(self):
        bad = []
        for path, tree in sorted(self.trees.items()):
            base = os.path.basename(path)
            if not (base.startswith('fusion_') or base == 'QuickStack.py'):
                continue                                     # no adsk in the others
            for name, line in self.unknown(tree):
                if (base, name) in KNOWN_WRONG:
                    continue
                near = sorted(n for n in self.api if n.lower() == name.lower())
                bad.append('{}:{} {}{}'.format(base, line, name,
                                               ' (did you mean {}?)'.format(', '.join(near)) if near else ''))
        self.assertEqual(bad, [], 'not in Fusion\'s API:\n' + '\n'.join(bad))

    def test_catches_the_offline_misspelling(self):
        old = 'def f(app):\n    try:\n        return app.isOffline\n    except Exception:\n        return False\n'
        self.assertEqual(self.unknown(ast.parse(old)), [('isOffline', 3)])
        self.assertEqual(self.unknown(ast.parse(old.replace('isOffline', 'isOffLine'))), [])

    def test_names_set_on_our_own_things_are_ours(self):
        tree = ast.parse('def run():\n    pass\nrun.qs_mark = 1\ncmd.qs_typo = 1\nself.qs_mine = 1\n')
        self.assertEqual(own_names([tree]), {'run', 'qs_mark', 'qs_mine'})


if __name__ == '__main__':
    unittest.main()
