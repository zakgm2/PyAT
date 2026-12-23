"""
analysis/event_peth.py
-------------------------
GuPPy-style event-triggered PETH: pick one event/marker name, Z-score
every occurrence of it against its own pre-event baseline, stack every
trial as a row in a heatmap (so trial-to-trial consistency is visible
at a glance), and plot either the trial-averaged trace or (View:
Trials) every checked trial's own trace overlaid, color-coded, below
it. TDT-only — event markers are a TDT-specific concept elsewhere in
this app too. In the Trials view the left and right arrow keys show one
trial at a time. Combine… averages differently named events as one (the
library's pool_events). The window computes again by itself on a change
(analysis/auto_run.py).

Distinct from peth.py's launch_zscore_peth, which analyzes a single
arbitrary clicked point rather than every occurrence of a named event.
"""

import math

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from PyQt6 import sip
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QPushButton, QLineEdit,
    QListWidget, QListWidgetItem, QWidget, QButtonGroup,
)

from ..backend import api
from .. import figures
from ..app import errorlog
from ..backend.errors import BackendError
from ..backend.recordings import decode_arrays, recording_ref
from ..app.background import run_engine
from ..context import get_normalized_signal, signal_short_label
from ..app.toasts import show_error, show_window_toast
from ..plot.section_pick import pick_on_axes
from ..ui.workspace import present
from .auto_run import AutoRun, enter_presses_nothing
from .baseline import (CHOOSE_REGION, SELECT_ON_GRAPH, EventBaselineDialog, apply_event_baseline, choose_region, engine_busy, event_choice, event_label,
                       event_tooltip, region_problem, saved_region, shown_region, use_region, uses_region, with_region)
from .dispatch import add_stats_export_buttons, export_figure_to_file, get_window
from .event_compare import launch_event_compare
from .time_tests_dialog import TimeTestsDialog, is_on, keep_in, parameters_of, saved_in, short_text
from .windows import request_analysis
from ..app.window_fit import fit_to_screen
from ..edit.figure_attributes import EditableFigure

TRIALS_WIDTH, TRIALS_WIDTH_MAX = 180, 300      # the trial list beside the plot; wider for a combined event, whose trials say which event each was
MAX_BINS_SHOWN = 24            # the Bins view lists this many bins under the plot; finer bins would fill the window (Copy and Export CSV have all)
MAX_PERIODS_TEXT = 240         # likewise the periods a time-resolved test found, in letters (Export CSV in its view has every one)
TIME_SETTING = "peth_time_tests"                       # where the choice of time-resolved tests is kept in the app's settings
TIME_TABLES = ("time_tests", "time_clusters", "time_band")
TIME_VIEWS = {"clusters": ("cluster", "time_clusters"), "interval": ("bootstrap", "time_band")}      # {view: (its setting, its table)}


def time_lines(tables, notes, alpha):
    """What the time-resolved tests of the checked trials found, a line each, from the library's time_tests table and its notes."""
    lines = []
    table = tables.get("time_tests")
    for row in ([] if table is None else table.to_dict("records")):
        found = row["periods"] if isinstance(row["periods"], str) and row["periods"] else "none"
        if len(found) > MAX_PERIODS_TEXT:
            found = found[:MAX_PERIODS_TEXT].rsplit("; ", 1)[0] + "; …"
        if row["procedure"] == "cluster permutation":
            smallest = row["p_smallest"]
            reach = f", smallest possible p {float(smallest):.3g}" if smallest is not None and math.isfinite(float(smallest)) else ""
            lines.append(f"Clusters with p < {alpha:g} ({int(row['n'])} trials{reach}): {found}")
        else:
            lines.append(f"Bootstrap {100 * (1 - alpha):g}% interval off zero ({int(row['n'])} trials): {found}")
    return lines + ["Note: " + str(note).split(": ", 1)[1] for note in notes if str(note).startswith("time-resolved: ")]


def _group_markers_by_name(ctx):
    """{display_name: [sorted event times]} for the loaded recording, honoring the app's store
    renames — see PyATCLI.group_markers_by_name for what is grouped and how. Deliberately
    does NOT require an event to already be on the plot: the point is finding out which event types
    are worth plotting in the first place."""
    return api.markers.group_by_name(ctx.cache, ctx.store_labels)


class _CombineEventsDialog(QDialog):
    """Which events to average together: their occurrences are pooled and analysed as those of one event."""

    def __init__(self, parent, groups, ticked):
        super().__init__(parent)
        self.setWindowTitle("Combine Events")
        fit_to_screen(self, 320, 480)
        layout = QVBoxLayout(self)
        words = QLabel("Tick the events to average together. Every occurrence of each counts as one trial.")
        words.setWordWrap(True)
        layout.addWidget(words)
        self.list = QListWidget()
        for name in sorted(groups):
            item = QListWidgetItem(f"{name}  ({len(groups[name])})", self.list)
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if name in ticked else Qt.CheckState.Unchecked)
        layout.addWidget(self.list, stretch=1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.btn_ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.list.itemChanged.connect(lambda _item: self.btn_ok.setEnabled(bool(self.values())))
        layout.addWidget(buttons)

    def values(self):
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Checked]


