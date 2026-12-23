"""
analysis/baseline.py
--------------------
The baselines a person chooses where they look at the data, each behind a button that says which is in use, each a small window with Apply:

    Event PETH ▸ Baseline: …     what every z-score is made against: a stretch before each event (zscore.baseline_start_s / baseline_end_s), or one region of
                                 the recording for all its events (zscore.reference). The z-score is made when an analysis runs, so it is applied to the
                                 recording on screen at once, without reading it again
    status bar ▸ Z-score region  that region: a stretch of the recording's dF/F the person trusts, chosen on the recording and saved with it (shown while
                                 z-scores are against a region). with_region() asks for one before anything is z-scored against a region that is not there
    status bar ▸ Baseline: …     the recording's dF/F baseline F0 (dff.f0_method and its settings). That is the signal itself, so the recording is read again

The choices are pipeline options (Options ▸ Pipeline options…): one setting, shown where it is used. In each window the stretch can be dragged on a graph
(plot/section_pick.py). What an option means and what it allows is the library's.
"""

import html

from PyQt6 import sip
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QDialog, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QRadioButton, QToolButton, QVBoxLayout

from ..app import errorlog
from ..app.background import run_engine
from ..app.pipeline_dialog import OptionEditor, confirm_reload, holds_unsaved_work
from ..app.toasts import show_error, show_window_toast
from ..backend import api
from ..plot.section_pick import pick_on_recording

SELECT_ON_GRAPH = 2                    # a baseline window closes with this when "Select on graph" is pressed (1 is accepted, 0 rejected)
CHOOSE_REGION = 3                      # the window before each event closes with this when "Choose region…" is pressed

START, END = "zscore.baseline_start_s", "zscore.baseline_end_s"
REFERENCE, REGION, EACH_EVENT = "zscore.reference", "recording_region", "each_event"
REGION_START, REGION_END = "zscore.region_start_s", "zscore.region_end_s"
F0_OPTIONS = ("dff.f0_method", "dff.f0_window_s", "dff.f0_percentile", "dff.f0_start_s", "dff.f0_end_s")
F0_LABELS = {
    "double_exponential": "Double-exponential fit (photobleaching)",
    "single_exponential": "Single-exponential fit",
    "linear": "Linear fit",
    "fitted_isosbestic": "The fitted 415 nm channel",
    "running_mean": "Moving average",
    "running_median": "Running median",
    "running_percentile": "Running percentile",
    "section_mean": "Average of one section (a flat F0)",
}


def _gray(text):
    label = QLabel(text)
    label.setStyleSheet("color: gray;")
    label.setWordWrap(True)
    return label


def _red():
    label = QLabel()
    label.setStyleSheet("color: #c62828;")
    label.setWordWrap(True)
    label.hide()
    return label


def engine_busy(ctx):
    running = ctx._bg_request
    return running is not None and not running.done()


def _keep_setting(ctx, values):
    """Puts the pipeline option values chosen into the settings, as Options keeps them (only those that are not their default); returns the settings' pipeline
    as it was."""
    from ..context import save_settings                              # (looked up now, as Options does: a test that patches it is obeyed)
    from ..loading.common import pipeline_settings                   # (loading imports the window, which imports the analyses)

    before = dict(ctx.settings.get("pipeline") or {})
    chosen = pipeline_settings(ctx)
    defaults = api.pipeline.describe()["defaults"]
    for name, value in values.items():
        if value == defaults.get(name):
            chosen.pop(name, None)
        else:
            chosen[name] = value
    ctx.settings["pipeline"] = chosen
    save_settings(ctx.settings)
    return before


# --- the baseline before each event ----------------------------------------------------------------------------------------------------------------

def event_choice(ctx):
    """(start, end) of the z-score baseline in force for the recording, in seconds from the event; start None: from where the window around the event starts."""
    return ctx.recording_pipeline.get(START), ctx.recording_pipeline.get(END, 0.0)


