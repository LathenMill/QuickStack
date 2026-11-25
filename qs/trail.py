"""Breadcrumb log that survives a Fusion crash: each step is written and flushed before it runs,
so after a crash the last line names the step that took Fusion down."""

import datetime
import os

PATH = os.path.join(os.environ.get('TEMP') or os.environ.get('TMPDIR') or os.path.expanduser('~'),
                    'QuickStack_orient.log')


def start(title):
    try:
        from . import __version__
        title = '{}  (QuickStack {})'.format(title, __version__)
    except Exception:
        pass
    try:
        with open(PATH, 'w', encoding='utf-8') as f:
            f.write('{}  {}\n'.format(datetime.datetime.now().isoformat(timespec='seconds'), title))
    except Exception:
        pass


LAST = ['']


def step(msg):
    LAST[0] = msg
    try:
        with open(PATH, 'a', encoding='utf-8') as f:
            f.write('{}  {}\n'.format(datetime.datetime.now().isoformat(timespec='seconds'), msg))
            f.flush()
            os.fsync(f.fileno())
    except Exception:
        pass
