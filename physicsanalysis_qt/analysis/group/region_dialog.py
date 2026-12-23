"""
analysis/group/region_dialog.py
-------------------------------
The baseline regions of a group's recordings (zscore.reference recording_region): the window steps through the recordings, shows each one's dF/F as the group
will analyse it, and takes the stretch to trust — dragged across the plot, or typed. Apply saves each region with its recording, so Event PETH uses it too.

    RegionPickerDialog(parent, ctx, recordings, regions, load)      recordings [(folder, name)], regions {folder: (from, to) as recorded} of those that
                                                                    have one, load the options a recording is processed with; regions() once accepted

The traces come from the analysis engine (compute.trace); what a region may be, and how times move through splices, are the library's (backend.api).
"""

import os

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from matplotlib.widgets import SpanSelector
from PyQt6 import sip
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QDoubleSpinBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout

from ... import figures
from ...app import errorlog
from ...app.background import run_engine
from ...app.window_fit import fit_to_screen
from ...backend import api
from ...backend.recordings import decode_arrays
from ...plot.section_pick import SPAN_FACE
from ..baseline import REFERENCE, REGION, REGION_END, REGION_START, recorded_stretch, save_region, stretch_text, take_region

SHOWN_POINTS = 4000                      # how many points of a trace are drawn (min and max of each bin, so peaks survive)


def _wrapped(text, style=None):
    label = QLabel(text)
    label.setWordWrap(True)
    if style:
        label.setStyleSheet(style)
    return label