def event_label(ctx):
    if uses_region(ctx):
        stretch = shown_region(ctx)
        return "Baseline: choose a region…" if stretch is None else f"Baseline: region {stretch_text(stretch)}"
    start, end = event_choice(ctx)
    if start is None:
        return "Baseline: before event" if end == 0 else f"Baseline: up to {end:g} s"
    return f"Baseline: {start:g} to {end:g} s"


def event_tooltip(ctx, pre, post):
    spread = "median and MAD" if ctx.recording_pipeline.get("zscore.statistic") == "median_mad" else "mean and SD"
    if uses_region(ctx):
        stretch = shown_region(ctx)
        which = "one region of the recording (none chosen yet)" if stretch is None else f"the region {stretch_text(stretch)} of the recording"
        return f"Every event of this recording is z-scored against {which} ({spread}). Click to choose another baseline."
    first, last = api.stats.event_baseline(ctx.recording_pipeline, pre, post)
    return f"Each trial is z-scored against {first:g} to {last:g} s from its event ({spread}). Click to choose another stretch."


class EventBaselineDialog(QDialog):
    """What each trial is compared with: everything before the event, a stretch of one's own, or one region of the recording for all of them. `start`, `end`
    are the stretch in force (start None: from the start of the window); `picked` is a stretch just dragged on the graph; `region` the recording's region
    as shown (None: none chosen), `use_region` whether that is what is in force. Closes accepted (uses_region(), values()), rejected, with SELECT_ON_GRAPH,
    or with CHOOSE_REGION."""

    def __init__(self, parent, start, end, pre, post, picked=None, region=None, use_region=False):
        super().__init__(parent)
        self.pre, self.post = float(pre), float(post)
        self.initial = (start, end)
        self.setWindowTitle("Baseline before each event")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Compare each trial with"))
        self.radio_before = QRadioButton("everything before the event")
        layout.addWidget(self.radio_before)

        row = QHBoxLayout()
        self.radio_section = QRadioButton("a stretch:  from")
        row.addWidget(self.radio_section)
        shown_start, shown_end = picked if picked is not None else (start, end)
        self._start_unset = shown_start is None and shown_end != 0           # "up to -1 s": the start goes on following the window unless it is typed
        self.spin_start = self._spin(-self.pre if shown_start is None else shown_start)
        row.addWidget(self.spin_start)
        row.addWidget(QLabel("until"))
        self.spin_end = self._spin(shown_end)
        row.addWidget(self.spin_end)
        self.btn_pick = QPushButton("Select on graph")
        self.btn_pick.setToolTip("Closes this window; drag across the average trace, and it comes back with the times filled in.")
        self.btn_pick.clicked.connect(lambda: self.done(SELECT_ON_GRAPH))
        row.addWidget(self.btn_pick)
        row.addStretch(1)
        layout.addLayout(row)

        region_row = QHBoxLayout()
        self.radio_region = QRadioButton("one region of the recording, the same for every event" + (f" ({stretch_text(region)})" if region else ""))
        region_row.addWidget(self.radio_region)
        self.btn_region = QPushButton("Change region…" if region else "Choose region…")
        self.btn_region.setToolTip("Closes this window and asks for the stretch of the recording whose mean and SD z-score every event.")
        self.btn_region.clicked.connect(lambda: self.done(CHOOSE_REGION))
        region_row.addWidget(self.btn_region)
        region_row.addStretch(1)
        layout.addLayout(region_row)

        if use_region and picked is None:
            self.radio_region.setChecked(True)
        else:
            (self.radio_before if picked is None and start is None and end == 0 else self.radio_section).setChecked(True)
        self.spin_start.valueChanged.connect(self._start_typed)
        self.spin_end.valueChanged.connect(lambda _v: self.radio_section.setChecked(True))

        layout.addWidget(_gray("A stretch is in seconds from the event (before it is negative); a region is a stretch of the recording itself. Every "
                               "z-score of this recording is made against what is chosen, and the choice is kept as the pipeline's z-score baseline "
                               "(Options ▸ Pipeline options) for the recordings you open next; each of those has a region of its own."))
        self.problem = _red()
        layout.addWidget(self.problem)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_apply = QPushButton("Apply")
        self.btn_apply.setDefault(True)
        self.btn_apply.clicked.connect(self._apply)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        buttons.addWidget(self.btn_apply)
        buttons.addWidget(btn_cancel)
        layout.addLayout(buttons)

    def _spin(self, value):
        spin = QDoubleSpinBox()
        spin.setRange(min(-self.pre, value), max(self.post, value))        # a saved stretch outside this window is shown as it is
        spin.setDecimals(3)
        spin.setSingleStep(0.5)
        spin.setSuffix(" s")
        spin.setValue(value)
        return spin

    def _start_typed(self, _value):
        self._start_unset = False
        self.radio_section.setChecked(True)

    def uses_region(self):
        return self.radio_region.isChecked()

    def values(self):
        """(start, end) of the stretch before each event as the window stands."""
        if self.radio_before.isChecked():
            return None, 0.0
        shown = (None if self._start_unset else round(self.spin_start.value(), 3)), round(self.spin_end.value(), 3)
        kept = tuple(None if v is None else round(v, 3) for v in self.initial)
        return self.initial if shown == kept else shown                    # (untouched: exactly what it was, not what a box shows of it)

    def _apply(self):
        start, end = self.values()
        if not self.uses_region() and (start, end) != self.initial and (start, end) != (None, 0.0):
            try:
                api.stats.check_event_baseline(start, end, self.pre, self.post)
            except ValueError as e:
                self.problem.setText(str(e))
                self.problem.show()
                return
        self.accept()