class _EventPethResultsDialog(QDialog):
    """Stays open across event switches — picking a different event from
    the combo re-runs the computation in place instead of requiring you
    to close this and reopen a separate picker dialog."""

    SORT_TRIAL_ORDER = "Trial order"
    SORT_PEAK_AMPLITUDE = "Peak amplitude"
    follows_event_baseline = True                 # its trials are z-scored against the pipeline's baseline: out of date once that changes (ui/workspace.py)

    def __init__(self, parent, ctx, groups, initial_event_name):
        super().__init__(parent)
        self.ctx = ctx
        self.base_groups = groups                    # the recording's events; `groups` has the combined ones too
        self.groups = dict(groups)
        self.pools, self.pool_sources = {}, {}       # {combined name: the events in it}, {combined name: {time: [events]}}
        self.event_name = initial_event_name
        self.peth_result = None
        self.one_trial = None                        # the Trials view shows this trial alone (None: all of them)
        self._ran = None                             # (event, pre, post, bin) of the trials on screen
        self.auto = AutoRun(self, ctx, self._rerun_if_changed)
        self.per_trial_auc = []
        self.last_group_auc = None
        self.per_trial_peri = []
        self.last_group_peri = None
        self.last_mean_trace = None
        self.bin_width = 1.0  # snapshotted from the live field in _run() — see _bin_width()'s docstring
        self.active_view = "zscore"  # "zscore" | "trials" | "auc" | "peak" | "bins" | "clusters" | "interval" — which overlay/export is active
        self.pre = self.post = None
        self._pick = None                            # the baseline being dragged on the trace (plot/section_pick.py)
        self._keep_unchecked = None                  # event times to leave unchecked when the trials are computed again
        # The time-resolved tests (analysis/time_tests_dialog.py), which the engine makes: they can take seconds. _time_asked is the last thing asked for
        # (not asked again, whatever became of it), _time_done the last answer.
        self.time_settings, self.time_alpha = saved_in(ctx.settings, TIME_SETTING)
        self._time_done = None                      # (key, WindowResult)
        self._time_asked = self._time_request = None
        self._time_problem = ""
        self._asking = False
        self._run_serial, self._source = 0, None

        self.setWindowTitle("Event PETH")
        fit_to_screen(self, 940, 720)
        outer = QHBoxLayout(self)

        left = QVBoxLayout()
        outer.addLayout(left, stretch=1)
        layout = left

        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("Event:"))
        self.combo_event = QComboBox()
        for name in sorted(groups.keys()):
            self.combo_event.addItem(f"{name}  ({len(groups[name])} occurrences)", userData=name)
        self.combo_event.setCurrentIndex(self.combo_event.findData(initial_event_name))
        self.combo_event.currentIndexChanged.connect(self._on_event_changed)
        top_row.addWidget(self.combo_event, stretch=1)
        self.btn_combine = QPushButton("Combine…")
        self.btn_combine.setToolTip("Average differently named events together, as one event.")
        self.btn_combine.clicked.connect(self._combine)
        top_row.addWidget(self.btn_combine)

        self.lbl_trials = QLabel("")
        top_row.addWidget(self.lbl_trials)

        top_row.addWidget(QLabel("Row order:"))
        self.sort_combo = QComboBox()
        self.sort_combo.addItems([self.SORT_TRIAL_ORDER, self.SORT_PEAK_AMPLITUDE])
        self.sort_combo.currentTextChanged.connect(self._redraw)
        top_row.addWidget(self.sort_combo)
        layout.addLayout(top_row)

        window_row = QHBoxLayout()
        window_row.addWidget(QLabel("Window — pre (s):"))
        self.e_pre = QLineEdit(str(int(ctx.window_pre or get_window(ctx)[0])))
        self.e_pre.setFixedWidth(50)
        window_row.addWidget(self.e_pre)
        window_row.addWidget(QLabel("post (s):"))
        self.e_post = QLineEdit(str(int(ctx.window_post or get_window(ctx)[1])))
        self.e_post.setFixedWidth(50)
        window_row.addWidget(self.e_post)
        window_row.addWidget(QLabel("bin (s):"))
        self.e_bin = QLineEdit("1.0")
        self.e_bin.setFixedWidth(50)
        window_row.addWidget(self.e_bin)
        self.btn_baseline = QPushButton()
        self.btn_baseline.setAutoDefault(False)
        self.btn_baseline.clicked.connect(lambda: self._choose_baseline())
        window_row.addWidget(self.btn_baseline)
        self.btn_time = QPushButton("Time tests…")
        self.btn_time.clicked.connect(self._choose_time_tests)
        window_row.addWidget(self.btn_time)
        window_row.addStretch(1)
        layout.addLayout(window_row)

        # View toggles — mutually exclusive, control both what's overlaid
        # on ax_line below and what the shared Export CSV/Copy buttons
        # produce (see _redraw and the *_csv_rows/_csv_header_* dispatch
        # methods). Z-Score is the plain baseline (just the trace itself,
        # no derived stat) and is the default on open.
        view_row = QHBoxLayout()
        view_row.addWidget(QLabel("View:"))
        self.view_group = QButtonGroup(self)
        self.view_group.setExclusive(True)
        self._view_buttons = {}
        for view_id, label in [("zscore", "Z-Score"), ("trials", "Trials"), ("auc", "AUC"),
                                ("peak", "Peak"), ("bins", "Bins"), ("clusters", "Clusters"), ("interval", "Interval")]:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.toggled.connect(lambda checked, v=view_id: self._on_view_toggled(v, checked))
            self.view_group.addButton(btn)
            self._view_buttons[view_id] = btn
            view_row.addWidget(btn)
        self._view_buttons["zscore"].setChecked(True)
        self._show_time_views()
        view_row.addStretch(1)
        btn_compare = QPushButton("Compare events…")
        btn_compare.setToolTip("Overlay the average Z-score of several events on one plot (starting with this one and this window).")
        btn_compare.clicked.connect(lambda: launch_event_compare(ctx, self.pools.get(self.event_name, [self.event_name]),
                                                                 (self.pre, self.post, self.bin_width)))
        view_row.addWidget(btn_compare)
        layout.addLayout(view_row)

        self.fig = figures.new_event_peth_figure()
        self.ax_heat = self.ax_line = None              # made by each draw (figures.draw_event_peth)
        self.canvas = FigureCanvasQTAgg(self.fig)
        # The figure's title, labels, colours and legend are Edit Attributes' (edit/figure_attributes.py): the title is "Event PETH — {event}" and follows
        # the event until one is typed there, from then on it is left alone (across event switches, views and window changes).
        self.editable_figure = EditableFigure(ctx, self, self.fig, self.canvas)
        layout.addWidget(self.canvas, stretch=1)

        self.lbl_group = QLabel("")
        self.lbl_group.setFont(QFont("Consolas", 9))
        self.lbl_group.setWordWrap(True)  # Bins' summary text is one line per bin —
        # without this, Qt sizes (and stretches) the whole dialog to fit it on one
        # line instead of wrapping, fighting any manual resize.
        layout.addWidget(self.lbl_group)

        btn_row = QHBoxLayout()
        add_stats_export_buttons(
            ctx, self, btn_row,
            get_clipboard_text=self._current_clipboard_text,
            csv_default_name=lambda: f"EventPETH_{self.event_name}_{self.active_view}",
            csv_header=self._current_csv_header,
            get_csv_rows=self._current_csv_rows,
            provenance=self._provenance,
            why_nothing=self._why_nothing,
        )
        self.btn_export = QPushButton("Export Plot")
        self.btn_export.clicked.connect(
            lambda: export_figure_to_file(ctx, self.fig, "EventPETH", self.event_name, provenance=self._provenance())
        )
        btn_row.addWidget(self.btn_export)
        layout.addLayout(btn_row)

        # Right side: per-trial include/exclude checklist — no automatic
        # rejection (std/threshold cutoffs), just a manual way to drop a
        # trial that looks contaminated (movement, a marker that fired on
        # a false trigger, ...) from the heatmap and mean/SEM trace without
        # having to change the event or window. Rebuilt fresh (all checked)
        # every time _run() computes a new trial set, since checkbox state
        # tied to a row index wouldn't mean anything for a different event
        # or window's trial count. Per-trial AUC/Peak/Latency/Mean-Time-
        # Bins are computed here too (see _populate_trial_list) but stay
        # export-only — the CSV/Copy buttons above are the actual way to
        # see them, not this list.
        right = QVBoxLayout()
        right_widget = QWidget()
        right_widget.setLayout(right)
        right_widget.setFixedWidth(TRIALS_WIDTH)
        outer.addWidget(right_widget)
        self.trials_panel = right_widget

        right.addWidget(QLabel("Trials"))
        trial_btn_row = QHBoxLayout()
        btn_select_all = QPushButton("All")
        btn_select_all.clicked.connect(lambda: self._set_all_trials_checked(True))
        trial_btn_row.addWidget(btn_select_all)
        btn_select_none = QPushButton("None")
        btn_select_none.clicked.connect(lambda: self._set_all_trials_checked(False))
        trial_btn_row.addWidget(btn_select_none)
        right.addLayout(trial_btn_row)

        self.trial_list = QListWidget()
        self.trial_list.itemChanged.connect(self._redraw)
        self.trial_list.currentRowChanged.connect(self._on_trial_row)
        right.addWidget(self.trial_list, stretch=1)

        for field in (self.e_pre, self.e_post, self.e_bin):
            field.editingFinished.connect(self.auto.changed)
        self.canvas.setFocusPolicy(Qt.FocusPolicy.ClickFocus)        # (where the arrow keys go once a view button has been clicked)
        self.arrows = []
        for key, step in ((Qt.Key.Key_Left, -1), (Qt.Key.Key_Right, 1)):
            arrow = QShortcut(QKeySequence(key), self)
            arrow.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            arrow.activated.connect(lambda step=step: self._step_trial(step))
            arrow.setEnabled(False)                                    # (the Trials view's)
            self.arrows.append(arrow)
        enter_presses_nothing(self)

        self.finished.connect(lambda _result: self._end_pick())
        self._show_baseline()
        self._run(initial_event_name)

    def _parameters(self):
        """What is on screen as an analyses.py event_peth: the event, the window, the bin width, which trials are
        checked, the time-resolved tests chosen, and the event times themselves (so a replay does not depend on the
        markers as they are later)."""
        return {
            "event": self.event_name, "pre_s": float(self.pre), "post_s": float(self.post), "bin_s": float(self.bin_width),
            "selected_trials": [i + 1 for i in self._selected_trial_indices()],
            "event_times": [float(t) for t in self.groups[self.event_name]],
            **({"events": list(self.pools[self.event_name])} if self.event_name in self.pools else {}),
            **parameters_of(self.time_settings, self.time_alpha)}

    def _provenance(self):
        """The record that goes beside an export (see _parameters), with the consecutive threshold the bootstrap used where it chose one itself."""
        parameters = self._parameters()
        done = self._time_answer()
        if done is not None and parameters.get("time_bootstrap") and done.parameters.get("time_consecutive_s") is not None:
            parameters["time_consecutive_s"] = done.parameters["time_consecutive_s"]
        return {"kind": "event_peth", "parameters": parameters}

    def _on_view_toggled(self, view_id, checked):
        # QButtonGroup fires toggled(False) for the outgoing button and
        # toggled(True) for the incoming one on every switch — only act
        # on the incoming one, or this would redraw twice per click (once
        # with a stale view_id) and briefly set active_view to the wrong
        # value in between.
        if not checked:
            return
        self.active_view = view_id
        trials = view_id == "trials"
        if not trials:
            self.one_trial = None
        for arrow in getattr(self, "arrows", ()):
            arrow.setEnabled(trials)
        if trials:
            self.canvas.setFocus()                              # (the arrow keys are for the trials, not for the view buttons)
        self._redraw()

    # --- one trial at a time (Trials view)

    def _step_trial(self, step):
        """The next trial (or the one before) on its own; past either end, all of them again."""
        if self.peth_result is None or self.active_view != "trials":
            return
        places = [None, *range(self.peth_result["trial_matrix"].shape[0])]
        self._show_trial(places[(places.index(self.one_trial) + step) % len(places)])

    def _show_trial(self, index):
        self.one_trial = index
        self.trial_list.blockSignals(True)
        self.trial_list.setCurrentRow(-1 if index is None else index)
        self.trial_list.blockSignals(False)
        self._redraw()

    def _on_trial_row(self, row):
        """While one trial is shown, clicking another in the list shows that one."""
        if self.one_trial is not None and row >= 0 and row != self.one_trial:
            self._show_trial(row)

    # --- events averaged together

    def _combine(self):
        if engine_busy(self.ctx):
            show_window_toast(self.ctx, "Wait for the current task to finish, then combine events.")
            return
        dlg = _CombineEventsDialog(self, self.base_groups, self.pools.get(self.event_name, [self.event_name]))
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.values():
            return
        names = dlg.values()
        label = names[0] if len(names) == 1 else self._pool(names)
        self.combo_event.setCurrentIndex(self.combo_event.findData(label))            # (which computes it)

    def _pool(self, names):
        """The combined event of `names`, made if there is none yet; returns what it is listed as."""
        label = wanted = api.markers.pooled_event_name(names)
        number = 2
        while label in self.groups and self.pools.get(label) != names:
            label, number = f"{wanted} ({number})", number + 1
        if label not in self.groups:
            sources = api.markers.pool_events(self.base_groups, names)
            self.groups[label], self.pools[label], self.pool_sources[label] = list(sources), list(names), sources
            self.combo_event.addItem(f"{label}  ({len(sources)} occurrences)", userData=label)
            shared = sum(len(self.base_groups[n]) for n in names) - len(sources)
            if shared:
                show_window_toast(self.ctx, f"{shared} occurrence(s) at an instant another of these events has too: counted once")
        return label

    def _on_event_changed(self):
        name = self.combo_event.currentData()
        if name and name != self.event_name:
            self._run(name)

    def _read_window(self):
        default_pre, default_post = get_window(self.ctx)
        try:
            pre = max(0.1, float(self.e_pre.text()))
        except ValueError:
            pre = default_pre
        try:
            post = max(0.1, float(self.e_post.text()))
        except ValueError:
            post = default_post
        return pre, post

    def _rerun_if_changed(self):
        """The window or bin typed is another: the same trials again with it, those unchecked staying so."""
        pre, post = self._read_window()
        if (self.event_name, pre, post, self._bin_width()) != self._ran:
            unchecked = self._unchecked_times()
            self._keep_unchecked = unchecked
            self._run(self.event_name)

    def _run(self, event_name):
        ctx = self.ctx
        self.event_name = event_name
        self.combo_event.setEnabled(False)

        event_times = self.groups[event_name]
        source = (ctx._data_generation, ctx.recording_id)
        pre, post = self._read_window()
        # Snapshotted here (not re-read live in _redraw) so the per-trial bins and the group bins _redraw() computes later always agree on the
        # bin width. What is on screen (self.pre, ...) changes only when the trials for these have come.
        bin_width = self._bin_width()
        errorlog.action("analysis", tool="Event PETH", event=event_name, n_events=len(event_times), pre_s=pre, post_s=post, bin_s=bin_width)
        key, _, _, _ = get_normalized_signal(ctx)
        self.mode_str = signal_short_label(key)
        try:
            ref = recording_ref(ctx)
        except BackendError as e:
            self.combo_event.setEnabled(True)
            show_error(ctx, f"Event PETH failed: {e}")
            return

        def _on_success(answer):
            # The trial matrix was worked out by the analysis engine (compute.event_peth: the normalized signal,
            # smoothed, each trial z-scored against its own baseline) and handed over as .npy files.
            result = decode_arrays(answer["result"]["data"], answer["result"]["directory"], mmap=False)
            self.combo_event.setEnabled(True)
            if result["trial_matrix"].shape[0] == 0:
                show_error(ctx, f"No usable trials for '{event_name}' — all occurrences were "
                                 f"too close to the start/end of the recording for the current window.")
                return
            self.pre, self.post, self.bin_width, self._ran = pre, post, bin_width, (event_name, pre, post, bin_width)
            self.peth_result = result
            self._run_serial, self._source = self._run_serial + 1, source
            self._populate_trial_list(result)
            self._show_baseline()
            self.setWindowTitle(f"Event PETH — {event_name} ({self.mode_str})")
            show_window_toast(ctx, f"Event PETH: {result['trial_matrix'].shape[0]} trial(s) for '{event_name}'")
            self._redraw()

        def _on_error(msg):
            self.combo_event.setEnabled(True)
            self._keep_unchecked = None
            show_error(ctx, f"Event PETH failed: {msg}")

        run_engine(ctx, "compute.event_peth",
                   {"recording": ref, "event_times": [float(t) for t in event_times], "pre": float(pre), "post": float(post)},
                   _on_success, _on_error, label=f"Computing Event PETH for '{event_name}'")

    def _populate_trial_list(self, result):
        """Rebuild the trial checklist (all checked) for a freshly computed
        trial set — called once per _run(), never mutated in place, since
        checkbox state tied to a row index wouldn't carry over correctly
        to a different event or window's trial count.

        Per-trial AUC/peri-event stats are computed once here (independent
        of which trials end up checked) rather than in _redraw — unlike
        the group versions, an individual trial's own stats don't change
        based on what else is checked, so there's no reason to recompute
        them on every checkbox toggle. Kept export-only (see the AUC/
        Peak-Latency/Bins buttons above) rather than shown in this list."""
        self.per_trial_auc = api.stats.auc_matrix(
            result["time_axis"], result["trial_matrix"])["per_trial"]
        self.per_trial_peri = api.stats.peri_event_matrix(
            result["time_axis"], result["trial_matrix"], self.post, self.bin_width)["per_trial"]

        left_out, self._keep_unchecked = self._keep_unchecked or set(), None
        self.one_trial = None
        self.trial_list.blockSignals(True)
        self.trial_list.clear()
        for i, t in enumerate(result["trial_event_times"]):
            item = QListWidgetItem(f"Trial {i + 1} — {t:.2f}s{self._source_of(t)}")
            item.setToolTip(item.text())
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked if float(t) in left_out else Qt.CheckState.Checked)
            self.trial_list.addItem(item)
        self.trial_list.blockSignals(False)
        needed = self.trial_list.sizeHintForColumn(0) + 48 if self.event_name in self.pools else 0     # (48: scroll bar, frame, margins)
        self.trials_panel.setFixedWidth(max(TRIALS_WIDTH, min(needed, TRIALS_WIDTH_MAX)))

    def _source_of(self, t):
        """" · event" for a trial of a combined event: which of them it was."""
        names = self.pool_sources.get(self.event_name, {}).get(float(t))
        return f" · {' & '.join(names)}" if names else ""

    def _bin_width(self):
        """Reads the live "bin (s):" field — for _run(), which
        snapshots the result into self.bin_width. Every other bin
        computation (per-trial in _populate_trial_list, group in _redraw)
        reads self.bin_width instead of this directly, so an edit to the
        field doesn't silently desync per-trial bins from the group's
        until the trials are computed again."""
        try:
            return max(0.01, float(self.e_bin.text()))
        except ValueError:
            return 1.0

    # --- the baseline before each event (analysis/baseline.py) -------------------------------------------------------------

    def _show_baseline(self):
        """The Baseline button says what the trials are compared with, or that a stretch is being dragged."""
        if self._pick is not None:
            self.btn_baseline.setText("Drag on the trace… (Esc cancels)")
            return
        self.btn_baseline.setText(event_label(self.ctx))
        if self.pre is not None:
            self.btn_baseline.setToolTip(event_tooltip(self.ctx, self.pre, self.post))

    def _choose_baseline(self, picked=None):
        """Asks for the baseline (`picked`: the stretch just dragged); while a stretch is being dragged, the button ends that instead."""
        if self._pick is not None:
            self._pick.cancel()
            return
        if engine_busy(self.ctx):
            show_window_toast(self.ctx, "Wait for the current task to finish, then choose the baseline.")
            return
        if self.peth_result is None:
            show_window_toast(self.ctx, "There are no trials to set a baseline on yet.")
            return
        dlg = EventBaselineDialog(self, *event_choice(self.ctx), self.pre, self.post, picked=picked, region=shown_region(self.ctx),
                                  use_region=uses_region(self.ctx))
        code = dlg.exec()
        if code == SELECT_ON_GRAPH:
            self._pick = pick_on_axes(self.ctx, self.canvas, self.ax_line, self._baseline_picked, self._pick_cancelled)
            self._show_baseline()
            show_window_toast(self.ctx, "Drag across the average trace to mark the baseline (Esc cancels)")
        elif code == CHOOSE_REGION:
            self._choose_region()
        elif code == QDialog.DialogCode.Accepted:
            if dlg.uses_region():
                self._use_region()
            else:
                self._apply_baseline(*dlg.values())

    def _baseline_picked(self, start, end):
        if sip.isdeleted(self):
            return
        self._pick = None
        self._show_baseline()
        self._choose_baseline(picked=(round(max(start, -self.pre), 2), round(min(end, self.post), 2)))

    def _pick_cancelled(self):
        if sip.isdeleted(self):
            return
        self._pick = None
        self._show_baseline()

    def _end_pick(self):
        if self._pick is not None:
            self._pick.cancel()

    def _apply_baseline(self, start, end):
        """Makes it the z-score baseline and computes the trials again with it, leaving unchecked what was."""
        if not uses_region(self.ctx) and (start, end) == event_choice(self.ctx):
            return
        unchecked = self._unchecked_times()
        apply_event_baseline(self.ctx, start, end, keep=self)
        self._compute_again(unchecked)

    def _use_region(self):
        """Makes the recording's region the baseline of every trial: the one it has, if it can be used, else one that is asked for."""
        if uses_region(self.ctx):
            if region_problem(self.ctx) is None:
                return
        elif saved_region(self.ctx) is not None:
            unchecked, before = self._unchecked_times(), dict(self.ctx.recording_pipeline)
            use_region(self.ctx, saved_region(self.ctx), keep=self)
            if region_problem(self.ctx) is None:
                self._compute_again(unchecked)
                return
        self._choose_region()

    def _choose_region(self):
        unchecked = self._unchecked_times()

        def _then():
            if not sip.isdeleted(self):
                self._compute_again(unchecked)

        choose_region(self.ctx, then=_then, keep=self)

    def _unchecked_times(self):
        """The event times of the trials that are unchecked, to leave them so when the trials are computed again."""
        if self.peth_result is None:
            return set()
        selected = set(self._selected_trial_indices())
        return {float(t) for i, t in enumerate(self.peth_result["trial_event_times"]) if i not in selected}

    def _compute_again(self, unchecked):
        self._keep_unchecked = unchecked
        self._show_baseline()
        self._run(self.event_name)

    # --- the time-resolved tests -------------------------------------------------------------------------------------------

    def _show_time_views(self):
        """The Clusters and Interval views are there while their test is chosen; the button's tooltip says what is."""
        shown = {view: bool(self.time_settings.get(setting)) for view, (setting, _) in TIME_VIEWS.items()}
        for view, on in shown.items():
            self._view_buttons[view].setVisible(on)
        if shown.get(self.active_view) is False:
            self._view_buttons["zscore"].setChecked(True)
        self.btn_time.setToolTip("Where in time the response differs from zero: cluster-based permutation and bootstrap intervals. "
                                 f"Chosen now: {short_text(self.time_settings)}.")

    def _choose_time_tests(self):
        dlg = TimeTestsDialog(self, self.time_settings, self.time_alpha,
                              about="Tests of the mean of the checked trials against zero, at the times outside the baseline each trial was z-scored against.")
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.time_settings, self.time_alpha = dlg.values()
        keep_in(self.ctx.settings, TIME_SETTING, self.time_settings, self.time_alpha)
        from ..context import save_settings                              # (looked up now, as Options does: a test that patches it is obeyed)
        save_settings(self.ctx.settings)
        errorlog.action("event_peth_time_tests", tests=short_text(self.time_settings), alpha=self.time_alpha)
        self._time_asked, self._time_done, self._time_problem = None, None, ""             # (Apply asks again, whatever became of the last time)
        self._show_time_views()
        self._redraw()

    def _time_key(self):
        """What the time-resolved tests on screen would be of, or None if none is chosen or there is no trial to test."""
        selected = self._selected_trial_indices()
        if not is_on(self.time_settings) or self.peth_result is None or not selected:
            return None
        return self._run_serial, tuple(selected), tuple(sorted(self.time_settings.items())), self.time_alpha

    def _time_answer(self):
        """The tests' WindowResult for what is on screen now, or None."""
        key = self._time_key()
        return self._time_done[1] if key is not None and self._time_done is not None and self._time_done[0] == key else None

    def _ask_time_tests(self):
        """Has the engine make the tests of what is on screen, unless this has been asked before or an earlier request is still at work: its answer redraws,
        and what is on screen by then is asked for."""
        key = self._time_key()
        if key is None or key == self._time_asked or (self._time_request is not None and not self._time_request.done()):
            return
        if (self.ctx._data_generation, self.ctx.recording_id) != self._source:
            self._time_problem = "Time-resolved tests are made on the recording these trials came from, which is no longer the one open."
            return
        heard = []

        def _say(problem="", result=None):
            heard.append(True)
            if sip.isdeleted(self):                                     # (the window was closed meanwhile)
                return
            if result is not None:
                self._time_done = (key, result)
            self._time_problem = problem
            if not self._asking:
                self._redraw()

        def _failed(message):
            show_error(self.ctx, f"Time-resolved tests failed: {message}")
            _say(f"Time-resolved tests failed: {message}")

        previous = self._time_asked
        self._time_asked, self._time_problem = key, ""
        self._asking = True
        try:
            request = request_analysis(self.ctx, "event_peth", self._parameters(), lambda result: _say(result=result), label="Time-resolved tests",
                                       on_error=_failed, only=TIME_TABLES,
                                       on_cancel=lambda: _say("Time-resolved tests were cancelled (press Time tests… and Apply to make them)."))
        finally:
            self._asking = False
        if request is None and not heard:                               # not sent (the engine was busy): the next redraw asks again
            self._time_asked = previous
        else:
            self._time_request = request

    def _time_shown(self):
        """(the test tables to mark on the figure, the lines to say under it) for what is on screen."""
        if not is_on(self.time_settings):
            return {}, []
        done = self._time_answer()
        if done is not None:
            return done.tables, time_lines(done.tables, done.notes, self.time_alpha)
        if self._time_key() is None:
            return {}, ["Time-resolved tests: no trial is checked."]
        if self._time_problem:
            return {}, [self._time_problem]
        if self._time_request is not None and not self._time_request.done():
            return {}, ["Time-resolved tests: working…"]
        return {}, ["Time-resolved tests: not made (press Time tests… and Apply to make them)."]

    def _time_table(self):
        """The table of the test view on screen, or None."""
        done = self._time_answer()
        return None if done is None or self.active_view not in TIME_VIEWS else done.tables.get(TIME_VIEWS[self.active_view][1])

    def _csv_header_time(self):
        table = self._time_table()
        return [] if table is None else list(table.columns)

    def _time_csv_rows(self):
        table = self._time_table()                                       # the library's table as it is, so that a replay can be checked against it
        return [] if table is None else [list(row) for row in table.itertuples(index=False, name=None)]

    def _why_nothing(self):
        """Why a test view has nothing to export, or None for the other views and before the tests are made."""
        done = self._time_answer()
        if done is None or self.active_view not in TIME_VIEWS:
            return None
        notes = " ".join(time_lines({}, done.notes, self.time_alpha))
        what = "There is no cluster to export: no time point passed the cluster-forming threshold." if self.active_view == "clusters" else \
            "There is no interval to export."
        return f"{what} {notes}".strip()

    def _bin_edges(self):
        """Bin edges shared by every trial + the group row — all computed
        from the same self.post/self.bin_width, so column count/labels stay
        consistent across the whole CSV regardless of which row it's for.
        Falls back to the group's own bins (set any time _redraw ran) if
        no trial exists yet to read them from."""
        if self.per_trial_peri:
            return self.per_trial_peri[0]["mean_bins"]
        if self.last_group_peri is not None:
            return self.last_group_peri["mean_bins"]
        return []

    # --- view dispatch: the single Export/Copy button pair delegates to
    # whichever of these matches self.active_view (set by the toggle row) ---

    def _current_csv_header(self):
        return {"zscore": self._csv_header_zscore, "trials": self._csv_header_trials,
                "auc": self._csv_header_auc, "peak": self._csv_header_peak,
                "bins": self._csv_header_bins,
                "clusters": self._csv_header_time, "interval": self._csv_header_time}[self.active_view]()

    def _current_csv_rows(self):
        return {"zscore": self._zscore_csv_rows, "trials": self._trials_csv_rows,
                "auc": self._auc_csv_rows, "peak": self._peak_csv_rows,
                "bins": self._bins_csv_rows,
                "clusters": self._time_csv_rows, "interval": self._time_csv_rows}[self.active_view]()

    def _current_clipboard_text(self):
        if self.active_view == "bins":                 # the window lists the first few bins of a long list; Copy takes every one
            return self._group_bins_summary_text(full=True) or self.lbl_group.text()
        return self.lbl_group.text()

    def _csv_header_zscore(self):
        return ["time_from_event_s", "z_score"]

    def _zscore_csv_rows(self):
        if self.peth_result is None or self.last_mean_trace is None:
            return []
        time_axis = self.peth_result["time_axis"]
        return [[f"{t:.4f}", f"{z:.6g}"] for t, z in zip(time_axis, self.last_mean_trace)]

    def _csv_header_trials(self):
        return ["Trial", "Trial Event Time (s)", "time_from_event_s", "z_score"]

    def _trials_csv_rows(self):
        # Exactly the traces currently drawn (checked trials only) — unlike
        # AUC/Peak/Bins there's no group aggregate row here, since the
        # whole point of this view is the individual traces, not a stat
        # derived from them.
        if self.peth_result is None:
            return []
        time_axis = self.peth_result["time_axis"]
        matrix = self.peth_result["trial_matrix"]
        trial_times = self.peth_result["trial_event_times"]
        rows = []
        for i in self._selected_trial_indices():
            for t, z in zip(time_axis, matrix[i]):
                rows.append([i + 1, f"{trial_times[i]:.4f}", f"{t:.4f}", f"{z:.6g}"])
        return rows

    def _csv_header_auc(self):
        return ["Trial", "Trial Event Time (s)", "Total AUC", "Positive AUC", "Negative AUC", "Checked"]

    def _auc_csv_rows(self):
        if self.peth_result is None:
            return []
        checked = set(self._selected_trial_indices())
        rows = []
        for i, t in enumerate(self.peth_result["trial_event_times"]):
            a = self.per_trial_auc[i]
            rows.append([i + 1, f"{t:.4f}", f"{a['total_auc']:.6g}",
                         f"{a['positive_auc']:.6g}", f"{a['negative_auc']:.6g}", i in checked])
        g = self.last_group_auc if self.last_group_auc is not None else \
            {"total_auc": 0.0, "positive_auc": 0.0, "negative_auc": 0.0}
        rows.append(["GROUP (checked only)", "", f"{g['total_auc']:.6g}",
                     f"{g['positive_auc']:.6g}", f"{g['negative_auc']:.6g}", ""])
        return rows

    def _csv_header_peak(self):
        return ["Trial", "Trial Event Time (s)", "Peak Amplitude", "Time-to-Peak (s)", "Checked"]

    def _peak_csv_rows(self):
        if self.peth_result is None:
            return []
        checked = set(self._selected_trial_indices())
        rows = []
        for i, t in enumerate(self.peth_result["trial_event_times"]):
            p = self.per_trial_peri[i]
            rows.append([i + 1, f"{t:.4f}", f"{p['peak_amplitude']:.6g}",
                         f"{p['latency']:.6g}", i in checked])
        gp = self.last_group_peri if self.last_group_peri is not None else \
            {"peak_amplitude": 0.0, "latency": 0.0}
        rows.append(["GROUP (checked only)", "", f"{gp['peak_amplitude']:.6g}",
                     f"{gp['latency']:.6g}", ""])
        return rows

    def _csv_header_bins(self):
        header = ["Trial", "Trial Event Time (s)"]
        header += [f"Bin {r}s Mean" for r in api.stats.bin_ranges(self._bin_edges())]
        header.append("Checked")
        return header

    def _bins_csv_rows(self):
        if self.peth_result is None:
            return []
        checked = set(self._selected_trial_indices())
        n_bins = len(self._bin_edges())
        rows = []
        for i, t in enumerate(self.peth_result["trial_event_times"]):
            p = self.per_trial_peri[i]
            row = [i + 1, f"{t:.4f}"] + [f"{b['mean']:.6g}" for b in p["mean_bins"]]
            row.append(i in checked)
            rows.append(row)
        gp = self.last_group_peri if self.last_group_peri is not None else {"mean_bins": []}
        # gp['mean_bins'] is legitimately [] when 0 trials are checked
        # (nothing to compute bins from) — pad to n_bins so this row still
        # lines up under the header's fixed bin columns either way.
        bin_means = [f"{b['mean']:.6g}" for b in gp["mean_bins"]]
        group_row = ["GROUP (checked only)", ""] + bin_means + [""] * (n_bins - len(bin_means))
        group_row.append("")
        rows.append(group_row)
        return rows

    def _group_bins_summary_text(self, full=False):
        """The group's mean in each time bin, one "start-ends: mean" after another. In the window only the first MAX_BINS_SHOWN are listed
        (a bin of 0.01 s over 20 s is 2000 of them, which would leave no room for the plot), then how many more there are; `full` is every one."""
        gp = self.last_group_peri
        if not gp or not gp.get("mean_bins"):
            return ""
        bins = gp["mean_bins"]
        names = api.stats.bin_ranges(bins)
        shown = len(bins) if full else min(len(bins), MAX_BINS_SHOWN)
        text = "Group Mean Time Bins — " + "  ".join(f"{names[i]}s: {bins[i]['mean']:.2f}" for i in range(shown))
        if shown < len(bins):
            text += f"  … and {len(bins) - shown} more bins (Export CSV has every one)"
        return text

    def _set_all_trials_checked(self, checked):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.trial_list.blockSignals(True)
        for i in range(self.trial_list.count()):
            self.trial_list.item(i).setCheckState(state)
        self.trial_list.blockSignals(False)
        self._redraw()

    def _selected_trial_indices(self):
        return [i for i in range(self.trial_list.count())
                if self.trial_list.item(i).checkState() == Qt.CheckState.Checked]

    def _redraw(self):
        if self.peth_result is None:
            return
        result = self.peth_result
        time_axis = result["time_axis"]
        matrix = result["trial_matrix"]

        # Mean/SEM recomputed here from just the checked trials — not
        # result["mean_trace"]/["sem_trace"], which cover every usable
        # trial regardless of the checklist. pl.compute_group_stats uses
        # the same formula compute_event_zscore_peth() uses internally
        # for its own full-trial-set mean/SEM (ddof=1, zero SEM if <2
        # trials, zero mean+SEM if 0 trials).
        selected = self._selected_trial_indices()
        sub_matrix = matrix[selected] if selected else matrix[:0]
        n_total = matrix.shape[0]
        n_selected = sub_matrix.shape[0]
        mean_trace, sem_trace = api.stats.group_stats(sub_matrix)

        self.lbl_trials.setText(f"{n_selected} of {n_total} trial(s)")
        self.last_mean_trace = mean_trace

        # Both group stats are kept up to date every redraw regardless of
        # which view is active — switching to AUC/Peak/Bins and exporting
        # immediately must reflect the current trial selection, not
        # whatever was last computed while that view happened to be active.
        self.last_group_auc = api.stats.auc_from_trace(time_axis, mean_trace) if n_selected > 0 else \
            {"total_auc": 0.0, "positive_auc": 0.0, "negative_auc": 0.0}
        g = self.last_group_auc

        self.last_group_peri = api.stats.peri_event_from_trace(
            time_axis, mean_trace, self.post, self.bin_width) if n_selected > 0 else \
            {"peak_amplitude": 0.0, "latency": 0.0, "mean_bins": []}
        gp = self.last_group_peri

        if self.active_view == "auc":
            self.lbl_group.setText(
                f"Group AUC — total: {g['total_auc']:.2f}  +: {g['positive_auc']:.2f}  "
                f"-: {g['negative_auc']:.2f}  (n={n_selected})"
            )
        elif self.active_view == "peak":
            self.lbl_group.setText(
                f"Group Peak: {gp['peak_amplitude']:.2f} @ +{gp['latency']:.2f}s  (n={n_selected})"
            )
        elif self.active_view == "bins":
            self.lbl_group.setText(self._group_bins_summary_text() or f"(n={n_selected})")
        elif self.active_view == "trials" and self.one_trial is None:
            self.lbl_group.setText(f"Individual trial Z-Score traces — {n_selected} of {n_total} trial(s)     ← → look at one at a time")
        elif self.active_view == "trials":
            i = self.one_trial
            t, peri = float(result["trial_event_times"][i]), self.per_trial_peri[i]
            left_out = "" if i in selected else " · left out of the average"
            self.lbl_group.setText(f"Trial {i + 1} of {n_total} — {t:.2f}s{self._source_of(t)} · peak {peri['peak_amplitude']:.2f} @ +{peri['latency']:.2f}s · "
                                   f"AUC {self.per_trial_auc[i]['total_auc']:.2f}{left_out}     ← → next / back")
        else:  # zscore, and the views of the time-resolved tests
            self.lbl_group.setText(f"Group Z-Score trace — {n_selected} of {n_total} trial(s)")

        self._ask_time_tests()
        time_tables, lines = self._time_shown()
        if lines and self.active_view != "trials":
            self.lbl_group.setText("\n".join([self.lbl_group.text(), *lines]))

        # The figure is figures/draw.py's, the same one Open Results draws from the exported CSV: the checked trials only,
        # each row labelled with the trial's own number.
        self.ax_heat, self.ax_line = figures.draw_event_peth(
            self.fig, time_axis=time_axis, trial_matrix=sub_matrix, trial_numbers=[i + 1 for i in selected],
            pre=self.pre, post=self.post, bin_s=self.bin_width, view=self.active_view,
            sort_by_peak=self.sort_combo.currentText() == self.SORT_PEAK_AMPLITUDE, signal_label=self.mode_str,
            event_name=self.event_name, time_tables=time_tables, time_alpha=self.time_alpha,
            one=None if self.one_trial is None or self.active_view != "trials" else (matrix[self.one_trial], self.one_trial + 1))
        self.editable_figure.drawn()
        if self._pick is not None:                                       # the drag is taken up on the new axes
            self._pick.move_to(self.ax_line)


def launch_event_peth(ctx):
    if ctx.cache is None or ctx.cache.get('source') != 'TDT':
        show_error(ctx, "Event PETH is only available for TDT data.")
        return

    groups = _group_markers_by_name(ctx)
    if not groups:
        show_error(ctx, "No events found in this recording.")
        return

    def _open():
        present(ctx, _EventPethResultsDialog(ctx.win, ctx, groups, sorted(groups.keys())[0]), "Event PETH")

    with_region(ctx, _open)                                    # (a region the recording does not have yet: chosen first)
