"""
ui/main_window.py
--------------------
Assembles the QMainWindow: toolbar, plot canvas (matplotlib and
PyQtGraph both built up front, stacked in a QStackedWidget so switching
engines in Options is instant), mouse/scroll/resize event wiring,
rectangle selector, status bar.
"""

from matplotlib.figure import Figure
from matplotlib.widgets import RectangleSelector
from PyQt6.QtCore import QMimeData, Qt, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QMenu, QPushButton, QSizePolicy, QStatusBar, QStackedWidget,
    QToolButton,
)

from ..app import citation, errorlog
from ..plot import interaction
from ..plot.canvas import PictureCanvas
from ..edit import undo
from ..app.background import cancel_running
from ..analysis.baseline import build_baseline_button, build_region_button
from ..loading.drop import install_drop
from ..plot.pg_engine import build_pg_widget, sync_pg_margins
from ..plot.section_pick import cancel_pick
from ..app.toasts import show_error, show_window_toast
from ..app.pipeline_dialog import open_pipeline_text
from ..app.update_check import local_version
from ..app.window_fit import fit_to_screen
from .toolbar import build_toolbar
from .edit_toolbar import build_edit_toolbar
from .workspace import RecordingTools, Workspace

FEEDBACK_URL = f"{citation.REPO_URL}/issues"
COFFEE_URL = "https://buymeacoffee.com/zakgm2"


def _widget_for_engine(ctx):
    engine = ctx.settings.get("plot_engine")
    if engine == "pyqtgraph":
        return ctx.pg_widget
    return ctx.canvas


class _PlotStack(QStackedWidget):
    """QStackedWidget that debounce-triggers a re-render on resize when
    the PyQtGraph engine is active, so its fonts stay scaled to the
    current widget size — matplotlib gets this for free via its own
    resize_event (see interaction.on_resize). Also keeps PyQtGraph's
    inset margins matched to matplotlib's subplot margins on every
    resize, so both engines frame their plot the same distance from
    the edges — the widget itself stays full size either way; only how
    much of it the axes/data occupy changes."""

    def __init__(self, ctx):
        super().__init__()
        self._ctx = ctx
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._replot)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        ctx = self._ctx
        if ctx.cache is None:
            return
        # Cheap margin + font sync on every tick (reuses the last measured
        # axis size, single pass, no flash-prone zero-margin probe, and no
        # touching line data) so the plot area and title/axis/legend text
        # track the widget size live and continuously during the drag,
        # matching how matplotlib's own canvas already redraws live. The
        # accurate two-pass reprobe + full data replot are debounced to
        # once after the drag settles, since both are more expensive.
        engine = ctx.settings.get("plot_engine")
        if engine == "pyqtgraph":
            from ..plot.pg_engine import pg_refresh_fonts
            pg_refresh_fonts(ctx)
        sync_pg_margins(ctx, reprobe=False)
        self._timer.start(150)

    def _replot(self):
        # Not a full pg_simple_plot() — this settle-tick only exists to
        # get an accurate (reprobe=True) margin/font pass once the drag
        # stops; pg_refresh_fonts already does that without touching line
        # data, markers, or view range. A full rebuild here was pure
        # overkill for that and paid for it with a one-frame flash on
        # every resize settle, including the layout reflow a fresh TDT
        # load triggers by revealing the Plot dropdown for the first time
        # — same class of bug pg_set_grid_visibility's docstring already
        # covers for grid toggles.
        ctx = self._ctx
        engine = ctx.settings.get("plot_engine")
        if engine == "pyqtgraph":
            from ..plot.pg_engine import pg_refresh_fonts
            pg_refresh_fonts(ctx)
        sync_pg_margins(ctx, reprobe=True)