def _use(ctx, values, keep=None):
    """Sends `values` (z-score options) with every analysis of the recording on screen from now on. The analysis windows made against the old ones are
    closed, but for `keep` (the one that asked, which computes again)."""
    ctx.live_pipeline = {**ctx.live_pipeline, **values}
    ctx.recording_pipeline = {**ctx.recording_pipeline, **values}
    workspace = getattr(ctx, "workspace", None)
    if workspace is not None:
        if keep is not None:
            workspace.up_to_date(keep)
        workspace.check_basis()
    refresh_region_button(ctx)


def apply_event_baseline(ctx, start, end, keep=None):
    """Makes (start, end) seconds from each event the z-score baseline: kept as the pipeline option, and sent with every analysis of the recording on screen
    from now on (see _use for `keep`)."""
    values = {START: start, END: end}
    if uses_region(ctx):
        values[REFERENCE] = EACH_EVENT                        # (back from a region: said by name, for the engine holds the region's setting)
    _keep_setting(ctx, {REFERENCE: EACH_EVENT, **values})
    errorlog.action("event_baseline", start_s=start, end_s=end)
    _use(ctx, values, keep)


# --- one region of the recording -------------------------------------------------------------------------------------------------------------------

def uses_region(ctx):
    """Whether z-scores of the recording on screen are against one region of it."""
    return bool(ctx.recording_pipeline) and api.stats.uses_region(ctx.recording_pipeline)


def region_available(ctx):
    """Whether the recording on screen can have a region chosen: one the engine holds."""
    return ctx.cache is not None and ctx.recording_id is not None and REFERENCE in ctx.recording_pipeline


def saved_region(ctx):
    """The recording's region, (start, end) in seconds of the recording as recorded, or None."""
    start, end = ctx.recording_pipeline.get(REGION_START), ctx.recording_pipeline.get(REGION_END)
    return None if start is None or end is None else (start, end)


def shown_region(ctx):
    """The recording's region on its axis as shown now (its splices applied), or None."""
    region = saved_region(ctx)
    if region is None:
        return None
    return tuple(round(api.recording.spliced_time(t, ctx._active_splices), 2) for t in region)


def stretch_text(stretch):
    return f"{stretch[0]:g}–{stretch[1]:g} s"


def trace_of(cache):
    """The recording's dF/F, for checking a region of it; a source with no one trace (Oxysoft) has only its times checked."""
    try:
        return api.recording.normalized_signal(cache)[2]
    except KeyError:
        return cache["x"]


