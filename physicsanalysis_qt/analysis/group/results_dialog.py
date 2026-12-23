"""
analysis/group/results_dialog.py
----------------------------------
The results of a group analysis: the text report (design, per-measure tables, notes, methods
paragraph) on one tab, and the figures (figures/group.py — traces, heatmaps, measures, diagnostics) on
another, one plot at a time, picked by the boxes above it (the kind of figure, then which marker,
measure or animal), with an Export Plot button (PNG/PDF/SVG, the same convention as every other
analysis's Export Plot — see analysis/dispatch.py). A design with factors has a set of figures for each
of its cells, picked by a box above them, and a design that compares a factor or follows sessions has
figures of the whole design too, first in that box.
"""

import os
import subprocess
import sys
from datetime import datetime

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QScrollArea, QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from ...backend import api
from ... import figures
from ...export.figure_export import export_figure
from ...app.toasts import show_error, show_window_toast
from ...app.window_fit import fit_to_screen
from .run import cell_folders

_KIND_LABELS = {"traces": "Mean traces", "heatmap": "Heatmap", "measures": "Measures", "diagnostics": "Model diagnostics",
                "comparison": "Comparison", "compare_traces": "Traces compared", "sessions": "Across sessions"}
# What there is to choose within a kind of figure: (the GroupPlot's attribute, what its box is called)
_CHOICES = (("marker", "Marker:"), ("measure", "Measure:"), ("label", ""))        # (the third is named for what it lists: _label_name)
# The box above the figures of a design with factors: its entry for the figures of the design as a whole (no cell is named None)
_WHOLE_DESIGN = None

# A canvas shrunk below this fraction of its figure's own designed size (in inches * dpi) starts to run its words into each other — layout='constrained'
# keeps re-solving the layout as a figure resizes, but it can't invent room that isn't there. Narrower, the p-values of neighbouring groups meet; a figure
# of one plot can be a little flatter than that, which keeps most of them on a small screen without scrolling.
_MIN_CANVAS_WIDTH_FRACTION = 0.7
_MIN_CANVAS_HEIGHT_FRACTION = 0.6

# With no room for a figure at its readable size, the area it is shown in keeps at least this height (and scrolls).
_FIGURE_AREA_MIN_HEIGHT = 180


def _min_canvas_size(fig):
    w = max(320, int(fig.get_figwidth() * fig.dpi * _MIN_CANVAS_WIDTH_FRACTION))
    h = max(280, int(fig.get_figheight() * fig.dpi * _MIN_CANVAS_HEIGHT_FRACTION))
    return w, h


class _FigureCanvas(FigureCanvasQTAgg):
    """A figure's canvas inside the Figures tab's scroll area: the wheel scrolls the area (matplotlib's canvas would keep it for itself)."""

    def wheelEvent(self, event):
        event.ignore()


# MeasuresDisplayOptions.legend_position <-> what the box says
_LEGEND_POSITION_LABELS = {
    "outside right": "Beside the plot", "upper right": "Upper right", "upper left": "Upper left",
    "lower right": "Lower right", "lower left": "Lower left",
}