def build_main_window(ctx):
    ctx.win = QMainWindow()
    try:
        version = local_version("physicsanalysis_qt")
    except Exception:
        version = None  # missing/unreadable pyproject.toml (e.g. a packaged build) — title still works without it
    title = "PyAT (Python Analysis Tool)" + (f" — v{version}" if version else "")
    ctx.win.setWindowTitle(title)
    # The main window may take most of the screen (95%, vs. a dialog's
    # 85%) — it's the app itself, not a pop-up over it.
    fit_to_screen(ctx.win, 1250, 850, max_width_frac=0.95, max_height_frac=0.95)

    central = QWidget()
    ctx.win.setCentralWidget(central)
    outer_layout = QHBoxLayout(central)
    outer_layout.setContentsMargins(0, 0, 0, 0)
    outer_layout.setSpacing(0)

    edit_toolbar = build_edit_toolbar(ctx)
    outer_layout.addWidget(edit_toolbar)

    right_column = QWidget()
    root_layout = QVBoxLayout(right_column)
    root_layout.setContentsMargins(0, 0, 0, 0)
    outer_layout.addWidget(right_column, stretch=1)

    toolbar = build_toolbar(ctx)
    root_layout.addWidget(toolbar)

    ctx.stacked_plot_widget = _PlotStack(ctx)

    _build_matplotlib_canvas(ctx)
    ctx.stacked_plot_widget.addWidget(ctx.canvas)

    build_pg_widget(ctx)  # sets ctx.pg_widget / ctx.pg_plot_item
    ctx.stacked_plot_widget.addWidget(ctx.pg_widget)

    ctx.stacked_plot_widget.setCurrentWidget(_widget_for_engine(ctx))
    sync_pg_margins(ctx)

    # The plot area is the workspace: the recording's plot is its first tab, and each analysis window opens as another along the bottom (ui/workspace.py).
    ctx.workspace = Workspace(ctx, ctx.stacked_plot_widget)
    root_layout.addWidget(ctx.workspace, stretch=1)
    ctx.data_listeners.append(lambda: QTimer.singleShot(0, ctx.workspace.check_basis))     # windows computed from a recording that went are closed
    ctx.data_listeners.append(lambda: cancel_pick(ctx))                                    # (a stretch being dragged is of what was on screen)
    ctx.recording_tools = RecordingTools(ctx.workspace)
    ctx.recording_tools.watch(*edit_toolbar.findChildren(QPushButton),
                              *(b for b in toolbar.findChildren(QPushButton) if b.text() in ("Reload", "Analysis")),
                              ctx.plot_signal_button)

    ctx.status_bar = QStatusBar()
    ctx.win.setStatusBar(ctx.status_bar)
    ctx.status_bar.showMessage("X: -- | Y: -- | Pt: --")
    ctx.status_bar.addPermanentWidget(build_region_button(ctx))
    ctx.status_bar.addPermanentWidget(build_baseline_button(ctx))
    ctx.status_bar.addPermanentWidget(_build_pipeline_button(ctx))
    ctx.status_bar.addPermanentWidget(_build_coffee_button())
    ctx.status_bar.addPermanentWidget(_build_citation_button(ctx))
    ctx.status_bar.addPermanentWidget(_build_feedback_button(ctx))

    # Drop a file or a folder anywhere on the window to open it, as the Open menu would (loading/drop.py).
    install_drop(ctx)

    # Ctrl+Z: undoes the last marker/splice edit (edit/undo.py), one step at a time — not a general
    # app-wide undo (Edit Attributes, Options, plot engine, etc. are untouched by it). Default
    # WindowShortcut context: a focused QLineEdit's own built-in text-undo still consumes Ctrl+Z
    # first, so this only fires when nothing is mid-edit.
    shortcut_undo = QShortcut(QKeySequence("Ctrl+Z"), ctx.win)
    shortcut_undo.activated.connect(lambda: _undo_last_action(ctx))

    # Esc: ends a stretch being dragged on a graph; else stops what the analysis engine is doing for the window (a long load, a
    # splice's dF/F re-fit, a group analysis) at its next progress report. Neither: nothing happens.
    shortcut_cancel = QShortcut(QKeySequence("Esc"), ctx.win)
    shortcut_cancel.activated.connect(lambda: cancel_pick(ctx) or cancel_running(ctx))

    return ctx.win


def _undo_last_action(ctx):
    if ctx.cache is None:
        return
    label = undo.undo(ctx)
    if label is None:
        show_error(ctx, "Nothing to undo.")
    else:
        errorlog.action("undo", what=label)
        show_window_toast(ctx, f"Undid: {label}")


def _build_pipeline_button(ctx):
    """Copy pipeline, in the status bar: the methods paragraph for the recording on screen — how it was processed, with the values chosen (Options →
    Pipeline options) and the software versions — to read, copy or save (app/pipeline_dialog.py)."""
    btn = QToolButton()
    btn.setText("Copy pipeline")
    btn.setToolTip("Copy pipeline — the methods paragraph for this recording: how it was processed, with the values chosen and the software versions")
    btn.setAutoRaise(True)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.clicked.connect(lambda: open_pipeline_text(ctx))
    ctx.btn_copy_pipeline = btn
    return btn