def region_problem(ctx):
    """Why the recording on screen cannot be z-scored against its region, in words; None if it can, or no region is asked for."""
    if not uses_region(ctx) or ctx.cache is None:
        return None
    return api.stats.region_problem(ctx.recording_pipeline, ctx._active_splices, ctx.cache["x"], trace_of(ctx.cache))


def recorded_stretch(splices, stretch):
    """A stretch of a recording's axis as shown after `splices`, in seconds of the recording as recorded (what is saved)."""
    return tuple(round(api.recording.recorded_time(t, splices), 3) for t in stretch)


def save_region(ctx, source, region):
    """Saves `region` ((start, end) in seconds of the recording as recorded) with the recording at `source`, as the engine's saved.pipeline does."""
    if not source:
        return None
    return run_engine(ctx, "saved.pipeline", {"recording": source, "set": {REGION_START: region[0], REGION_END: region[1]}}, lambda _answer: None,
                      lambda message: show_error(ctx, f"The baseline region could not be saved with the recording (it is used until it is closed):\n{message}"),
                      exclusive=False)


def use_region(ctx, region, keep=None):
    """Makes z-scores of the recording on screen against `region` ((start, end) in seconds as recorded): the setting becomes \"one region of each
    recording\", and this recording's region is that one (see _use for `keep`). Saving it with the recording is save_region's."""
    _keep_setting(ctx, {REFERENCE: REGION})
    errorlog.action("baseline_region", start_s=region[0], end_s=region[1])
    _use(ctx, {REFERENCE: REGION, REGION_START: region[0], REGION_END: region[1]}, keep)


def take_region(ctx, region):
    """The recording on screen has been given `region` (seconds as recorded) from elsewhere (a group's region window): it uses it from now on, without
    changing what z-scores are against."""
    _use(ctx, {REGION_START: region[0], REGION_END: region[1]})


def apply_region(ctx, start, end, keep=None):
    """Makes the stretch from `start` to `end` of the recording as shown now its baseline region, and saves it with the recording."""
    region = saved_region(ctx) if (start, end) == shown_region(ctx) else recorded_stretch(ctx._active_splices, (start, end))   # (untouched: exactly it)
    use_region(ctx, region, keep)
    save_region(ctx, ctx.cache.get("source_path"), region)


class RegionDialog(QDialog):
    """The baseline region of the recording on screen: from and until, typed or dragged on its plot. `stretch` is what to show, on the axis as shown (None:
    none chosen yet); `lead` says why it is being asked. Closes accepted (values()), rejected, or with SELECT_ON_GRAPH."""

    def __init__(self, parent, ctx, stretch=None, lead=None):
        super().__init__(parent)
        self.ctx = ctx
        self.initial = None if stretch is None else (float(stretch[0]), float(stretch[1]))
        self.setWindowTitle("Z-score baseline region")
        layout = QVBoxLayout(self)
        if lead:
            said = QLabel(f"<b>{html.escape(lead)}</b>")
            said.setWordWrap(True)
            layout.addWidget(said)
        asked = QLabel("Choose a stretch of this recording's dF/F that you trust (no artefacts, no drift). Its mean and SD z-score every event of "
                       "this recording.")
        asked.setWordWrap(True)
        layout.addWidget(asked)

        x = ctx.cache["x"]
        first, last = float(x[0]), float(x[-1])
        shown = self.initial or (first, first)
        row = QHBoxLayout()
        self.spins = []
        for word, value in zip(("From", "until"), shown):
            row.addWidget(QLabel(word))
            spin = QDoubleSpinBox()
            spin.setRange(min(first, value), max(last, value))
            spin.setDecimals(2)
            spin.setSuffix(" s")
            spin.setValue(value)
            row.addWidget(spin)
            self.spins.append(spin)
        self.spin_start, self.spin_end = self.spins
        self._shown = (self.spin_start.value(), self.spin_end.value())
        self.btn_pick = QPushButton("Select on the recording")
        self.btn_pick.setToolTip("Closes this window; drag across the recording's plot to mark the region, and it comes back with the times filled in.")
        self.btn_pick.clicked.connect(lambda: self.done(SELECT_ON_GRAPH))
        row.addWidget(self.btn_pick)
        row.addStretch(1)
        layout.addLayout(row)

        layout.addWidget(_gray("Seconds on the recording as shown now. It is saved with the recording, so every analysis of it, and a group analysis, "
                               "uses it."))
        self.problem = _red()
        layout.addWidget(self.problem)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_apply = QPushButton("Apply")
        self.btn_apply.clicked.connect(self._apply)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        buttons.addWidget(self.btn_apply)
        buttons.addWidget(btn_cancel)
        layout.addLayout(buttons)
        (self.btn_pick if self.initial is None else self.btn_apply).setDefault(True)
        self.setMinimumWidth(460)

    def values(self):
        """(start, end) as the window stands, on the axis as shown; None if nothing has been chosen."""
        now = (self.spin_start.value(), self.spin_end.value())
        if now == self._shown:
            return self.initial                                          # (untouched: exactly what it was, not what a box shows of it)
        return round(now[0], 2), round(now[1], 2)

    def _apply(self):
        values = self.values()
        if values is None or not values[0] < values[1]:
            reason = "Choose a region first: type where it starts and ends, or select it on the recording."
        else:
            recorded = recorded_stretch(self.ctx._active_splices, values)
            options = {**self.ctx.recording_pipeline, REFERENCE: REGION, REGION_START: recorded[0], REGION_END: recorded[1]}
            reason = api.stats.region_problem(options, self.ctx._active_splices, self.ctx.cache["x"], trace_of(self.ctx.cache))
        if reason:
            self.problem.setText(reason)
            self.problem.show()
            return
        self.accept()