class _CustomizeDialog(QDialog):
    """How the measures figures are drawn (figures.MeasuresDisplayOptions), chosen in a modal of its own: nothing changes until Apply, which closes it.
    Two markers given one name are pooled into one bar."""

    def __init__(self, parent, markers, options):
        super().__init__(parent)
        self.setWindowTitle("Customize the measures figures")
        layout = QVBoxLayout(self)
        self.chk_samples = QCheckBox("Show individual data points")
        layout.addWidget(self.chk_samples)
        self.chk_box = QCheckBox("Show box && whisker")
        layout.addWidget(self.chk_box)
        row = QHBoxLayout()
        self.chk_legend = QCheckBox("Show legend")
        row.addWidget(self.chk_legend)
        row.addWidget(QLabel("Position:"))
        self.combo_legend_pos = QComboBox()
        for value, text in _LEGEND_POSITION_LABELS.items():
            self.combo_legend_pos.addItem(text, userData=value)
        row.addWidget(self.combo_legend_pos)
        row.addStretch(1)
        layout.addLayout(row)

        layout.addWidget(QLabel("Bar labels (give two markers one name to pool them):"))
        self.markers = list(markers)
        self.table_labels = QTableWidget(len(self.markers), 2)
        self.table_labels.setHorizontalHeaderLabels(["Marker", "Shown as"])
        self.table_labels.verticalHeader().setVisible(False)
        self.table_labels.horizontalHeader().setStretchLastSection(True)
        for number, marker in enumerate(self.markers):
            name_item = QTableWidgetItem(marker)
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table_labels.setItem(number, 0, name_item)
            self.table_labels.setItem(number, 1, QTableWidgetItem(marker))
        layout.addWidget(self.table_labels, stretch=1)
        caption = QLabel("A pooled bar has no significance bracket: the model was fitted to the markers.")
        caption.setStyleSheet("color: gray;")
        caption.setWordWrap(True)
        layout.addWidget(caption)

        buttons = QHBoxLayout()
        self.btn_apply = QPushButton("Apply")
        self.btn_apply.setDefault(True)
        self.btn_apply.clicked.connect(self.accept)
        self.btn_reset = QPushButton("Reset to Defaults")
        self.btn_reset.clicked.connect(lambda: self._show_options(figures.MeasuresDisplayOptions()))
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        for button in (self.btn_apply, self.btn_reset, btn_cancel):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self._show_options(options)
        fit_to_screen(self, 460, 420)

    def _show_options(self, options):
        self.chk_samples.setChecked(options.show_samples)
        self.chk_box.setChecked(options.show_box)
        self.chk_legend.setChecked(options.legend_visible)
        self.combo_legend_pos.setCurrentIndex(max(0, self.combo_legend_pos.findData(options.legend_position)))
        for number, marker in enumerate(self.markers):
            self.table_labels.item(number, 1).setText(options.marker_labels.get(marker, marker))

    def options(self):
        """The options as the boxes stand."""
        return figures.MeasuresDisplayOptions(
            show_samples=self.chk_samples.isChecked(),
            show_box=self.chk_box.isChecked(),
            marker_labels={marker: self.table_labels.item(number, 1).text() for number, marker in enumerate(self.markers)},
            legend_visible=self.chk_legend.isChecked(),
            legend_position=self.combo_legend_pos.currentData(),
        )


def open_folder(path):
    """Show a folder in the system's file browser."""
    if sys.platform.startswith("win"):
        os.startfile(path)                                   # noqa: S606 - a folder the analysis just wrote
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


class _ReportTab(QWidget):
    def __init__(self, ctx, results):
        super().__init__()
        self.ctx = ctx
        layout = QVBoxLayout(self)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        font = QFont("Consolas", 9)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.text.setFont(font)
        self.text.setPlainText(api.group.report_text(results))
        layout.addWidget(self.text, stretch=1)

        row = QHBoxLayout()
        btn_copy = QPushButton("Copy report")
        btn_copy.clicked.connect(self._copy)
        row.addWidget(btn_copy)
        row.addStretch(1)
        layout.addLayout(row)

    def _copy(self):
        QApplication.clipboard().setText(self.text.toPlainText())
        show_window_toast(self.ctx, "Report copied")