def _build_coffee_button():
    """Coffee icon in the status bar — opens the Buy Me a Coffee page in
    the user's browser, same open-external-link pattern as the feedback
    button below."""
    btn = QToolButton()
    btn.setText("☕")
    btn.setToolTip("Buy Me a Coffee")
    btn.setAutoRaise(True)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(COFFEE_URL)))
    return btn


def _leave_room_for_arrow(btn):
    """The Fusion style draws a menu button's drop-down arrow at the label's right edge, touching the last letter
    (or the icon); a little padding on that side keeps the two apart. A style sheet that sets only the padding
    leaves the style's own look (hover frame, pressed state) alone."""
    btn.setStyleSheet("QToolButton { padding-right: 10px; }")


def _build_feedback_button(ctx):
    """Bug icon in the status bar's bottom-right corner: a menu to save a problem report (what to send the
    developer when something goes wrong — see app/errorlog.py), open the error-log folder, or open the GitHub
    issues page in the user's browser."""
    btn = QToolButton()
    btn.setText("🐞")
    btn.setToolTip("Report a problem")
    btn.setAutoRaise(True)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    menu = QMenu(btn)
    menu.addAction("Save problem report…", lambda: errorlog.save_report_dialog(ctx.win))
    menu.addAction("Open error log folder", errorlog.open_log_folder)
    menu.addSeparator()
    menu.addAction("Send feedback on GitHub", lambda: QDesktopServices.openUrl(QUrl(FEEDBACK_URL)))
    btn.setMenu(menu)
    btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    _leave_room_for_arrow(btn)
    return btn


def _copy_citation(ctx, label, build, styled):
    """Puts this app's citation on the clipboard in one format, as plain text and, for the text styles, as
    rich text too (the title in italics, which a word processor keeps on paste), and says so in a toast."""
    text = build(citation.current())
    data = QMimeData()
    data.setText(citation.plain(text))
    if styled:
        data.setHtml(citation.html(text))
    ctx.app.clipboard().setMimeData(data)
    show_window_toast(ctx, f"{label} citation copied to clipboard")


def _build_citation_button(ctx):
    """Quote-mark button in the status bar: a menu of the formats a paper or a reference manager asks for
    (app/citation.py). Choosing one copies the app's citation, with the installed version, so users citing it
    in a paper don't have to hand-write the format themselves."""
    btn = QToolButton()
    btn.setText("❝ Citation")
    btn.setToolTip("Copy a citation for this app (choose the format)")
    btn.setAutoRaise(True)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    menu = QMenu(btn)
    split = False
    for label, build, styled in citation.FORMATS:
        if not styled and not split:
            menu.addSeparator()
            split = True
        menu.addAction(label, lambda checked=False, l=label, b=build, s=styled: _copy_citation(ctx, l, b, s))
    btn.setMenu(menu)
    btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    _leave_room_for_arrow(btn)
    return btn


def _build_matplotlib_canvas(ctx):
    ctx.fig = Figure(figsize=(8, 4), dpi=100)
    ctx.ax = ctx.fig.add_subplot(111)
    ctx.canvas = PictureCanvas(ctx.fig)
    ctx.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    ctx.canvas.mpl_connect('button_press_event', lambda e: interaction.on_press(ctx, e))
    ctx.canvas.mpl_connect('motion_notify_event', lambda e: interaction.on_motion(ctx, e))
    ctx.canvas.mpl_connect('button_release_event', lambda e: interaction.on_release(ctx, e))

    zoom_fun = interaction.zoom_factory(ctx, base_scale=1.1)
    ctx.canvas.mpl_connect('scroll_event', zoom_fun)
    ctx.canvas.mpl_connect('resize_event', lambda e: interaction.on_resize(ctx, e))
    ctx.canvas.mpl_connect('draw_event', lambda e: interaction.on_draw(ctx, e))     # (before the selector's own: it must see the hover marker hidden)

    ctx.rect_selector = RectangleSelector(
        ctx.ax, lambda eclick, erelease: interaction.on_select(ctx, eclick, erelease),
        useblit=True, button=[1],
        minspanx=5, minspany=0.001,
        props=dict(facecolor='yellow', edgecolor='black', alpha=0.3, fill=True),
        interactive=True
    )
    ctx.rect_selector.set_active(True)
    ctx.canvas.draw()


def switch_plot_engine(ctx):
    """Called by Options when the user changes the plot engine. Swaps the
    visible widget in the stack and re-renders the current dataset with
    the newly selected engine."""
    from ..plot.plotting import simple_plot

    ctx.stacked_plot_widget.setCurrentWidget(_widget_for_engine(ctx))
    sync_pg_margins(ctx)
    if ctx.cache is not None:
        simple_plot(ctx)