def choose_region(ctx, then=None, lead=None, keep=None, stretch=None, back_to=None):
    """Asks for the baseline region of the recording on screen, applies it and calls then(). While one is being dragged on the plot, this ends that
    instead. `stretch` is what the window starts with (the recording's region if left out); `back_to` the tab to return to after a drag."""
    pick = ctx.region_pick
    if pick is not None and not pick.done:
        pick.cancel()
        return
    if not region_available(ctx):
        show_window_toast(ctx, "A baseline region belongs to a recording — open one first.")
        return
    if engine_busy(ctx):
        show_window_toast(ctx, "Wait for the current task to finish, then choose the region.")
        return
    dlg = RegionDialog(ctx.win, ctx, shown_region(ctx) if stretch is None else stretch, lead)
    code = dlg.exec()
    if code == SELECT_ON_GRAPH:
        _pick_region(ctx, then, lead, keep, back_to)
        return
    _go_back(ctx, back_to)
    if code == QDialog.DialogCode.Accepted:
        apply_region(ctx, *dlg.values(), keep=keep)
        if then is not None:
            then()


def _go_back(ctx, tab):
    workspace = getattr(ctx, "workspace", None)
    if workspace is not None and tab is not None and not sip.isdeleted(tab) and workspace.indexOf(tab) >= 0:
        workspace.setCurrentWidget(tab)


def _pick_region(ctx, then, lead, keep, back_to):
    serial = ctx.recording_serial
    workspace = getattr(ctx, "workspace", None)
    if workspace is not None:
        if back_to is None:
            back_to = workspace.currentWidget()
        workspace.show_recording()

    def _picked(start, end):
        ctx.region_pick = None
        refresh_region_button(ctx)
        if ctx.recording_serial != serial or ctx.cache is None:
            return
        x = ctx.cache["x"]
        stretch = (round(max(start, float(x[0])), 2), round(min(end, float(x[-1])), 2))
        choose_region(ctx, then, lead, keep, stretch, back_to)

    def _cancelled():
        ctx.region_pick = None
        refresh_region_button(ctx)

    ctx.region_pick = pick_on_recording(ctx, _picked, _cancelled)
    refresh_region_button(ctx)
    show_window_toast(ctx, "Drag across the recording to mark the baseline region (Esc cancels)")


