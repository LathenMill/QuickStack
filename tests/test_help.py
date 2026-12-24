"""help/index.html: links, ids and icons hold together, and every button has a section."""
import ast
import glob
import os
import re
import unittest
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, 'help', 'index.html')
VOID = {'meta', 'img', 'input', 'br', 'link', 'hr'}
# Icon folder of each button -> where the help explains it (Turn and Flip are Orient Part's own buttons).
NOT_COMMANDS = {'help', 'flip', 'turn_l', 'turn_r'}


class _Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.ids, self.links, self.images, self.sections, self.open, self.bad = [], [], [], {}, [], []
        self.loose = []          # sections and parts with no id
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag not in VOID:
            self.open.append((tag, a))
        if 'id' in a:
            self.ids.append(a['id'])
        if tag == 'a':
            self.links.append(a.get('href', ''))
        if tag == 'details' and not a.get('id'):
            self.loose.append(self.getpos())
        if tag == 'img':
            self.images.append(a['src'])
            sec = [x for t, x in self.open if t == 'details']
            self.sections[a['src'].split('/')[-2]] = sec[-1].get('id') if sec else None

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if not self.open or self.open[-1][0] != tag:
            self.bad.append((tag, self.getpos()))
        else:
            self.open.pop()


class Help(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(PAGE, encoding='utf-8') as f:
            cls.text = f.read()
        cls.page = _Page(cls.text)

    def test_tags_are_closed(self):
        self.assertEqual(self.page.bad, [])
        self.assertEqual(self.page.open, [])

    def test_ids(self):
        self.assertEqual(len(self.page.ids), len(set(self.page.ids)))
        self.assertEqual(self.page.loose, [], 'every section and part needs an id to link to')

    def test_links_go_somewhere(self):
        for href in self.page.links:
            self.assertTrue(href.startswith('#') and href[1:] in self.page.ids, href)

    def test_icons_exist(self):
        for src in self.page.images:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, 'help', src)), src)

    def test_every_button_has_a_section(self):
        buttons = {d for d in os.listdir(os.path.join(ROOT, 'resources'))
                   if os.path.isdir(os.path.join(ROOT, 'resources', d))} - NOT_COMMANDS
        self.assertEqual(buttons - {k for k, v in self.page.sections.items() if v}, set())

    def test_nothing_loaded_from_the_internet(self):
        self.assertIsNone(re.search(r'(src|href)="https?:', self.text))

    def test_labels_are_the_dialogs_own(self):
        """Names the help tells people to look for that have been renamed before."""
        code = set()
        for f in glob.glob(os.path.join(ROOT, 'qs', '*.py')):
            with open(f, encoding='utf-8') as fh:
                code |= {n.value for n in ast.walk(ast.parse(fh.read()))
                         if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        for label in ('Jaw gap', 'Jaw cut', 'Sits on', 'Last X along', 'Range above is for', 'Each jaw gets (mm)',
                      'Stock Top Center', 'Pallet Top Center', 'Model Top Center', 'Model Bottom Center', 'Set in Machine', 'Stock Bottom Center',
                      'Yes, after Build', "No, I'll click Generate", 'Save fixtures for offline',
                      'Part depth in the jaws', 'Jaw gap when cutting', 'Sections through the depth',
                      'Check fit after saving', 'Show in 3D after saving', 'Picture from this view',
                      'Relative size box', 'Fixed size box', 'From solid', 'Jaws mount on'):
            self.assertIn(label, code, 'renamed in the add-in: change the help too')
            self.assertIn(label, self.text, 'not in the help')


if __name__ == '__main__':
    unittest.main()
