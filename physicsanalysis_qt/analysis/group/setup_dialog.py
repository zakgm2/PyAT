"""
analysis/group/setup_dialog.py
--------------------------------
Group analysis, step 1: what to analyse. A short wizard over the recordings found
under the folder the person opened:

  1. Recordings  which ones, the animal (subject) each is of, the study's factors and sessions (a table, which a design CSV can
                 fill), and the group's name
  2. Markers     which of the markers the recordings share to analyse (the variables)
  3. Window      the window around each event, its baseline and response window, the signal
  4. Measures    AUC, peak, mean, latency to peak, decay time, the comparison settings, and the factor whose levels to compare
  5. Review      the design (usable trials per recording and marker), problems, where it saves

It ends by saving the choices as analysis_settings.json in a folder named after the
group, inside the output location, and then runs the analysis (run.py). The dialog only
collects and checks settings; the rules for what is valid live in PyATCLI's GroupSpec,
and the event lists come from PyATCLI's scan_recordings, which builds them the way the
single-recording Event PETH does.
"""

import html
import os

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QGridLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMenu, QPushButton, QRadioButton,
    QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ...backend import api
from ...app import errorlog
from ...app.background import run_engine
from ...app.toasts import show_error
from ...app.window_fit import fit_to_screen
from ...context import get_export_dir
from ..baseline import REFERENCE, REGION
from ..time_tests_dialog import TimeTestsDialog, is_on, short_text
from .output import output_base, resolve_group_dir, safe_folder_name
from .region_dialog import RegionPickerDialog
from .run import start_group_run

_ERROR_STYLE = "color: #d9534f;"
_MUTED_STYLE = "color: gray;"
_SESSION_TIP = ("Which session of this animal (under the same factor levels) the recording is: a whole number from 1. With factors, a session "
                "left empty is numbered in the order the recordings were made; without factors, number the sessions of an animal recorded more than once.")
_DESIGN_FILTER = "Design (*.csv);;All files (*)"

_METRIC_TEXT = {
    "auc":     "AUC: the area under the baseline-corrected trace across the response window",
    "peak":    "Peak amplitude: the largest baseline-corrected value in the response window",
    "mean":    "Mean amplitude: the average of the baseline-corrected trace across the response window",
    "latency": "Latency to peak: seconds from the event to the peak",
    "decay":   "Decay time: seconds from the peak until the trace has fallen to a set share of it",
}
_DIRECTION_TEXT = {
    "positive": "Positive peak (the largest increase)",
    "negative": "Negative peak (the largest decrease)",
    "absolute": "Largest deflection, either direction",
}
_SIGNAL_TEXT = {
    "dff":    "dF/F minus the baseline mean (keeps the signal's own units)",
    "zscore": "Z-score against the baseline (its mean and SD, as in the TDT example)",
}
_REGION_SIGNAL_TEXT = {
    "dff":    "dF/F minus the mean of the recording's baseline region (keeps the signal's own units)",
    "zscore": "Z-score against the recording's baseline region (its mean and SD)",
}


def _defaults():
    """The settings as they start out: every default the wizard offers is one of these, so the wizard has none of its own."""
    return api.group.new_settings()


def _pipeline_text(spec):
    """What the summary says of the pipeline options every recording is processed with."""
    n = len(spec.pipeline)
    return "default pipeline options" if not n else f"{n} pipeline option{'s' if n != 1 else ''} changed"


def describe_analysis(n_markers):
    """One sentence on what the analysis will do with this many markers."""
    if n_markers == 0:
        return "Pick the marker or markers to analyse."
    if n_markers == 1:
        return ("One marker: nothing to compare it with. AUC and mean amplitude are tested against zero (the "
                "baseline-corrected trace has mean zero without a response); peak, latency and decay time are "
                "reported as estimates with intervals, since they have no zero to be tested against.")
    if n_markers == 2:
        return ("Two markers: each measure is compared between them with a linear mixed-effects model (marker "
                "as the fixed effect; subject, and subject x marker, as random effects).")
    return (f"{n_markers} markers: each measure is compared across them with a linear mixed-effects model (marker "
            "as the fixed effect; subject, and subject x marker, as random effects), followed by every pairwise "
            "comparison between markers, adjusted for the number of comparisons.")


_ALL = "(all)"                          # how the library names the stratum of a design whose only factor is the one compared
_MOST_LINES = 8                         # comparisons listed one by one on the review page


def _comparison_text(plan, compare, alpha):
    """What the review page says of comparing `compare` (api.group.comparison_plan): what would be tested, and how small each p could get."""
    e = html.escape

    def where(stratum):
        return "" if stratum == _ALL else f" ({e(stratum)})"

    def floor(p):
        text = f"smallest possible p {p:.2g}"
        return f"<span style='color:#d9534f'>{text}</span>" if p >= alpha else text

    within = [f"{e(r['subject'])}{where(r['stratum'])}: {r['n_a']} {e(r['level_a'])} and {r['n_b']} {e(r['level_b'])} sessions, {floor(r['p_smallest'])}"
              for r in plan["within"]]
    across = [f"{r['n_subjects']} animal{'s' if r['n_subjects'] != 1 else ''} with both {e(r['level_a'])} and {e(r['level_b'])}{where(r['stratum'])}, "
              + (floor(r["p_smallest"]) + " by permutation" if r["p_smallest"] is not None else "too few to test") for r in plan["across"]]
    lines = [f"<b>Comparing {e(compare)}</b> within each animal: " + ("" if within else "no animal has sessions on both sides.")]
    lines += ["&nbsp;&nbsp;" + r for r in within[:_MOST_LINES]]
    if len(within) > _MOST_LINES:
        lines.append(f"&nbsp;&nbsp;… and {len(within) - _MOST_LINES} more")
    lines.append("Across animals: " + "; ".join(across[:_MOST_LINES]) + ("; …" if len(across) > _MOST_LINES else ""))
    lines += [f"<span style='color:#d9534f'>{e(text)}</span>" for text in plan["missing"][:_MOST_LINES]]
    return lines


def _item(text="", checkable=False, editable=False, checked=False, align=None, muted=False, tip=None):
    it = QTableWidgetItem(text)
    flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
    if checkable:
        flags |= Qt.ItemFlag.ItemIsUserCheckable
        it.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
    if editable:
        flags |= Qt.ItemFlag.ItemIsEditable
    it.setFlags(flags)
    if align is not None:
        it.setTextAlignment(align | Qt.AlignmentFlag.AlignVCenter)
    if muted:
        it.setForeground(QBrush(QColor("gray")))
    if tip:
        it.setToolTip(tip)
    return it


def _table(columns):
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.verticalHeader().setVisible(False)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setAlternatingRowColors(True)
    return t


def _wrapped(text="", style=None):
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    if style:
        lbl.setStyleSheet(style)
    return lbl


class _Page(QWidget):
    """One page of the wizard. on_show() refreshes it from the pages before it; problems() are the
    reasons the wizard should not move on yet; apply() writes the page's choices into a GroupSpec."""

    title = ""

    def __init__(self, dlg):
        super().__init__()
        self.dlg = dlg

    def on_show(self):
        pass

    def problems(self):
        return []

    def apply(self, spec):
        pass