def with_region(ctx, proceed, keep=None):
    """Runs proceed() once the recording on screen has what its z-scores need: at once, unless they are against a region it does not have (or no longer can
    use) — then the region is asked for first, and proceed() runs when it has been chosen."""
    problem = region_problem(ctx)
    if problem is None:
        proceed()
        return
    if not region_available(ctx):
        show_error(ctx, problem)
        return
    lead = "A z-score needs a baseline region of this recording first." if saved_region(ctx) is None else problem[0].upper() + problem[1:]
    choose_region(ctx, then=proceed, lead=lead, keep=keep)


def ask_for_region_if_missing(ctx):
    """After the pipeline options have been applied: if z-scores are now against a region the recording on screen does not have, asks for it."""
    if region_problem(ctx) is None:
        return
    serial = ctx.recording_serial

    def _ask():
        if ctx.recording_serial == serial and region_problem(ctx) is not None:
            choose_region(ctx, lead="Z-scores are now against a region of each recording. Choose this one's.")

    QTimer.singleShot(0, _ask)                                       # (after the load that applied the options is over with)


def build_region_button(ctx):
    """The status bar's Z-score region button: shown while z-scores are against one region of each recording."""
    btn = QToolButton()
    btn.setAutoRaise(True)
    btn.clicked.connect(lambda: choose_region(ctx))
    btn.setVisible(False)
    ctx.btn_region = btn
    ctx.data_listeners.append(lambda: QTimer.singleShot(0, lambda: refresh_region_button(ctx)))
    return btn


def refresh_region_button(ctx):
    btn = ctx.btn_region
    if btn is None or sip.isdeleted(btn):
        return
    shown = region_available(ctx) and uses_region(ctx)
    btn.setVisible(shown)
    if not shown:
        return
    if ctx.region_pick is not None and not ctx.region_pick.done:
        btn.setText("Drag on the plot… (Esc cancels)")
        return
    stretch = shown_region(ctx)
    btn.setText("Z-score region: choose…" if stretch is None else f"Z-score region: {stretch_text(stretch)}")
    btn.setToolTip("The stretch of this recording's dF/F whose mean and SD z-score every event of it. Click to choose another.")


# --- the recording's dF/F baseline -----------------------------------------------------------------------------------------------------------------

def f0_label(options):
    """The status bar button's words: "Baseline: moving average 60 s"."""
    method = options.get("dff.f0_method")
    width = options.get("dff.f0_window_s", 60.0)
    if method == "running_mean":
        said = f"moving average {width:g} s"
    elif method == "running_median":
        said = f"running median {width:g} s"
    elif method == "running_percentile":
        said = f"percentile {options.get('dff.f0_percentile', 10.0):g}, {width:g} s"
    elif method == "section_mean":
        start, end = options.get("dff.f0_start_s"), options.get("dff.f0_end_s")
        if start is None and end is None:
            said = "average of the whole recording"
        else:
            said = f"average of {'the start' if start is None else f'{start:g}'} to {'the end' if end is None else f'{end:g} s'}"
    else:
        said = {"double_exponential": "double exponential", "single_exponential": "single exponential", "linear": "linear fit",
                "fitted_isosbestic": "fitted 415"}.get(method, str(method))
    return f"Baseline: {said}"


