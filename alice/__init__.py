"""ALICE: Artificial Logic and Intelligence Computation Engine."""

import sys as _sys

__version__ = "0.10.0"

if _sys.platform == "win32":
    # Before anything starts a process: console children of the console-less core must not pop up a window (#992).
    from alice import winconsole as _winconsole

    _winconsole.install()
