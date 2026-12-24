"""A stand-in for the Fusion API, so the fusion_ modules can be tested without Fusion."""

import importlib
import sys
import types
import unittest
from unittest import mock


class _Module(types.ModuleType):
    """adsk.core / adsk.fusion / adsk.cam: any class name exists, as an empty class."""
    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        cls = type(name, (), {})
        setattr(self, name, cls)
        return cls


class FusionStandIn(unittest.TestCase):
    """load('fusion_setup') gives the module against the stand-in; self.boxes gets the messages."""
    def setUp(self):
        adsk = types.ModuleType('adsk')
        mods = {'adsk': adsk}
        for name in ('core', 'fusion', 'cam'):
            mods['adsk.' + name] = _Module('adsk.' + name)
            setattr(adsk, name, mods['adsk.' + name])
        adsk.doEvents = lambda: None
        self.boxes = []
        self.app = mock.MagicMock()
        self.app.userInterface.activeCommand = 'SelectCommand'
        self.app.userInterface.messageBox.side_effect = lambda text, *rest: self.boxes.append(text)
        adsk.core.Application = types.SimpleNamespace(get=lambda: self.app)
        # The Fusion modules are loaded against the stand-in and forgotten again afterwards.
        self.addCleanup(self._forget, set(sys.modules))
        self.put(mock.patch.dict(sys.modules, mods))
        self.adsk = adsk
        self.put(mock.patch.object(self.load('trail'), 'step'))

    def put(self, patch):
        got = patch.start()
        self.addCleanup(patch.stop)
        return got

    @staticmethod
    def load(name):
        return importlib.import_module('qs.' + name)

    @staticmethod
    def _forget(before):
        # sys.modules may be back already; `from . import fusion_x` finds the old one on the package.
        import qs
        for name in [m for m in sys.modules if m.startswith('qs.fusion_') and m not in before]:
            del sys.modules[name]
        for name in [n for n in vars(qs) if n.startswith('fusion_') and 'qs.' + n not in before]:
            delattr(qs, name)