class RecordingBaselineDialog(QDialog):
    """F0, the baseline the dF/F is taken against: the method and what the method needs. `values` is {option name: value} of F0_OPTIONS in force; `draft`
    what to show instead (what had been chosen before "Select on graph", with the stretch dragged). Closes accepted (values()), rejected, or with
    SELECT_ON_GRAPH."""

    def __init__(self, parent, ctx, values, draft=None):
        super().__init__(parent)
        self.ctx = ctx
        self.initial = dict(values)
        shown = {**values, **(draft or {})}
        self.setWindowTitle("dF/F baseline (F0)")
        description = api.pipeline.describe()
        options = {o["name"]: o for step in description["steps"] for o in step["options"] if o["name"] in F0_OPTIONS}

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>The baseline F0 the dF/F is taken against</b>"))
        grid = QGridLayout()
        layout.addLayout(grid)
        self.editors, self.labels = {}, {}
        for row, name in enumerate(n for n in F0_OPTIONS if n in options):
            editor = OptionEditor(options[name], shown.get(name, options[name]["default"]))
            editor.setToolTip(options[name]["doc"])
            label = QLabel(options[name]["label"] + ":")
            grid.addWidget(label, row, 0)
            grid.addWidget(editor, row, 1)
            self.editors[name], self.labels[name] = editor, label
        method = self.editors["dff.f0_method"]
        for i in range(method.combo.count()):
            method.combo.setItemText(i, F0_LABELS.get(method.combo.itemData(i), method.combo.itemData(i)))
        method.edited.connect(self._show_what_applies)

        pick_row = QHBoxLayout()
        self.btn_pick = QPushButton("Select on graph")
        self.btn_pick.setToolTip("Closes this window; drag across the recording to mark the section F0 is the average of, and it comes back with the times filled in.")
        self.btn_pick.clicked.connect(lambda: self.done(SELECT_ON_GRAPH))
        pick_row.addWidget(self.btn_pick)
        pick_row.addStretch(1)
        layout.addLayout(pick_row)

        self.note_section = _gray("A section's average is one number for the whole recording: it does not follow photobleaching.")
        layout.addWidget(self.note_section)
        self.note_splices = _gray("Splices are applied: the times are on the recording as shown now. Splices you have not saved (Save Changes) are not "
                                  "there when it is read again.")
        layout.addWidget(self.note_splices)
        layout.addWidget(_gray("F0 changes the signal itself, so Apply reads the recording from disk again, as Reload does. It is kept as the pipeline's dF/F "
                               "baseline (Options ▸ Pipeline options) for the recordings you open next."))
        self.problem = _red()
        layout.addWidget(self.problem)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_apply = QPushButton("Apply")
        self.btn_apply.setDefault(True)
        self.btn_apply.clicked.connect(self._apply)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        buttons.addWidget(self.btn_apply)
        buttons.addWidget(btn_cancel)
        layout.addLayout(buttons)
        self.setMinimumWidth(460)
        self._show_what_applies()

    def method(self):
        return self.editors["dff.f0_method"].value()

    def _show_what_applies(self):
        """Only the settings the method chosen uses are shown."""
        method = self.method()
        used = {"dff.f0_window_s": method in ("running_mean", "running_median", "running_percentile"),
                "dff.f0_percentile": method == "running_percentile",
                "dff.f0_start_s": method == "section_mean", "dff.f0_end_s": method == "section_mean"}
        for name, on in used.items():
            if name in self.editors:
                self.editors[name].setVisible(on)
                self.labels[name].setVisible(on)
        self.note_section.setVisible(method == "section_mean")
        self.note_splices.setVisible(method == "section_mean" and bool(self.ctx._active_splices))
        self.problem.hide()
        self.layout().activate()                                     # (counts the rows just shown or hidden)
        self.adjustSize()

    def values(self):
        """{option name: value} of F0_OPTIONS as the window stands."""
        return {**self.initial, **{name: editor.value() for name, editor in self.editors.items()}}

    def _apply(self):
        values = self.values()
        if values != self.initial:
            reason = api.pipeline.problem(values)
            if reason:
                self.problem.setText(reason)
                self.problem.show()
                return
            if holds_unsaved_work(self.ctx) and not confirm_reload(self):
                return                                               # (nothing is changed: the window stays open)
        self.accept()


def recording_baseline_available(ctx):
    """Whether the recording on screen has a dF/F baseline to choose: a TDT recording the engine holds."""
    return ctx.cache is not None and ctx.cache.get("source") == "TDT" and ctx.recording_id is not None and "dff.f0_method" in ctx.recording_pipeline


def _f0_in_force(ctx):
    defaults = api.pipeline.describe()["defaults"]
    return {name: ctx.recording_pipeline.get(name, defaults.get(name)) for name in F0_OPTIONS}


