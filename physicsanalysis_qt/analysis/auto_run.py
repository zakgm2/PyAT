"""
analysis/auto_run.py
--------------------
An analysis window computes again by itself when what it is asked for changes: there is no button to press. Changes that follow one another
closely (ticking several events, "All") make one run, and one that comes while the engine is still at work is run once that is done, with what
the window asks for by then.
"""

from PyQt6.QtCore import QObject, QTimer
from PyQt6.QtWidgets import QPushButton

from .baseline import engine_busy

DELAY_MS = 400


def enter_presses_nothing(window):
    """Enter in a field of `window` finishes the field and no more: a dialog would otherwise press one of its buttons for it ("All", "Close")."""
    for button in window.findChildren(QPushButton):
        button.setAutoDefault(False)
        button.setDefault(False)


class AutoRun(QObject):
    """`changed()` on every change; `run()` is called once things have been quiet for `delay_ms` and the engine is free."""

    def __init__(self, window, ctx, run, delay_ms=DELAY_MS):
        super().__init__(window)
        self.ctx, self._run = ctx, run
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(delay_ms)
        self._timer.timeout.connect(self._due)
        window.finished.connect(lambda *_: self._timer.stop())          # (a closed window asks for nothing)

    def changed(self):
        self._timer.start()

    def pending(self):
        return self._timer.isActive()

    def flush(self):
        """What is waiting is run now (nothing if nothing is)."""
        if self._timer.isActive():
            self._timer.stop()
            self._due()

    def _due(self):
        if engine_busy(self.ctx):                                       # something is still running: after it
            self._timer.start()
            return
        self._run()