class _FiguresTab(QWidget):
    """The figures of a group analysis (or of one cell of a design, or of a design as a whole: `plots`), one plot at a time: the kind of figure in one box and,
    beside it, which marker, measure or animal. Each is drawn when it is first shown, on a canvas of its own, and kept. The measures figures have a
    Customize… button (_CustomizeDialog). Export Plot exports what is on screen, retitled or customized."""

    def __init__(self, ctx, results, group_dir, plots=None):
        super().__init__()
        self.ctx = ctx
        self.results = results
        self.group_dir = group_dir                       # where Export Plot writes: the group's folder, or a cell's folder in it
        self.plots = list(figures.group_plots(results) + figures.design_plots(results) if plots is None else plots)    # (sessions with no factors are followed here)
        self.figures = {}                                # {a plot's key: its figure}, of the plots shown so far
        self.canvases = {}
        self.min_sizes = {}                              # (taken from a figure as it was drawn: a canvas resizes its figure to itself)
        self.measure_options = figures.MeasuresDisplayOptions()
        self.current = None                              # the GroupPlot on screen
        self._custom_titles = {}                         # {key: user-typed text} — see _on_title_edited
        self._wanted = {}                                # the marker, measure and animal last chosen, kept from one kind of figure to the next
        self._values = {}                                # {attribute: what its box lists, in the box's order}

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Figure:"))
        self.combo_kind = QComboBox()
        for kind in dict.fromkeys(plot.kind for plot in self.plots):
            self.combo_kind.addItem(_KIND_LABELS[kind], userData=kind)
        self.combo_kind.currentIndexChanged.connect(self._on_kind_changed)
        top.addWidget(self.combo_kind, stretch=1)
        self.choosers = {}                               # {attribute: (its label, its box)}
        for attribute, text in _CHOICES:
            label, box = QLabel(text), QComboBox()
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            box.currentIndexChanged.connect(lambda _index, a=attribute: self._on_choice(a))
            top.addWidget(label)
            top.addWidget(box, stretch=1)
            self.choosers[attribute] = (label, box)
        layout.addLayout(top)

        title_row = QHBoxLayout()
        title_row.addWidget(QLabel("Title:"))
        self.e_title = QLineEdit()
        self.e_title.editingFinished.connect(self._on_title_edited)
        title_row.addWidget(self.e_title, stretch=1)
        layout.addLayout(title_row)

        self.stack = QStackedWidget()
        # A figure is never drawn smaller than it stays readable at (below): with less room than that, the area around it scrolls. Without the area
        # that size would be the least this window can be and so, the window being a tab, the least the main window can be - taller than a screen,
        # which maximised then ran on under the taskbar.
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setMinimumHeight(_FIGURE_AREA_MIN_HEIGHT)           # (a widget that stretches gets no more than its minimum while room is short)
        self.scroll.setWidget(self.stack)
        layout.addWidget(self.scroll, stretch=1)

        row = QHBoxLayout()
        self.btn_export = QPushButton("Export Plot")
        self.btn_export.clicked.connect(self._export)
        row.addWidget(self.btn_export)
        self.btn_customize = QPushButton("Customize…")
        self.btn_customize.setToolTip("Data points, box and whisker, the legend and the bar labels, for every measure's figure.")
        self.btn_customize.clicked.connect(self._customize)
        row.addWidget(self.btn_customize)
        row.addStretch(1)
        layout.addLayout(row)

        if self.plots:
            self.show_plot(self.plots[0])
        else:
            for attribute, _text in _CHOICES:
                for widget in self.choosers[attribute]:
                    widget.hide()
            self.combo_kind.setEnabled(False)
            self.btn_export.setEnabled(False)
            self.btn_customize.hide()

    # -- which figure ------------------------------------------------------------------------------------------
    def show_plot(self, plot):
        """Puts a plot on screen (drawn now, if it has not been), with the boxes above it saying which it is."""
        self.current = plot
        for attribute, _text in _CHOICES:
            if getattr(plot, attribute) is not None:
                self._wanted[attribute] = getattr(plot, attribute)
        self._fill_boxes(plot)
        if plot.key not in self.canvases:
            self._draw(plot)
        self.stack.setCurrentWidget(self.canvases[plot.key])
        self.stack.setMinimumSize(*self.min_sizes[plot.key])
        self.scroll.verticalScrollBar().setValue(0)                    # another figure is seen from its top left
        self.scroll.horizontalScrollBar().setValue(0)
        self.btn_customize.setVisible(plot.kind == "measures")
        self.e_title.setText(self._custom_titles.get(plot.key) or figures.figure_title_text(self.figures[plot.key]))
        self._propagate_size_change()

    def show_key(self, key):
        """Puts the plot of this key on screen."""
        self.show_plot(next(plot for plot in self.plots if plot.key == key))

    def _fill_boxes(self, plot):
        same = [p for p in self.plots if p.kind == plot.kind]
        self.combo_kind.blockSignals(True)
        self.combo_kind.setCurrentIndex(self.combo_kind.findData(plot.kind))
        self.combo_kind.blockSignals(False)
        for attribute, _text in _CHOICES:
            label, box = self.choosers[attribute]
            among = same if attribute == "marker" else [p for p in same if p.marker == plot.marker]       # (a marker's own measures and animals)
            values = self._values[attribute] = list(dict.fromkeys(getattr(p, attribute) for p in among if getattr(p, attribute) is not None))
            box.blockSignals(True)
            box.clear()
            box.addItems([self._choice_text(attribute, value) for value in values])
            if values:
                box.setCurrentIndex(values.index(getattr(plot, attribute)))
            box.blockSignals(False)
            if attribute == "label" and values:
                label.setText(self._label_name(plot.kind))
            label.setVisible(bool(values))
            box.setVisible(bool(values))

    def _label_name(self, kind):
        """What the third box lists: the animals of the compared traces, or for the sessions the factors that are not compared (the regions, say)."""
        if kind == "compare_traces":
            return "Animal:"
        others = [name for name in api.group.factor_names(self.results.spec.subjects) if name != self.results.spec.compare]
        return f"{', '.join(others).capitalize()}:"

    @staticmethod
    def _choice_text(attribute, value):
        return api.group.metric_labels.get(value, value) if attribute == "measure" else value

    def _closest(self, kind, first=None):
        """The plot of a kind that keeps the most of what was chosen, the box just changed (`first`) counting before the others."""
        order = [a for a, _text in _CHOICES]
        if first:
            order = [first] + [a for a in order if a != first]
        candidates = [p for p in self.plots if p.kind == kind]
        return max(candidates, key=lambda p: tuple(getattr(p, a) == self._wanted.get(a) for a in order))

    def _on_kind_changed(self, _index=None):
        self.show_plot(self._closest(self.combo_kind.currentData()))

    def _on_choice(self, attribute):
        index = self.choosers[attribute][1].currentIndex()
        if index < 0:
            return
        self._wanted[attribute] = self._values[attribute][index]
        self.show_plot(self._closest(self.current.kind, attribute))

    # -- drawing -------------------------------------------------------------------------------------------------
    def _draw(self, plot):
        figure = figures.build_plot(self.results, plot, self.measure_options)
        title = self._custom_titles.get(plot.key)
        if title:
            figures.set_figure_title_text(figure, title)
        self.figures[plot.key] = figure
        self.min_sizes[plot.key] = _min_canvas_size(figure)             # (asked before a canvas takes the figure)
        canvas = self.canvases[plot.key] = _FigureCanvas(figure)
        self.stack.addWidget(canvas)

    def _forget(self, key):
        """Drops a figure that has been drawn, so it is drawn again when next shown."""
        canvas = self.canvases.pop(key, None)
        if canvas is None:
            return
        self.stack.removeWidget(canvas)
        canvas.deleteLater()
        del self.figures[key], self.min_sizes[key]

    def _customize(self):
        dialog = _CustomizeDialog(self, list(self.results.spec.markers), self.measure_options)
        if dialog.exec():
            self.measure_options = dialog.options()
            for plot in self.plots:
                if plot.kind == "measures":
                    self._forget(plot.key)
            self.show_plot(self.current)
        dialog.deleteLater()

    def _on_title_edited(self):
        if self.current is None:
            return
        key, text = self.current.key, self.e_title.text()
        self._custom_titles[key] = text
        figures.set_figure_title_text(self.figures[key], text)
        self.canvases[key].draw()

    def _propagate_size_change(self):
        """A change of the figure shown changes the room it needs (the stack's minimum size, which the scroll area goes by). Every widget
        above is told, since a QTabWidget does not pass that on by itself."""
        self.updateGeometry()
        parent = self.parentWidget()
        while parent is not None:
            parent.updateGeometry()
            parent = parent.parentWidget()

    def figure_sets(self):
        """[("", results, plots)], as save_group_figures takes them."""
        return [("", self.results, self.plots)]

    def _export(self):
        key = self.current.key
        ts = datetime.now().strftime("%H%M%S")
        # dest_dir always wins (see context.export_file) — this always lands next to the run's own
        # auto-saved figure_<key>.png/.pdf, whatever Options -> Output folder currently says.
        os.makedirs(self.group_dir, exist_ok=True)
        export_figure(self.ctx, self.figures[key], "Group", parent=self, stem=f"figure_{api.outputs.safe_folder_name(key) or 'group'}_{ts}",
                      dest_dir=self.group_dir)