def apply_recording_baseline(ctx, values):
    """Keeps `values` ({option name: value} of F0_OPTIONS) as the pipeline's F0 and reads the recording on screen again with them. A recording that cannot be
    processed with them (a section it does not have) stays as it was, and so does the setting. Returns the engine request, or None."""
    from ..loading.common import reopen_current

    if values == _f0_in_force(ctx):
        return None
    if engine_busy(ctx):
        show_window_toast(ctx, "Wait for the current task to finish, then apply the baseline.")
        return None
    previous = _keep_setting(ctx, values)

    def _refused(message):
        from ..context import save_settings
        ctx.settings["pipeline"] = previous
        save_settings(ctx.settings)
        show_error(ctx, f"The recording could not be processed with this baseline, so it was not kept:\n{message}")

    errorlog.action("recording_baseline", method=values.get("dff.f0_method"), start_s=values.get("dff.f0_start_s"), end_s=values.get("dff.f0_end_s"))
    # Sent by name even where they are the defaults: a recording with a baseline of its own saved would otherwise be read with that one
    return reopen_current(ctx, explicit={**ctx.live_pipeline, **values}, on_error=_refused,
                          after=lambda opened: show_window_toast(ctx, f"Applied — {f0_label(opened.pipeline)}"))


def choose_recording_baseline(ctx, draft=None):
    """The status bar's Baseline button: asks, then applies. While a section is being dragged on the plot, the button ends that instead."""
    pick = ctx.baseline_pick
    if pick is not None and not pick.done:
        pick.cancel()
        return
    if not recording_baseline_available(ctx):
        show_window_toast(ctx, "A dF/F baseline belongs to a TDT recording — open one first.")
        return
    if engine_busy(ctx):
        show_window_toast(ctx, "Wait for the current task to finish, then choose the baseline.")
        return
    dlg = RecordingBaselineDialog(ctx.win, ctx, _f0_in_force(ctx), draft=draft)
    code = dlg.exec()
    if code == SELECT_ON_GRAPH:
        _pick_section(ctx, dlg.values())
    elif code == QDialog.DialogCode.Accepted:
        apply_recording_baseline(ctx, dlg.values())


def _pick_section(ctx, draft):
    serial = ctx.recording_serial
    workspace = getattr(ctx, "workspace", None)
    if workspace is not None:
        workspace.show_recording()

    def _picked(start, end):
        ctx.baseline_pick = None
        refresh_baseline_button(ctx)
        if ctx.recording_serial != serial or ctx.cache is None:
            return
        x = ctx.cache["x"]
        start, end = max(0.0, round(max(start, float(x[0])), 2)), max(0.0, round(min(end, float(x[-1])), 2))
        choose_recording_baseline(ctx, {**draft, "dff.f0_method": "section_mean", "dff.f0_start_s": start, "dff.f0_end_s": end})

    def _cancelled():
        ctx.baseline_pick = None
        refresh_baseline_button(ctx)

    ctx.baseline_pick = pick_on_recording(ctx, _picked, _cancelled)
    refresh_baseline_button(ctx)
    show_window_toast(ctx, "Drag across the recording to mark the section to average (Esc cancels)")


def build_baseline_button(ctx):
    """The status bar's Baseline button: it says which dF/F baseline the recording on screen was made with. Shown for TDT recordings only."""
    btn = QToolButton()
    btn.setAutoRaise(True)
    btn.clicked.connect(lambda: choose_recording_baseline(ctx))
    btn.setVisible(False)
    ctx.btn_baseline = btn
    ctx.data_listeners.append(lambda: QTimer.singleShot(0, lambda: refresh_baseline_button(ctx)))      # (after the new recording is in place)
    return btn


def refresh_baseline_button(ctx):
    btn = ctx.btn_baseline
    if btn is None:
        return
    shown = recording_baseline_available(ctx)
    btn.setVisible(shown)
    if not shown:
        return
    if ctx.baseline_pick is not None and not ctx.baseline_pick.done:
        btn.setText("Drag on the plot… (Esc cancels)")
        return
    btn.setText(f0_label(ctx.recording_pipeline))
    btn.setToolTip("The baseline F0 this recording's dF/F is taken against. Click to choose another, or to average a section you select on the plot.")