class RegionPickerDialog(QDialog):
    """Picks each recording's baseline region on its dF/F. `recordings` is [(folder, name)] in order; `regions` {folder: (from, to) in seconds of the recording
    as recorded} of those that have one; `load` the options each is processed with ({"regression_method", "pipeline"?}). Accepted: regions() is every region,
    the changed ones saved with their recordings."""

    def __init__(self, parent, ctx, recordings, regions, load):
        super().__init__(parent)
        self.ctx = ctx
        self.folders = [folder for folder, _ in recordings]
        self.names = dict(recordings)
        self.load = dict(load)
        self.initial = {f: tuple(regions[f]) for f in self.folders if f in regions}
        self.chosen = dict(self.initial)
        self.traces = {}                                             # {folder: {"x", "y", "splices", "label"}} as the engine gave them
        self._asked, self._failed = set(), {}
        self.selector = None

        self.setWindowTitle("Baseline regions")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        fit_to_screen(self, 980, 560)
        layout = QVBoxLayout(self)
        layout.addWidget(_wrapped("Choose, on each recording, a stretch of its dF/F that you trust (no artefacts, no drift): drag across the plot, or type its "
                                  "times. Its mean and SD z-score every event of that recording."))
        middle = QHBoxLayout()
        self.list = QListWidget()
        self.list.setFixedWidth(250)
        for folder in self.folders:
            item = QListWidgetItem()
            item.setToolTip(folder)
            self.list.addItem(item)
        middle.addWidget(self.list)
        self.fig = Figure(figsize=(7, 3.4), dpi=100, layout="constrained")
        self.canvas = FigureCanvasQTAgg(self.fig)
        self.ax = None
        middle.addWidget(self.canvas, stretch=1)
        layout.addLayout(middle, stretch=1)

        row = QHBoxLayout()
        row.addWidget(QLabel("Region: from"))
        self.spin_start = self._spin()
        row.addWidget(self.spin_start)
        row.addWidget(QLabel("until"))
        self.spin_end = self._spin()
        row.addWidget(self.spin_end)
        self.btn_all = QPushButton("Same times for all recordings")
        self.btn_all.setToolTip("Gives every recording this region: the same seconds of each recording as recorded. Look through them before Apply.")
        self.btn_all.clicked.connect(self._same_for_all)
        row.addWidget(self.btn_all)
        row.addStretch(1)
        layout.addLayout(row)

        self.problem = _wrapped("", "color: #d9534f;")
        layout.addWidget(self.problem)
        bottom = QHBoxLayout()
        self.lbl_count = QLabel()
        bottom.addWidget(self.lbl_count)
        bottom.addStretch(1)
        self.btn_apply = QPushButton("Apply")
        self.btn_apply.setDefault(True)
        self.btn_apply.clicked.connect(self._apply)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        bottom.addWidget(self.btn_apply)
        bottom.addWidget(btn_cancel)
        layout.addLayout(bottom)

        self.list.currentRowChanged.connect(self._show)
        self.spin_start.valueChanged.connect(self._typed)
        self.spin_end.valueChanged.connect(self._typed)
        missing = [i for i, f in enumerate(self.folders) if f not in self.chosen]
        self.list.setCurrentRow(missing[0] if missing else 0)
        self._say_list()

    def _spin(self):
        spin = QDoubleSpinBox()
        spin.setRange(0.0, 1_000_000.0)
        spin.setDecimals(2)
        spin.setSuffix(" s")
        spin.setKeyboardTracking(False)
        return spin

    # --- what is shown ------------------------------------------------------------------------------------------------------------------------------

    def current(self):
        row = self.list.currentRow()
        return self.folders[row] if 0 <= row < len(self.folders) else None

    def shown(self, folder):
        """The region of `folder` on its axis as shown (its saved splices applied); None if none is chosen or its trace has not come."""
        trace = self.traces.get(folder)
        if trace is None or folder not in self.chosen:
            return None
        return tuple(round(api.recording.spliced_time(t, trace["splices"]), 2) for t in self.chosen[folder])

    def region_problem(self, folder):
        """Why the region chosen for `folder` cannot be used, in words; None if it can, or its trace has not come."""
        trace = self.traces.get(folder)
        if trace is None or folder not in self.chosen:
            return None
        start, end = self.chosen[folder]
        return api.stats.region_problem({REFERENCE: REGION, REGION_START: start, REGION_END: end}, trace["splices"], trace["x"], trace["y"])

    def _show(self, _row=None):
        folder = self.current()
        if folder is None:
            return
        if folder not in self.traces:
            self._fetch(folder)
        self._fill_spins()
        self._draw()
        self._say_problem()

    def _fetch(self, folder):
        if folder in self._asked:
            return
        self._asked.add(folder)
        self._failed.pop(folder, None)

        def _done(answer):
            if sip.isdeleted(self):
                return
            data = decode_arrays(answer["result"]["data"], answer["result"]["directory"], mmap=False)
            self.traces[folder] = {"x": data["x"], "y": data["y"], "splices": answer["splices"], "label": answer.get("label") or "dF/F"}
            self._say_list()
            if folder == self.current():
                self._fill_spins()
                self._draw()
                self._say_problem()

        def _failed(message):
            if sip.isdeleted(self):
                return
            self._asked.discard(folder)                              # (selected again, it is asked for again)
            self._failed[folder] = message
            if folder == self.current():
                self._draw()

        run_engine(self.ctx, "compute.trace", {"recording": folder, "load": self.load}, _done, _failed, exclusive=False)

    def _fill_spins(self):
        folder = self.current()
        trace = self.traces.get(folder)
        for spin in (self.spin_start, self.spin_end):
            spin.setEnabled(trace is not None)
            spin.blockSignals(True)
        if trace is not None:
            first, last = float(trace["x"][0]), float(trace["x"][-1])
            stretch = self.shown(folder) or (first, first)
            for spin, value in zip((self.spin_start, self.spin_end), stretch):
                spin.setRange(min(first, value), max(last, value))
                spin.setValue(value)
        for spin in (self.spin_start, self.spin_end):
            spin.blockSignals(False)
        self.btn_all.setEnabled(folder in self.chosen)

    def _draw(self):
        folder = self.current()
        self._drop_selector()
        self.fig.clear()
        self.ax = ax = self.fig.subplots()
        trace = self.traces.get(folder)
        if trace is None:
            said = f"Could not read this recording:\n{self._failed[folder]}" if folder in self._failed else "Reading the recording…"
            ax.text(0.5, 0.5, said, ha="center", va="center", wrap=True, transform=ax.transAxes)
            ax.set_axis_off()
        else:
            x, y = trace["x"], trace["y"]
            xs, ys = figures.view.min_max_decimate(x, y, (x[0], x[-1]), SHOWN_POINTS)
            ax.plot(xs, ys, linewidth=0.7, color="#2e7d32")
            ax.set_xlim(float(x[0]), float(x[-1]))
            stretch = self.shown(folder)
            if stretch is not None:
                ax.axvspan(*stretch, facecolor=SPAN_FACE, edgecolor="black", alpha=0.35)
            ax.set_xlabel("Time (s)")
            ax.set_ylabel(trace["label"])
            self.selector = SpanSelector(ax, self.dragged, "horizontal", useblit=True, button=1, props=dict(facecolor=SPAN_FACE, edgecolor="black", alpha=0.35))
        ax.set_title(self.names.get(folder, ""), fontsize=10)
        self.canvas.draw_idle()

    def _drop_selector(self):
        if self.selector is not None:
            self.selector.set_active(False)
            self.selector.disconnect_events()
            self.selector = None

    def _say_list(self):
        for i, folder in enumerate(self.folders):
            if folder not in self.chosen:
                mark, said = "○", "no region yet"
            else:
                shown = self.shown(folder)
                mark = "⚠" if self.region_problem(folder) else "✓"
                said = stretch_text(shown or self.chosen[folder])
            self.list.item(i).setText(f"{mark}  {self.names[folder]}\n      {said}")
        done = sum(f in self.chosen for f in self.folders)
        self.lbl_count.setText(f"{done} of {len(self.folders)} recordings have a region")

    def _say_problem(self):
        problem = self.region_problem(self.current())
        self.problem.setText(problem[0].upper() + problem[1:] if problem else "")

    # --- choosing -----------------------------------------------------------------------------------------------------------------------------------

    def dragged(self, start, end):
        """A drag across the plot: the stretch becomes the recording's region (a click that drags nowhere is not one)."""
        folder = self.current()
        trace = self.traces.get(folder)
        if trace is None or start == end:
            return
        first, last = float(trace["x"][0]), float(trace["x"][-1])
        start, end = sorted((float(start), float(end)))
        self._choose(folder, (round(max(start, first), 2), round(min(end, last), 2)))

    def _typed(self, _value):
        folder = self.current()
        if folder not in self.traces:
            return
        start, end = self.spin_start.value(), self.spin_end.value()
        if not start < end:
            self.problem.setText("A region starts before it ends.")
            return
        self._choose(folder, (round(start, 2), round(end, 2)))

    def _choose(self, folder, stretch):
        """`stretch` is on the axis as shown; what is kept is where that is in the recording as recorded."""
        if stretch != self.shown(folder):
            self.chosen[folder] = recorded_stretch(self.traces[folder]["splices"], stretch)
        self._say_list()
        self._fill_spins()
        self._draw()
        self._say_problem()

    def _same_for_all(self):
        folder = self.current()
        if folder not in self.chosen:
            return
        self.chosen = {f: self.chosen[folder] for f in self.folders}
        self._say_list()
        self._show()

    # --- done ---------------------------------------------------------------------------------------------------------------------------------------

    def _apply(self):
        for i, folder in enumerate(self.folders):
            problem = self.region_problem(folder)
            if problem:
                self.list.setCurrentRow(i)
                self.problem.setText(f"{self.names[folder]}: {problem}")
                return
        changed = {f: r for f, r in self.chosen.items() if self.initial.get(f) != r}
        for folder, region in changed.items():
            save_region(self.ctx, folder, region)
            self._tell_the_open_recording(folder, region)
        errorlog.action("group_baseline_regions", n_recordings=len(self.folders), n_changed=len(changed))
        self.accept()

    def _tell_the_open_recording(self, folder, region):
        """The recording on screen, if it is one of these, uses its new region from now on."""
        source = (self.ctx.cache or {}).get("source_path")
        if source and self.ctx.recording_id is not None and os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(folder)):
            take_region(self.ctx, region)

    def regions(self):
        """{folder: (from, to) in seconds as recorded} of every recording that has a region."""
        return dict(self.chosen)

    def done(self, result):
        self._drop_selector()
        super().done(result)
