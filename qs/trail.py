"""Breadcrumb log that survives a Fusion crash: each step is written and flushed before it runs,
so after a crash the last line names the step that took Fusion down."""

import datetime
import os

PATH = os.path.join(os.environ.get('TEMP') or os.environ.get('TMPDIR') or os.path.expanduser('~'),
                    'QuickStack_orient.log')


KEEP_UNTIL = [None]


def keep(minutes=30):
    """Append instead of starting a new log for a while: New From Job's lines (what it found in the
    parent) stay in the same log as the New Job and Orient runs it leads into."""
    KEEP_UNTIL[0] = datetime.datetime.now() + datetime.timedelta(minutes=minutes)


def start(title):
    mode = 'w'
    if KEEP_UNTIL[0] is not None and datetime.datetime.now() < KEEP_UNTIL[0]:
        mode = 'a'
    try:
        from . import __version__
        title = '{}  (QuickStack {})'.format(title, __version__)
    except Exception:
        pass
    try:
        with open(PATH, mode, encoding='utf-8') as f:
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
