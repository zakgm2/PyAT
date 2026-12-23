"""
plot/section_pick.py
--------------------
Dragging across a graph to mark a stretch of time: what "Select on graph" does in the baseline windows (analysis/baseline.py). One at a time (ctx.section_pick);
Esc, or the button that started it, ends it.

    pick_on_axes(ctx, canvas, ax, picked, cancelled)     on a matplotlib figure of an analysis window (Event PETH's trace)
    pick_on_recording(ctx, picked, cancelled)            on the recording's plot, whichever plot engine draws it
    cancel_pick(ctx)                                     ends the one under way; True if there was one

picked(start, end) gets the stretch's ends in the graph's own x units (start < end) once the mouse has been let go. A click that drags nowhere is not a
stretch: the pick goes on.
"""

from matplotlib.widgets import SpanSelector
from PyQt6 import sip
from PyQt6.QtCore import Qt, QTimer

SPAN_FACE = "#ffd54f"


class _Pick:
    on_recording = False                 # whether it is the recording's plot that is dragged (its own clicks and zoom drag stand aside meanwhile)
    pyqtgraph = False                    # whether the drag comes from the PyQtGraph plot (plot/pg_engine.py hands it to `drag`)

    def __init__(self, ctx, picked, cancelled):
        cancel_pick(ctx)
        self.ctx, self._picked, self._cancelled = ctx, picked, cancelled
        self.done = False
        ctx.section_pick = self

    def cancel(self):
        if self.done:
            return
        self._end()
        if self._cancelled is not None:
            self._cancelled()

    def finish(self, a, b):
        """The mouse was let go with a stretch from a to b, either way round."""
        if self.done or a == b:
            return
        start, end = sorted((float(a), float(b)))
        self._end()
        QTimer.singleShot(0, lambda: self._picked(start, end))          # after the mouse event is done with: picked() opens a window

    def _end(self):
        self.done = True
        if self.ctx.section_pick is self:
            self.ctx.section_pick = None
        self._remove()

    def _remove(self):
        pass


class _AxesPick(_Pick):
    """A drag across a matplotlib Axes."""

    def __init__(self, ctx, canvas, ax, picked, cancelled):
        super().__init__(ctx, picked, cancelled)
        self.canvas = canvas
        self.selector = None
        canvas.setCursor(Qt.CursorShape.SizeHorCursor)
        self.move_to(ax)

    def move_to(self, ax):
        """Takes the drag up on `ax`: the figure was drawn again, with new axes."""
        if self.done:
            return
        self._drop_selector()
        self.selector = SpanSelector(ax, self.finish, "horizontal", useblit=True, button=1,
                                     props=dict(facecolor=SPAN_FACE, edgecolor="black", alpha=0.35))

    def _drop_selector(self):
        if self.selector is not None:
            self.selector.set_active(False)
            self.selector.disconnect_events()
            self.selector = None

    def _remove(self):
        self._drop_selector()
        if not sip.isdeleted(self.canvas):
            self.canvas.unsetCursor()
            self.canvas.draw_idle()


class _RecordingPick(_AxesPick):
    """A drag across the recording's plot (matplotlib engine): the zoom rectangle and the hover marker stand aside meanwhile (plot/interaction.py)."""
    on_recording = True

    def __init__(self, ctx, picked, cancelled):
        cancel_pick(ctx)                                                # (before the zoom drag is switched off: ending an earlier pick switches it on)
        ctx.rect_selector.set_active(False)
        super().__init__(ctx, ctx.canvas, ctx.ax, picked, cancelled)

    def _remove(self):
        super()._remove()
        ctx = self.ctx

        def _zoom_again():                                              # on the next tick: the zoom's own handler must not see the release that ended this
            if ctx.section_pick is not None and ctx.section_pick.on_recording:
                return
            from . import interaction
            ctx._rect_dragging = False
            ctx.rect_selector.clear()
            ctx.rect_selector.set_active(True)
            if ctx.cache is not None:
                interaction._refresh_hover_bg(ctx)

        QTimer.singleShot(0, _zoom_again)


class _PgPick(_Pick):
    """A drag across the recording's plot (PyQtGraph engine)."""
    on_recording = True
    pyqtgraph = True

    def __init__(self, ctx, picked, cancelled):
        super().__init__(ctx, picked, cancelled)
        self.region = None
        ctx.pg_widget.setCursor(Qt.CursorShape.SizeHorCursor)

    def drag(self, start, now, finished):
        """A left drag on the plot, from x `start` to x `now`; `finished` once the button is let go."""
        import pyqtgraph as pg

        if self.done:
            return
        if self.region is None:
            self.region = pg.LinearRegionItem(values=(start, start), movable=False, brush=pg.mkBrush(255, 213, 79, 90))
            self.region.setZValue(20)
            self.ctx.pg_plot_item.addItem(self.region, ignoreBounds=True)
        self.region.setRegion(sorted((float(start), float(now))))
        if finished:
            self.finish(start, now)

    def _remove(self):
        if self.region is not None:
            self.ctx.pg_plot_item.removeItem(self.region)
            self.region = None
        self.ctx.pg_widget.unsetCursor()


def pick_on_axes(ctx, canvas, ax, picked, cancelled=None):
    return _AxesPick(ctx, canvas, ax, picked, cancelled)


def pick_on_recording(ctx, picked, cancelled=None):
    if ctx.settings.get("plot_engine") == "pyqtgraph":
        return _PgPick(ctx, picked, cancelled)
    return _RecordingPick(ctx, picked, cancelled)


def cancel_pick(ctx):
    pick = getattr(ctx, "section_pick", None)
    if pick is None:
        return False
    pick.cancel()
    return True