class _CellFiguresTab(QWidget):
    """The figures of a design with factors: a box of its cells, and for the cell picked the same figures a group without factors has. Where the
    design has figures of its own (its cells compared, its sessions in a row) they are the box's first entry, \"Whole design\"."""

    def __init__(self, ctx, results, group_dir):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.setContentsMargins(9, 9, 9, 0)
        whole = figures.design_plots(results)
        row.addWidget(QLabel("Show:" if whole else "Cell:"))
        self.combo_cell = QComboBox()
        row.addWidget(self.combo_cell, stretch=1)
        layout.addLayout(row)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, stretch=1)
        folders = cell_folders(results.cells)
        self.pages = {}                                  # {cell, or _WHOLE_DESIGN: (folder inside the group's that its figures go in, its page)}
        if whole:
            kinds = [word for word, names in (("comparisons", ("comparison", "compare_traces")), ("sessions", ("sessions",)))
                     if any(plot.kind in names for plot in whole)]
            self._add_page(_WHOLE_DESIGN, f"Whole design: {' and '.join(kinds)}", "", _FiguresTab(ctx, results, group_dir, plots=whole))
        for cell, own in results.cells.items():
            n = len(dict.fromkeys(s["subject"] for s in own.spec.subjects))
            self._add_page(cell, f"{cell}  ({n} subject{'s' if n != 1 else ''})", folders[cell],
                           _FiguresTab(ctx, own, os.path.join(group_dir, folders[cell])))
        self.combo_cell.currentIndexChanged.connect(self._on_cell_changed)

    def _add_page(self, key, text, folder, page):
        self.pages[key] = (folder, page)
        self.stack.addWidget(page)
        self.combo_cell.addItem(text, userData=key)

    def _on_cell_changed(self, index):
        self.stack.setCurrentIndex(index)
        self.pages[self.combo_cell.currentData()][1]._propagate_size_change()

    def figure_sets(self):
        return [(folder, page.results, page.plots) for folder, page in self.pages.values()]