class _RecordingsPage(_Page):
    """The recordings and the study's design: a table with a row per recording, its subject (the animal), a column per factor the person adds, and its
    session. What makes a design usable, and what it means, is the analysis library's (api.group.design_problems, assign_sessions)."""

    title = "Recordings"
    SUBJECT = 1                          # after the tick box; then a column per factor, the session, the recording, its events and the notes

    def __init__(self, dlg):
        super().__init__(dlg)
        scans = dlg.scans
        self.factors = []
        lay = QVBoxLayout(self)
        lay.addWidget(_wrapped(
            f"Found {len(scans)} TDT recordings under {dlg.base_path}. Untick any to leave it out, and name the animal each one is of (Subject). "
            "An animal recorded more than once keeps one name. If the study has conditions or places (sucrose and extinction, mPFC and NaC), add a "
            "factor for each and fill it in: every combination is analysed on its own. Recordings of one animal within a combination are its sessions."))

        row = QHBoxLayout()
        row.addWidget(QLabel("Group name:"))
        default_name = os.path.basename(dlg.base_path.rstrip("/\\")) or "Group"
        self.e_group = QLineEdit(default_name)
        self.e_group.textChanged.connect(self._update_path_label)
        row.addWidget(self.e_group, stretch=1)
        lay.addLayout(row)
        self.lbl_path = _wrapped(style=_MUTED_STYLE)
        lay.addWidget(self.lbl_path)

        tools = QHBoxLayout()
        self.btn_add_factor = QPushButton("Add factor…")
        self.btn_add_factor.setToolTip("A column for something the study varies, such as condition or region")
        self.btn_add_factor.clicked.connect(self._ask_factor)
        self.btn_remove_factor = QPushButton("Remove factor")
        self.menu_remove = QMenu(self)
        self.menu_remove.aboutToShow.connect(self._fill_remove_menu)
        self.btn_remove_factor.setMenu(self.menu_remove)
        self.btn_fill = QPushButton("Fill selected rows")
        self.btn_fill.setToolTip("Gives the selected recordings the same subject, factor level or session")
        self.menu_fill = QMenu(self)
        self.menu_fill.aboutToShow.connect(self._fill_fill_menu)
        self.btn_fill.setMenu(self.menu_fill)
        self.btn_import = QPushButton("Import design…")
        self.btn_import.setToolTip("Fills the table from a CSV with the columns folder and subject, optionally session, and a column per factor")
        self.btn_import.clicked.connect(self._ask_import)
        self.btn_export = QPushButton("Export design…")
        self.btn_export.setToolTip("Writes the included recordings as such a CSV, to keep or to fill in elsewhere")
        self.btn_export.clicked.connect(self._ask_export)
        for button in (self.btn_add_factor, self.btn_remove_factor, self.btn_fill):
            tools.addWidget(button)
        tools.addStretch(1)
        tools.addWidget(self.btn_import)
        tools.addWidget(self.btn_export)
        lay.addLayout(tools)

        self.table = _table(["", "Subject", "Session", "Recording", "Events", "Notes"])
        names = api.group.default_subject_names([s["folder"] for s in scans], dlg.base_path)
        self.table.blockSignals(True)
        self.table.setRowCount(len(scans))
        for i, (sc, subject) in enumerate(zip(scans, names)):
            bad = bool(sc["error"])
            notes = []
            if bad:
                notes.append("Could not be read: " + sc["error"])
            if sc["n_splices"]:
                notes.append(f"{sc['n_splices']} saved splice{'s' if sc['n_splices'] != 1 else ''} applied")
            if sc["n_saved_markers"]:
                notes.append(f"{sc['n_saved_markers']} saved markers")
            notes.extend(sc["warnings"])
            self.table.setItem(i, 0, _item(checkable=True, checked=not bad) if not bad else _item(checkable=False, muted=True))
            self.table.setItem(i, self.SUBJECT, _item(subject, editable=not bad, muted=bad))
            self.table.setItem(i, 2, _item("", editable=not bad, muted=bad, tip=_SESSION_TIP))
            self.table.setItem(i, 3, _item(sc["label"], muted=bad, tip=sc["folder"]))
            self.table.setItem(i, 4, _item("" if bad else f"{sc['n_events']:,}",
                                           align=Qt.AlignmentFlag.AlignRight, muted=bad))
            self.table.setItem(i, 5, _item("; ".join(notes), muted=bad, tip="\n".join(notes) or None))
        self.table.blockSignals(False)
        self._style_columns()
        self.table.itemChanged.connect(lambda _item: self._update_count())
        lay.addWidget(self.table, stretch=1)
        self.lbl_design = _wrapped(style=_MUTED_STYLE)
        self.lbl_design.setVisible(False)
        lay.addWidget(self.lbl_design)

        bottom = QHBoxLayout()
        btn_all = QPushButton("Select all")
        btn_all.clicked.connect(lambda: self._set_all(True))
        btn_none = QPushButton("Select none")
        btn_none.clicked.connect(lambda: self._set_all(False))
        bottom.addWidget(btn_all)
        bottom.addWidget(btn_none)
        bottom.addStretch(1)
        self.lbl_count = QLabel()
        bottom.addWidget(self.lbl_count)
        lay.addLayout(bottom)
        self._update_path_label()
        self._update_count()

    # --- the table --------------------------------------------------------------------------------
    def session_column(self):
        return self.SUBJECT + 1 + len(self.factors)

    def column_of(self, name):
        """The column called `name`: "Subject", "Session" or a factor."""
        if name == "Subject":
            return self.SUBJECT
        if name == "Session":
            return self.session_column()
        return self.SUBJECT + 1 + self.factors.index(name)

    def _style_columns(self):
        header = self.table.horizontalHeader()
        session = self.session_column()
        for c in range(self.table.columnCount()):
            header.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(session + 1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(session + 2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setColumnWidth(self.SUBJECT, 220 if not self.factors else 160)
        for c in range(self.SUBJECT + 1, session):
            self.table.setColumnWidth(c, 110)
        self.table.setColumnWidth(session, 70)
        self.table.setColumnWidth(session + 3, 200)

    def _say(self, text, error=False):
        self.lbl_design.setStyleSheet(_ERROR_STYLE if error else _MUTED_STYLE)
        self.lbl_design.setText(text)
        self.lbl_design.setVisible(bool(text))

    # --- factors ------------------------------------------------------------------------------------
    def factor_name_problem(self, name, others):
        """Why a factor cannot be called `name` ("" if it can)."""
        if not name:
            return "A factor needs a name."
        if name.lower() in [o.lower() for o in others] or name in ("Subject", "Session"):
            return f"There is already a column called '{name}'."
        wrong = api.group.design_problems([{"subject": "a", "folder": "a", "factors": {name: "x"}}])
        return wrong[0] if wrong else ""

    def add_factor(self, name):
        """Adds a factor's column (empty, to be filled in). Returns why it could not ("" if it did)."""
        name = name.strip()
        problem = self.factor_name_problem(name, self.factors)
        if problem:
            self._say(problem, error=True)
            return problem
        column = self.session_column()
        self.table.blockSignals(True)
        self.table.insertColumn(column)
        self.table.setHorizontalHeaderItem(column, QTableWidgetItem(name))
        for i, sc in enumerate(self.dlg.scans):
            bad = bool(sc["error"])
            self.table.setItem(i, column, _item("", editable=not bad, muted=bad))
        self.table.blockSignals(False)
        self.factors.append(name)
        self._style_columns()
        self._say("")
        return ""

    def remove_factor(self, name):
        self.table.removeColumn(self.column_of(name))
        self.factors.remove(name)
        self._style_columns()

    def fill(self, column, value, rows):
        """Puts `value` in the column ("Subject", "Session" or a factor) of each of the rows that can be edited."""
        c = self.column_of(column)
        for row in rows:
            if not self.dlg.scans[row]["error"]:
                self.table.item(row, c).setText(value.strip())

    def number_sessions(self):
        """Writes a session number against every included recording, in the order the recordings were made, for each animal (and combination of factor
        levels); numbers already typed are kept. Returns whether it could."""
        if any(r["session"] and not r["session"].isdecimal() for r in self.included()):
            self._say("A session is a whole number from 1: correct the ones typed first.", error=True)
            return False
        numbered = api.group.assign_sessions(self.entries(), self._start_times())
        wrong = api.group.design_problems(numbered)
        if wrong:
            self._say(wrong[0], error=True)
            return False
        by_folder = {e["folder"]: e["session"] for e in numbered}
        for i, sc in enumerate(self.dlg.scans):
            if sc["folder"] in by_folder:
                self.table.item(i, self.session_column()).setText(str(by_folder[sc["folder"]]))
        self._say("Sessions are numbered in the order the recordings were made.")
        return True

    def selected_rows(self):
        return sorted({index.row() for index in self.table.selectionModel().selectedIndexes()})

    def _ask_factor(self):
        name, ok = QInputDialog.getText(self, "Add a factor", "What the study varies, such as condition or region:")
        if ok:
            self.add_factor(name)

    def _fill_remove_menu(self):
        self.menu_remove.clear()
        for name in self.factors:
            self.menu_remove.addAction(name).triggered.connect(lambda _c=False, n=name: self.remove_factor(n))
        if not self.factors:
            self.menu_remove.addAction("(no factors yet)").setEnabled(False)

    def _fill_fill_menu(self):
        self.menu_fill.clear()
        for name in ["Subject", *self.factors, "Session"]:
            self.menu_fill.addAction(f"{name}…").triggered.connect(lambda _c=False, n=name: self._ask_fill(n))
        self.menu_fill.addSeparator()
        self.menu_fill.addAction("Number all sessions by recording time").triggered.connect(lambda _c=False: self.number_sessions())

    def _ask_fill(self, column):
        rows = self.selected_rows()
        if not rows:
            self._say("Select the rows to fill first (click, Ctrl+click or Shift+click them).", error=True)
            return
        value, ok = QInputDialog.getText(self, "Fill selected rows", f"{column} of the {len(rows)} selected recording{'s' if len(rows) != 1 else ''}:")
        if ok:
            self._say("")
            self.fill(column, value, rows)

    # --- a design file ------------------------------------------------------------------------------
    def import_design(self, path):
        """Fills the table from a design CSV: the recordings it lists get its subject, factors and session, the others are unticked."""
        try:
            entries = api.group.read_design(path)
        except (OSError, ValueError) as e:
            self._say(str(e), error=True)
            return False
        readable = [sc["folder"] for sc in self.dlg.scans if not sc["error"]]
        matched, unused = api.group.match_design(entries, readable)
        if not matched:
            self._say(f"None of the recordings found here is listed in {os.path.basename(path)}.", error=True)
            return False
        factors = api.group.factor_names(entries)
        for i, name in enumerate(factors):
            problem = self.factor_name_problem(name, factors[:i])
            if problem:
                self._say(problem, error=True)
                return False
        for name in list(self.factors):
            self.remove_factor(name)
        for name in factors:
            self.add_factor(name)
        self.table.blockSignals(True)
        for i, sc in enumerate(self.dlg.scans):
            if sc["error"]:
                continue
            entry = matched.get(sc["folder"])
            self.table.item(i, 0).setCheckState(Qt.CheckState.Checked if entry else Qt.CheckState.Unchecked)
            if entry:
                self.table.item(i, self.SUBJECT).setText(entry["subject"])
                for name in factors:
                    self.table.item(i, self.column_of(name)).setText((entry.get("factors") or {}).get(name, ""))
                self.table.item(i, self.session_column()).setText(str(entry.get("session") or ""))
        self.table.blockSignals(False)
        self._update_count()
        said = f"Read {os.path.basename(path)}: {len(matched)} of the {len(self.dlg.scans)} recordings are in it"
        said += "; the others are unticked." if len(matched) < len(readable) else "."
        if unused:
            names = ", ".join(os.path.basename(e["folder"]) for e in unused[:4]) + ("…" if len(unused) > 4 else "")
            said += f" Not found here, though listed: {names}."
        self._say(said, error=bool(unused))
        return True

    def export_design(self, path):
        rows = self.entries()
        if not rows:
            self._say("Tick the recordings to write first.", error=True)
            return False
        try:
            api.group.write_design(path, api.group.assign_sessions(rows, self._start_times()) if not api.group.design_problems(rows) else rows)
        except (OSError, ValueError) as e:
            self._say(f"Could not write the design: {e}", error=True)
            return False
        self._say(f"Design written to {path}")
        return True

    def _ask_import(self):
        path, _filter = QFileDialog.getOpenFileName(self, "Import design", self.dlg.base_path, _DESIGN_FILTER)
        if path:
            self.import_design(path)

    def _ask_export(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Export design", os.path.join(get_export_dir(self.dlg.ctx), "design.csv"), _DESIGN_FILTER)
        if path:
            self.export_design(path)

    # --- what the page says ---------------------------------------------------------------------------
    def _set_all(self, checked):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for i, sc in enumerate(self.dlg.scans):
            if not sc["error"]:
                self.table.item(i, 0).setCheckState(state)

    def _update_count(self):
        n = len(self.included())
        self.lbl_count.setText(f"{n} of {len(self.dlg.scans)} recordings included")

    def _update_path_label(self):
        typed = self.e_group.text().strip()
        folder = safe_folder_name(typed)
        base = output_base(self.dlg.ctx)
        if not typed:
            self.lbl_path.setStyleSheet(_ERROR_STYLE)
            self.lbl_path.setText("Type a name for the group. Its results are saved in a folder with that name.")
            return
        if not folder:
            self.lbl_path.setStyleSheet(_ERROR_STYLE)
            self.lbl_path.setText("That name can't be used as a folder name.")
            return
        self.lbl_path.setStyleSheet(_MUTED_STYLE)
        adjusted = "" if folder == typed else f" (characters a folder can't hold were replaced: '{folder}')"
        if base:
            self.lbl_path.setText(f"Results are saved in {os.path.join(base, 'Group Analysis', folder)}{adjusted}")
        else:
            self.lbl_path.setText(f"Results are saved in a folder called '{folder}'{adjusted}. No output folder is "
                                  "set in Options, so you will be asked where to put it.")

    def included(self):
        out = []
        for i, sc in enumerate(self.dlg.scans):
            if self.table.item(i, 0).checkState() == Qt.CheckState.Checked:
                out.append({"scan": sc, "subject": self.table.item(i, self.SUBJECT).text().strip(),
                            "factors": {name: self.table.item(i, self.column_of(name)).text().strip() for name in self.factors},
                            "session": self.table.item(i, self.session_column()).text().strip()})
        return out

    def entries(self):
        """The included recordings as a group's settings keep them: subject and folder, and, where the design has them, factors and session."""
        out = []
        for r in self.included():
            entry = {"subject": r["subject"], "folder": r["scan"]["folder"]}
            if self.factors:
                entry["factors"] = r["factors"]
            if r["session"]:
                entry["session"] = int(r["session"]) if r["session"].isdecimal() else r["session"]    # (anything else is said to be wrong, below)
            out.append(entry)
        if not api.group.is_designed(out):
            for entry in out:
                entry.pop("session", None)
        return out

    def _start_times(self):
        return {r["scan"]["folder"]: r["scan"].get("start_time") for r in self.included()}

    def numbered_entries(self):
        """entries(), with every session numbered when this is a design that can be used."""
        out = self.entries()
        if api.group.is_designed(out) and not api.group.design_problems(out):
            out = api.group.assign_sessions(out, self._start_times())
        return out

    def problems(self):
        out = []
        typed = self.e_group.text().strip()
        if not typed:
            out.append("Type a name for the group.")
        elif not safe_folder_name(typed):
            out.append("That group name can't be used as a folder name.")
        entries = self.entries()
        if len(entries) < 2:
            out.append("Include at least two recordings: a group comparison needs more than one subject.")
        wrong = list(api.group.design_problems(entries))
        out.extend(wrong)
        if not wrong and len(entries) >= 2 and len({e["subject"] for e in entries}) < 2:
            out.append("The recordings included are all of one subject: a group analysis needs at least two animals.")
        return out

    def apply(self, spec):
        spec.group_name = self.e_group.text().strip()
        spec.subjects = self.numbered_entries()


class _MarkersPage(_Page):
    title = "Markers"

    def __init__(self, dlg):
        super().__init__(dlg)
        self._ticked = set()
        lay = QVBoxLayout(self)
        lay.addWidget(_wrapped(
            "The markers are the events to analyse: each occurrence of a marker (a lever press, a note) is one trial, "
            "listed under the same names as in the single-recording analyses (a store's name with a 1 for its onset "
            "or a 0 for its offset, or a note's own text). Pick the ones to analyse together."))
        self.chk_all = QCheckBox("Also show markers that are not in every included recording")
        self.chk_all.toggled.connect(lambda _c: self._rebuild())
        lay.addWidget(self.chk_all)
        self.table = _table(["", "Marker", "Events", "In recordings", "Per recording"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemChanged.connect(lambda _i: self._on_ticks_changed())
        lay.addWidget(self.table, stretch=1)
        self.lbl_plan = _wrapped()
        lay.addWidget(self.lbl_plan)

    def on_show(self):
        self._rebuild()

    def _displayed_ticks(self):
        out = []
        for i in range(self.table.rowCount()):
            if self.table.item(i, 0).checkState() == Qt.CheckState.Checked:
                out.append(self.table.item(i, 1).text())
        return out

    def _on_ticks_changed(self):
        shown = {self.table.item(i, 1).text() for i in range(self.table.rowCount())}
        self._ticked = (self._ticked - shown) | set(self._displayed_ticks())
        self._say_plan()

    def _say_plan(self):
        text = describe_analysis(len(self._ticked))
        if api.group.factor_names(self.dlg.pages[0].entries()):
            text += " This is done in each combination of the factors; a factor's levels are compared on the Measures page."
        self.lbl_plan.setText(text)

    def _rebuild(self):
        shown_before = {self.table.item(i, 1).text() for i in range(self.table.rowCount())}
        if shown_before:
            self._ticked = (self._ticked - shown_before) | set(self._displayed_ticks())
        design = self.dlg.design_scans()
        index = api.group.marker_index(design)
        labels = api.group.recording_labels(design)
        n = len(design)
        names = [m for m, e in index.items() if self.chk_all.isChecked() or e["recordings"] == n]
        names.sort(key=lambda m: (index[m]["recordings"] != n, m))
        self._ticked &= set(names)
        self.table.blockSignals(True)
        self.table.setRowCount(len(names))
        for i, m in enumerate(names):
            e = index[m]
            partial = e["recordings"] != n
            counts = [len(r["groups"][m]) for r in design if len(r["groups"].get(m, []))]
            lo, hi = min(counts), max(counts)
            missing = [label for r, label in zip(design, labels) if not len(r["groups"].get(m, []))]
            tip = ("Missing from: " + ", ".join(missing)) if missing else None
            self.table.setItem(i, 0, _item(checkable=True, checked=m in self._ticked))
            self.table.setItem(i, 1, _item(m, muted=partial, tip=tip))
            self.table.setItem(i, 2, _item(f"{e['events']:,}", align=Qt.AlignmentFlag.AlignRight, muted=partial))
            self.table.setItem(i, 3, _item(f"{e['recordings']} of {n}", align=Qt.AlignmentFlag.AlignRight,
                                           muted=partial, tip=tip))
            self.table.setItem(i, 4, _item(str(lo) if lo == hi else f"{lo} to {hi}",
                                           align=Qt.AlignmentFlag.AlignRight, muted=partial))
        self.table.blockSignals(False)
        self._say_plan()

    def selected(self):
        return [self.table.item(i, 1).text() for i in range(self.table.rowCount())
                if self.table.item(i, 0).checkState() == Qt.CheckState.Checked]

    def problems(self):
        return [] if self.selected() else ["Pick at least one marker."]

    def apply(self, spec):
        spec.markers = self.selected()


def _seconds_spin(lo, hi, value):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(1)
    s.setSingleStep(0.5)
    s.setSuffix(" s")
    s.setValue(value)
    return s


class _WindowPage(_Page):
    title = "Window"

    def __init__(self, dlg):
        super().__init__(dlg)
        lay = QVBoxLayout(self)
        lay.addWidget(_wrapped(
            "Each trial is a window around its event. The baseline is what the trial is compared with, and the "
            "response window is where its response is measured. Times are seconds relative to the event "
            "(before it is negative)."))

        grid = QGridLayout()
        self.pre = _seconds_spin(0.5, 600, dlg.defaults().pre)
        self.post = _seconds_spin(0.5, 600, dlg.defaults().post)
        self.b0 = _seconds_spin(-600, 0, dlg.defaults().baseline[0])
        self.b1 = _seconds_spin(-600, 0, dlg.defaults().baseline[1])
        self.r0 = _seconds_spin(0, 600, dlg.defaults().response[0])
        self.r1 = _seconds_spin(0, 600, dlg.defaults().response[1])
        grid.addWidget(QLabel("Window:"), 0, 0)
        grid.addWidget(QLabel("before the event"), 0, 1)
        grid.addWidget(self.pre, 0, 2)
        grid.addWidget(QLabel("after the event"), 0, 3)
        grid.addWidget(self.post, 0, 4)
        grid.addWidget(QLabel("Response:"), 1, 0)
        grid.addWidget(QLabel("from"), 1, 1)
        grid.addWidget(self.r0, 1, 2)
        grid.addWidget(QLabel("to"), 1, 3)
        grid.addWidget(self.r1, 1, 4)
        self.smooth = _seconds_spin(0.0, 10.0, dlg.defaults().smooth_seconds)
        self.smooth.setDecimals(2)
        self.smooth.setSingleStep(0.1)
        grid.addWidget(QLabel("Smoothing:"), 2, 0)
        grid.addWidget(QLabel("moving average of"), 2, 1)
        grid.addWidget(self.smooth, 2, 2)
        grid.addWidget(QLabel("(0 = none; Event PETH uses 0.5 s)"), 2, 3, 1, 2)
        grid.setColumnStretch(5, 1)
        lay.addLayout(grid)

        base = QGroupBox("Baseline")
        base_lay = QVBoxLayout(base)
        self.baseline_group = QButtonGroup(self)
        stretch_row = QHBoxLayout()
        self.radio_stretch = QRadioButton("A stretch before each event: from")
        stretch_row.addWidget(self.radio_stretch)
        stretch_row.addWidget(self.b0)
        stretch_row.addWidget(QLabel("to"))
        stretch_row.addWidget(self.b1)
        stretch_row.addStretch(1)
        base_lay.addLayout(stretch_row)
        region_row = QHBoxLayout()
        self.radio_region = QRadioButton("A region of each recording that you choose (one for all its events)")
        region_row.addWidget(self.radio_region)
        self.btn_regions = QPushButton("Choose regions…")
        self.btn_regions.clicked.connect(self._choose_regions)
        region_row.addWidget(self.btn_regions)
        self.lbl_regions = QLabel()
        region_row.addWidget(self.lbl_regions)
        region_row.addStretch(1)
        base_lay.addLayout(region_row)
        for rb in (self.radio_stretch, self.radio_region):
            self.baseline_group.addButton(rb)
        (self.radio_region if api.stats.uses_region(dlg.defaults().pipeline) else self.radio_stretch).setChecked(True)
        lay.addWidget(base)

        sig = QGroupBox("Signal")
        sig_lay = QVBoxLayout(sig)
        self.signal_group = QButtonGroup(self)
        self._signal_buttons = {}
        for key in api.group.signals:
            rb = QRadioButton(_SIGNAL_TEXT[key])
            self.signal_group.addButton(rb)
            self._signal_buttons[key] = rb
            sig_lay.addWidget(rb)
        self._signal_buttons["dff"].setChecked(True)
        lay.addWidget(sig)

        row = QHBoxLayout()
        btn_reset = QPushButton("Reset to the standard defaults")
        btn_reset.clicked.connect(self._reset)
        row.addWidget(btn_reset)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(_wrapped(
            "The defaults follow TDT's own fiber photometry epoch-averaging example: 10 s either side of the event "
            "with the baseline from 10 to 6 s before it. There is no formal standard; GuPPy and pMAT leave the "
            "window and baseline to the user.", _MUTED_STYLE))

        self.lbl_problems = _wrapped(style=_ERROR_STYLE)
        lay.addWidget(self.lbl_problems)
        self.table = _table(["Marker", "Events", "Usable", "Sharing samples with another trial"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3):
            header.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMaximumHeight(180)
        lay.addWidget(self.table)
        lay.addWidget(_wrapped(
            "Usable: the whole window lies inside the recording. Trials whose windows overlap contain the same "
            "stretch of signal, so they are not independent of each other.", _MUTED_STYLE))
        lay.addStretch(1)

        self.radio_region.toggled.connect(lambda _c: self._refresh())
        # Connected last: every widget _refresh() reads or fills exists by now.
        for w in (self.pre, self.post, self.b0, self.b1, self.r0, self.r1, self.smooth):
            w.valueChanged.connect(lambda _v: self._refresh())
        for rb in self._signal_buttons.values():
            rb.toggled.connect(lambda _c: self._refresh())

    def _reset(self):
        d = self.dlg.defaults()
        for w, v in ((self.pre, d.pre), (self.post, d.post), (self.b0, d.baseline[0]), (self.b1, d.baseline[1]),
                     (self.r0, d.response[0]), (self.r1, d.response[1]), (self.smooth, d.smooth_seconds)):
            w.setValue(v)
        self._signal_buttons["dff"].setChecked(True)
        (self.radio_region if api.stats.uses_region(d.pipeline) else self.radio_stretch).setChecked(True)

    def on_show(self):
        self._refresh()

    def _signal(self):
        return next(k for k, rb in self._signal_buttons.items() if rb.isChecked())

    def _uses_region(self):
        return self.radio_region.isChecked()

    def _window_spec(self):
        options = dict(self.dlg.defaults().pipeline)
        if self._uses_region():
            options[REFERENCE] = REGION
        else:
            options.pop(REFERENCE, None)
        return api.group.new_settings(pre=self.pre.value(), post=self.post.value(),
                                      baseline=(self.b0.value(), self.b1.value()),
                                      response=(self.r0.value(), self.r1.value()), signal=self._signal(),
                                      smooth_seconds=self.smooth.value(), pipeline=options)

    def _missing_regions(self):
        return [e for e in self.dlg.pages[0].numbered_entries() if e["folder"] not in self.dlg.regions]

    def _choose_regions(self):
        entries = self.dlg.pages[0].numbered_entries()
        names = api.group.recording_labels(entries)
        load = {"regression_method": self.dlg.ctx.settings.get("regression_method", "ols")}
        options = {k: v for k, v in self._window_spec().pipeline.items() if k != REFERENCE}
        if options:
            load["pipeline"] = options
        picker = RegionPickerDialog(self.dlg, self.dlg.ctx, [(e["folder"], name) for e, name in zip(entries, names)], self.dlg.regions, load)
        if picker.exec() == QDialog.DialogCode.Accepted:
            self.dlg.regions.update(picker.regions())
            self.radio_region.setChecked(True)
        self._refresh()

    def _refresh(self):
        region = self._uses_region()
        self.b0.setEnabled(not region)
        self.b1.setEnabled(not region)
        self.btn_regions.setEnabled(region)
        if region:
            n = len(self.dlg.pages[0].numbered_entries())
            self.lbl_regions.setText(f"{n - len(self._missing_regions())} of {n} chosen")
        else:
            self.lbl_regions.setText("")
        spec = self._window_spec()
        probs = spec.window_problems()
        self.lbl_problems.setText("\n".join(probs))
        markers = self.dlg.selected_markers()
        self.table.setRowCount(0)
        if probs or not markers:
            return
        summary = api.group.design_summary(self.dlg.design_scans(), markers, spec.pre, spec.post)
        self.table.setRowCount(len(markers))
        for i, m in enumerate(markers):
            info = summary["markers"][m]
            share = f"{info['overlapping']:,} ({info['overlapping'] / info['usable']:.0%})" if info["usable"] else "-"
            self.table.setItem(i, 0, _item(m))
            self.table.setItem(i, 1, _item(f"{info['events']:,}", align=Qt.AlignmentFlag.AlignRight))
            self.table.setItem(i, 2, _item(f"{info['usable']:,}", align=Qt.AlignmentFlag.AlignRight))
            self.table.setItem(i, 3, _item(share, align=Qt.AlignmentFlag.AlignRight))

    def problems(self):
        problems = list(self._window_spec().window_problems())
        missing = self._missing_regions() if self._uses_region() else []
        if missing:
            problems.append(f"Choose the baseline region of every recording (Choose regions…): {len(missing)} still to go.")
        return problems

    def apply(self, spec):
        w = self._window_spec()
        spec.pre, spec.post, spec.baseline, spec.response, spec.signal = w.pre, w.post, w.baseline, w.response, w.signal
        spec.smooth_seconds, spec.pipeline = w.smooth_seconds, dict(w.pipeline)


class _MetricsPage(_Page):
    title = "Measures"

    def __init__(self, dlg):
        super().__init__(dlg)
        lay = QVBoxLayout(self)
        lay.addWidget(_wrapped(
            "Each trial is reduced to a few numbers, and each number is analysed on its own. Baseline-corrected means "
            "the trial with the baseline mean subtracted (and, for the z-score signal, divided by the baseline's SD)."))
        self.checks = {}
        for key in api.group.metrics:
            cb = QCheckBox(_METRIC_TEXT[key])
            cb.setChecked(True)
            cb.toggled.connect(lambda _c: self._update_enabled())
            self.checks[key] = cb
            lay.addWidget(cb)

        opts = QGroupBox("Options")
        grid = QGridLayout(opts)
        grid.addWidget(QLabel("Peak direction:"), 0, 0)
        self.combo_dir = QComboBox()
        for key in api.group.peak_directions:
            self.combo_dir.addItem(_DIRECTION_TEXT[key], userData=key)
        self.combo_dir.setCurrentIndex(self.combo_dir.findData(_defaults().peak_direction))
        grid.addWidget(self.combo_dir, 0, 1)
        self.lbl_dir = _wrapped("Used by the peak, the latency and the decay time. The default, the largest "
                                "deflection either way, is what Event PETH reports.", _MUTED_STYLE)
        grid.addWidget(self.lbl_dir, 1, 0, 1, 2)
        grid.addWidget(QLabel("Decay time counts until the trace falls to:"), 2, 0)
        self.spin_decay = QSpinBox()
        self.spin_decay.setRange(1, 99)
        self.spin_decay.setValue(50)
        self.spin_decay.setSuffix(" % of the peak")
        grid.addWidget(self.spin_decay, 2, 1)
        grid.setColumnStretch(1, 1)
        lay.addWidget(opts)
        lay.addWidget(_wrapped(
            "A decay time is only defined when the trace does fall back that far after the peak, within the window; "
            "otherwise it is left empty for that trial.", _MUTED_STYLE))

        comp = QGroupBox("Comparisons between markers")
        comp_grid = QGridLayout(comp)
        comp_grid.addWidget(QLabel("Correct the pairwise comparisons with:"), 0, 0)
        self.combo_correction = QComboBox()
        for key in api.group.corrections:
            self.combo_correction.addItem(api.group.correction_labels[key], userData=key)
        self.combo_correction.setCurrentIndex(self.combo_correction.findData(_defaults().correction))
        comp_grid.addWidget(self.combo_correction, 0, 1)
        comp_grid.addWidget(QLabel("Significance level:"), 1, 0)
        self.spin_alpha = QDoubleSpinBox()
        self.spin_alpha.setDecimals(3)
        self.spin_alpha.setRange(0.001, 0.5)
        self.spin_alpha.setSingleStep(0.01)
        self.spin_alpha.setValue(_defaults().alpha)
        comp_grid.addWidget(self.spin_alpha, 1, 1)
        comp_grid.setColumnStretch(1, 1)
        lay.addWidget(comp)
        lay.addWidget(_wrapped("These apply when two or more markers are compared: every pair is tested, and the "
                               "p-values are corrected for how many pairs there are.", _MUTED_STYLE))

        self._compare = None                    # the factor chosen to compare ("": none); None until the person chooses, and then the first that can be
        self.box_compare = QGroupBox("Comparing a factor's levels")
        compare_grid = QGridLayout(self.box_compare)
        compare_grid.addWidget(QLabel("Compare the levels of:"), 0, 0)
        self.combo_compare = QComboBox()
        self.combo_compare.activated.connect(lambda _i: setattr(self, "_compare", self.combo_compare.currentData()))
        compare_grid.addWidget(self.combo_compare, 0, 1)
        compare_grid.addWidget(_wrapped(
            "Within each animal, its sessions in two levels are compared by a permutation test (4 sessions against 4: p can get down to 0.029). Across "
            "animals, each animal's mean in each level: a paired t-test, a permutation test, a repeated-measures ANOVA and a mixed model.",
            _MUTED_STYLE), 1, 0, 1, 2)
        self.lbl_between = _wrapped("", _MUTED_STYLE)         # the factors that cannot be compared, and why
        compare_grid.addWidget(self.lbl_between, 2, 0, 1, 2)
        compare_grid.setColumnStretch(1, 1)
        self.box_compare.setVisible(False)
        lay.addWidget(self.box_compare)

        self.time_tests = {}                                    # the time-resolved tests chosen, {setting: value} (empty: none)
        timed = QHBoxLayout()
        self.lbl_time = _wrapped("", _MUTED_STYLE)
        timed.addWidget(self.lbl_time, stretch=1)
        self.btn_time = QPushButton("Time tests…")
        self.btn_time.setToolTip("At which times a response differs from baseline, and two levels from each other: cluster-based permutation tests and "
                                 "bootstrap intervals.")
        self.btn_time.clicked.connect(self._choose_time_tests)
        timed.addWidget(self.btn_time)
        lay.addLayout(timed)
        self._say_time_tests()
        lay.addStretch(1)
        self._update_enabled()

    def _say_time_tests(self):
        self.lbl_time.setText(f"Time-resolved tests of the mean traces: {short_text(self.time_tests)}." if is_on(self.time_tests) else
                              "Time-resolved tests of the mean traces: none. They show at which times a response differs from baseline.")

    def _choose_time_tests(self):
        dlg = TimeTestsDialog(self, self.time_tests, about=(
            "At which times a response differs from its baseline, across animals and within an animal over its sessions; and, where a factor is compared, "
            "at which times its levels differ (cluster test only). The significance level is the one on the Measures page."))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.time_tests, _level = dlg.values()
        self._say_time_tests()

    def _update_enabled(self):
        c = self.checks
        self.combo_dir.setEnabled(c["peak"].isChecked() or c["latency"].isChecked() or c["decay"].isChecked())
        self.spin_decay.setEnabled(c["decay"].isChecked())

    def on_show(self):
        self._offer_factors()

    def _offer_factors(self):
        """The factors some animal has recordings in two levels of, in the box; the one chosen kept, else the first."""
        entries = self.dlg.pages[0].numbered_entries()
        factors = api.group.factor_names(entries)
        plans = {f: api.group.comparison_plan(entries, f) for f in factors}
        comparable = [f for f in factors if plans[f]["within"]]
        between = [f for f in factors if plans[f]["across"] and not plans[f]["within"]]          # (two levels or more, but never in one animal)
        self.lbl_between.setText(f"Not offered: {', '.join(between)}. No animal has recordings in two of its levels, and different animals are "
                                 "not compared with each other." if between else "")
        self.lbl_between.setVisible(bool(between))
        wanted = self._compare if self._compare is not None else (comparable[0] if comparable else "")
        self.combo_compare.clear()
        for name in comparable:
            self.combo_compare.addItem(name, userData=name)
        self.combo_compare.addItem("Nothing: only describe each combination", userData="")
        found = self.combo_compare.findData(wanted)
        self.combo_compare.setCurrentIndex(found if found >= 0 else 0)
        self.box_compare.setVisible(bool(factors))

    def problems(self):
        return [] if any(cb.isChecked() for cb in self.checks.values()) else ["Pick at least one measure."]

    def apply(self, spec):
        spec.metrics = [k for k in api.group.metrics if self.checks[k].isChecked()]
        spec.peak_direction = self.combo_dir.currentData()
        spec.decay_fraction = self.spin_decay.value() / 100.0
        spec.correction = self.combo_correction.currentData()
        spec.alpha = self.spin_alpha.value()
        spec.time_tests = dict(self.time_tests)
        self._offer_factors()
        spec.compare = self.combo_compare.currentData() or None


class _ReviewPage(_Page):
    title = "Review"

    def __init__(self, dlg):
        super().__init__(dlg)
        lay = QVBoxLayout(self)
        self.lbl_summary = _wrapped()
        self.lbl_summary.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.lbl_summary)
        self.table = _table([])
        lay.addWidget(self.table, stretch=1)
        self.lbl_notes = _wrapped()
        self.lbl_notes.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.lbl_notes)
        self.lbl_problems = _wrapped(style=_ERROR_STYLE)
        lay.addWidget(self.lbl_problems)
        self.lbl_out = _wrapped(style=_MUTED_STYLE)
        lay.addWidget(self.lbl_out)

    def _fill_trials(self, spec, summary, designed, factored):
        """The usable trials of each recording and marker; with a design, its cell and session too, and the recordings of each cell together."""
        extra = (["Cell"] if factored else []) + (["Session"] if designed else [])
        columns = ["Usable trials", *extra, *spec.markers]
        rows = list(zip(summary["recordings"], spec.subjects))
        blocks = [(cell, [r for r in rows if r[0]["cell"] == cell]) for cell in summary["design_cells"]]
        self.table.setColumnCount(len(columns))
        self.table.setHorizontalHeaderLabels(columns)
        self.table.setRowCount(len(rows) + len(blocks))
        first = 1 + len(extra)
        at = 0
        for cell, own in blocks:
            totals = {m: 0 for m in spec.markers}
            for recording, entry in own:
                self.table.setItem(at, 0, _item(entry["subject"], tip=entry["folder"]))
                shown = ([recording["cell"]] if factored else []) + ([str(recording["session"] or "")] if designed else [])
                for c, text in enumerate(shown, start=1):
                    self.table.setItem(at, c, _item(text))
                for j, m in enumerate(spec.markers, start=first):
                    counts = summary["cells"][recording["label"]][m]
                    totals[m] += counts["usable"]
                    self.table.setItem(at, j, _usable_item(counts))
                at += 1
            self.table.setItem(at, 0, _item(f"All of {cell}" if factored else ("All recordings" if designed else "All subjects")))
            for c in range(1, first):
                self.table.setItem(at, c, _item(""))
            for j, m in enumerate(spec.markers, start=first):
                self.table.setItem(at, j, _item(f"{totals[m]:,}", align=Qt.AlignmentFlag.AlignRight))
            at += 1
        for c in range(len(columns)):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)

    def on_show(self):
        spec = self.dlg.build_spec()
        problems = spec.problems()
        self.lbl_problems.setText("\n".join(problems))
        e = html.escape
        n_rec, n_mark = len(spec.subjects), len(spec.markers)
        n_sub = len(dict.fromkeys(s["subject"] for s in spec.subjects))
        designed = api.group.is_designed(spec.subjects)
        factors = api.group.factor_names(spec.subjects)
        direction = _DIRECTION_TEXT[spec.peak_direction].split(" (")[0].lower()
        measures = ", ".join(api.group.metric_labels[m] for m in spec.metrics)
        region = api.stats.uses_region(spec.pipeline)
        baseline = ("baseline one region of each recording, the same for all its events" if region
                    else f"baseline {spec.baseline[0]:g} to {spec.baseline[1]:g} s")
        signal = (_REGION_SIGNAL_TEXT if region else _SIGNAL_TEXT)[spec.signal]
        who = f"{n_sub} animals, {n_rec} recordings" if designed else f"{n_sub} subjects"
        lines = [
            f"<b>{e(spec.group_name)}</b>: {who}, {n_mark} marker{'s' if n_mark != 1 else ''}",
            f"<b>Window</b>: {spec.pre:g} s before to {spec.post:g} s after each event; {baseline}; "
            f"response {spec.response[0]:g} to {spec.response[1]:g} s",
            f"<b>Signal</b>: {e(signal)}; "
            + (f"smoothed with a {spec.smooth_seconds:g} s moving average" if spec.smooth_seconds > 0 else "not smoothed")
            + f"; motion correction {spec.regression_method.upper()}; {_pipeline_text(spec)} (Options → Pipeline)",
            f"<b>Measures</b>: {e(measures)}; {e(direction)}; decay to {spec.decay_fraction:.0%} of the peak",
            f"<b>Comparisons</b>: {e(api.group.correction_labels[spec.correction])}, significance level {spec.alpha:g}",
            e(describe_analysis(n_mark)),
        ]
        if factors:
            levels = "; ".join(f"{name} ({', '.join(dict.fromkeys(str(s['factors'][name]) for s in spec.subjects if name in s.get('factors', {})))})"
                               for name in factors)
            rest = (f"the levels of {e(spec.compare)} are then compared." if spec.compare else "none is compared with another.")
            lines.insert(1, f"<b>Factors</b>: {e(levels)}. Each combination is analysed on its own; {rest}")
        elif designed:
            lines.insert(1, "<b>Sessions</b>: an animal's recordings are put together (its trials all count as its own); "
                            "a table of session means keeps them apart.")
        lines.insert(1, f"<b>Markers</b>: {e(', '.join(spec.markers))}")
        if is_on(spec.time_tests):
            lines.append(f"<b>Time-resolved tests</b>: {e(short_text(spec.time_tests))} (the report says what there are too few animals or sessions for)")
        if spec.compare and not problems:
            lines += _comparison_text(api.group.comparison_plan(spec.subjects, spec.compare), spec.compare, spec.alpha)
        self.lbl_summary.setText("<br>".join(lines))

        self.table.clear()
        self.table.setRowCount(0)
        if not problems:
            summary = api.group.design_summary(self.dlg.design_scans(), spec.markers, spec.pre, spec.post)
            self._fill_trials(spec, summary, designed, bool(factors))
            notes = []
            for w in summary["warnings"]:
                colour = "#d9534f" if w["level"] == "warning" else "gray"
                notes.append(f"<span style='color:{colour}'>{e(w['text'])}</span>")
            self.lbl_notes.setText("<br>".join(notes))
        else:
            self.lbl_notes.setText("")

        base = output_base(self.dlg.ctx)
        folder = safe_folder_name(spec.group_name)
        where = (os.path.join(base, "Group Analysis", folder) if base and folder
                 else f"a folder called '{folder}' (you will be asked where)")
        self.lbl_out.setText(f"Run analysis saves these settings as {api.group.settings_filename} in {where}, then loads each "
                             "recording, measures its trials, fits the models, and writes the tables and a report "
                             "there. It takes a few seconds per recording.")


def _usable_item(counts):
    tip = f"{counts['events']} events, {counts['usable']} usable, {counts['overlapping']} sharing samples"
    return _item(str(counts["usable"]), align=Qt.AlignmentFlag.AlignRight, muted=counts["usable"] == 0, tip=tip)


class GroupSetupDialog(QDialog):
    """The wizard. On accept `spec` holds the GroupSpec and `group_dir` the folder the group's results (and its
    settings, which the run saves first) go in."""

    def __init__(self, parent, ctx, scans, base_path, store_labels=None):
        super().__init__(parent)
        self.ctx = ctx
        self.scans = scans
        self.base_path = base_path
        self.store_labels = dict(store_labels or {})
        self.spec = None
        self.group_dir = None
        self._defaults = None                                  # defaults(): made on first use, once the pipeline options are known
        # {folder: (from, to) in seconds as recorded} of the recordings that have a baseline region: those saved with them, and those chosen here
        self.regions = {s["folder"]: tuple(s["region"]) for s in scans if s.get("region")}

        self.setWindowTitle("Group analysis")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setSizeGripEnabled(True)
        fit_to_screen(self, 980, 700)

        layout = QVBoxLayout(self)
        self.lbl_step = QLabel()
        self.lbl_step.setStyleSheet("font-size: 13pt; font-weight: bold;")
        layout.addWidget(self.lbl_step)

        self.pages = [_RecordingsPage(self), _MarkersPage(self), _WindowPage(self), _MetricsPage(self),
                      _ReviewPage(self)]
        self.stack = QStackedWidget()
        for p in self.pages:
            self.stack.addWidget(p)
        layout.addWidget(self.stack, stretch=1)

        self.lbl_problem = _wrapped(style=_ERROR_STYLE)
        layout.addWidget(self.lbl_problem)

        row = QHBoxLayout()
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        row.addWidget(btn_cancel)
        row.addStretch(1)
        self.btn_back = QPushButton("Back")
        self.btn_back.clicked.connect(lambda: self._go(-1))
        row.addWidget(self.btn_back)
        self.btn_next = QPushButton("Next")
        self.btn_next.setDefault(True)
        self.btn_next.clicked.connect(lambda: self._go(1))
        row.addWidget(self.btn_next)
        layout.addLayout(row)
        self._show_page(0)

    # --- what the pages ask of each other -------------------------------------------------------
    def design_scans(self):
        """The included recordings as design_summary / marker_index want them."""
        scans = {s["folder"]: s for s in self.scans}
        return [{**entry, "groups": scans[entry["folder"]]["groups"], "t_range": scans[entry["folder"]]["t_range"]}
                for entry in self.pages[0].numbered_entries()]

    def selected_markers(self):
        return self.pages[1].selected()

    def defaults(self):
        """The settings as they start out for this person: the library's defaults, with the smoothing and the baseline window started from the pipeline options
        chosen in Options (every recording is processed with those)."""
        if self._defaults is None:
            from ...loading.common import pipeline_settings
            self._defaults = api.group.new_settings(pipeline=pipeline_settings(self.ctx))
        return self._defaults

    def build_spec(self):
        spec = api.group.new_settings(regression_method=self.ctx.settings.get("regression_method", "ols"),
                                      store_labels=dict(self.store_labels), pipeline=dict(self.defaults().pipeline))
        for p in self.pages:
            p.apply(spec)
        if api.stats.uses_region(spec.pipeline):               # each recording's region goes with it into the settings the run is made from
            spec.subjects = [{**entry, "region": list(self.regions[entry["folder"]])} if entry["folder"] in self.regions else entry
                             for entry in spec.subjects]
        return spec

    # --- navigation ----------------------------------------------------------------------------
    def _show_page(self, index):
        self.stack.setCurrentIndex(index)
        page = self.pages[index]
        page.on_show()
        self.lbl_step.setText(f"Group analysis: step {index + 1} of {len(self.pages)}, {page.title}")
        self.btn_back.setEnabled(index > 0)
        self.btn_next.setText("Run analysis" if index == len(self.pages) - 1 else "Next")
        self.lbl_problem.setText("")

    def _go(self, delta):
        index = self.stack.currentIndex()
        if delta < 0:
            self._show_page(max(0, index - 1))
            return
        problems = self.pages[index].problems()
        if problems:
            self.lbl_problem.setText("\n".join(problems))
            return
        if index == len(self.pages) - 1:
            self._finish()
        else:
            self._show_page(index + 1)

    def _finish(self):
        spec = self.build_spec()
        problems = spec.problems()
        if problems:
            self.lbl_problem.setText("\n".join(problems))
            return
        # resolve_group_dir() always hands back a folder with no analysis_settings.json in it yet
        # (a group name already run gets " (2)", " (3)", ...), so there is never anything here to
        # ask about replacing.
        group_dir = resolve_group_dir(self.ctx, self, spec.group_name)
        if group_dir is None:
            return
        self.spec, self.group_dir = spec, group_dir
        self.accept()


def launch_group_analysis(ctx, folders, base_path):
    """Entry point from the multi-recording prompt (loading/tdt.py): scan the recordings in the
    background, with a progress toast, then open the setup wizard."""
    store_labels = dict(ctx.store_labels)
    errorlog.register_recording(base_path)
    for folder in folders:
        errorlog.register_recording(folder)
    errorlog.action("group_analysis_opened", n_recordings=len(folders))

    def _on_success(answer):
        scans = answer["scans"]
        if all(s["error"] for s in scans):
            show_error(ctx, "None of the recordings could be read:\n" + "\n".join(
                f"{s['label']}: {s['error']}" for s in scans[:5]))
            return
        dlg = GroupSetupDialog(ctx.win, ctx, scans, base_path, store_labels)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            start_group_run(ctx, dlg.spec, dlg.group_dir, scans=dlg.scans)

    def _on_error(msg):
        show_error(ctx, f"Could not scan the recordings: {msg}")

    # The engine opens each recording just far enough to list its markers, length and saved splices (group.scan).
    run_engine(ctx, "group.scan", {"folders": list(folders), "base_path": base_path, "store_labels": store_labels},
               _on_success, _on_error, label="Scanning recordings")