class GroupResultsDialog(QDialog):
    def __init__(self, parent, ctx, results, group_dir):
        super().__init__(parent)
        self.ctx = ctx
        self.results = results
        self.group_dir = group_dir
        self.setWindowTitle(f"Group analysis: {results.spec.group_name}")
        fit_to_screen(self, 1080, 820)

        layout = QVBoxLayout(self)
        n_warn = sum(1 for n in results.notes if n["level"] == "warning")
        head = f"Saved in {group_dir}"
        if n_warn:
            head += f"  -  {n_warn} warning{'s' if n_warn != 1 else ''} (under NOTES in the Report tab)"
        lbl = QLabel(head)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: gray;")
        layout.addWidget(lbl)

        if results.cells:
            compared = results.spec.compare
            note = QLabel(f"{len(results.cells)} cells, each analysed on its own (pick one above its figures). "
                          + (f"The levels of {compared} are compared in the report, under COMPARISONS, and in the figures of the whole design."
                             if compared else "Nothing here compares one cell with another."))
            note.setWordWrap(True)
            layout.addWidget(note)

        self.tabs = QTabWidget()
        self.tabs.addTab(_ReportTab(ctx, results), "Report")
        self.figures_tab = (_CellFiguresTab if results.cells else _FiguresTab)(ctx, results, group_dir)
        self.tabs.addTab(self.figures_tab, "Figures")
        layout.addWidget(self.tabs, stretch=1)

        row = QHBoxLayout()
        btn_open = QPushButton("Open folder")
        btn_open.clicked.connect(self._open)
        row.addWidget(btn_open)
        row.addStretch(1)
        btn_close = QPushButton("Close")
        btn_close.setDefault(True)
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        layout.addLayout(row)

    def figure_sets(self):
        """Every figure of the window, [(folder inside the group's, results, [figures.GroupPlot])]: what a run saves beside its tables."""
        return self.figures_tab.figure_sets()

    def _open(self):
        try:
            open_folder(self.group_dir)
        except Exception as e:
            show_error(self.ctx, f"Could not open the folder: {e}")
