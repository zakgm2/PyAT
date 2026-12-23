"""
app/options.py
--------------
Options dialog: default folder for Open dialogs, performance settings
(render decimation, background loading), and plot engine selection
(matplotlib/CPU vs PyQtGraph/GPU).
"""

import os

from PyQt6.QtWidgets import (
    QDialog, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
    QPushButton, QCheckBox, QSpinBox, QComboBox, QFileDialog, QGroupBox,
)

from . import errorlog
from ..backend import api
from ..plot import plotting
from .pipeline_dialog import PipelineDialog, confirm_reload, holds_unsaved_work, summarize
from .toasts import show_error, show_window_toast
from .window_fit import scroll_body, fit_dialog_to_content


_ENGINE_LABELS = {
    "matplotlib": "Matplotlib (CPU)",
    "pyqtgraph":  "PyQtGraph (GPU-accelerated)",
}
_ENGINE_VALUES = {v: k for k, v in _ENGINE_LABELS.items()}


class OptionsDialog(QDialog):
    def __init__(self, parent, ctx):
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("Options")
        outer, layout, body = scroll_body(self)  # see app/window_fit.py

        gb_theme = QGroupBox("Appearance")
        gt = QGridLayout(gb_theme)
        gt.addWidget(QLabel("Theme:"), 0, 0)
        self.combo_theme = QComboBox()
        self.combo_theme.addItems(["Light", "Dark"])
        self.combo_theme.setCurrentText(ctx.settings.get("theme", "light").capitalize())
        gt.addWidget(self.combo_theme, 0, 1)
        layout.addWidget(gb_theme)

        gb_engine = QGroupBox("Plot Engine (main plot only)")
        g0 = QGridLayout(gb_engine)
        g0.addWidget(QLabel("Engine:"), 0, 0)
        self.combo_engine = QComboBox()
        self.combo_engine.addItems(list(_ENGINE_LABELS.values()))
        self.combo_engine.setCurrentText(_ENGINE_LABELS[ctx.settings["plot_engine"]])
        g0.addWidget(self.combo_engine, 0, 1)
        engine_note = QLabel(
            "PyQtGraph is GPU-accelerated and handles large recordings much better.\n"
            "Legend position (below) is matplotlib-only. FFT/PETH/Curve Fit/PT2\n"
            "windows always use matplotlib either way."
        )
        engine_note.setStyleSheet("color: gray;")
        engine_note.setWordWrap(True)
        g0.addWidget(engine_note, 1, 0, 1, 2)
        layout.addWidget(gb_engine)

        from ..loading.common import pipeline_settings               # (loading imports the window, which imports this: so not at the top)
        gb_pipeline = QGroupBox("Processing Pipeline")
        gpl = QGridLayout(gb_pipeline)
        self.pipeline_choice = pipeline_settings(ctx)                # {option name: value} of those that are not their default
        self.regression_choice = ctx.settings.get("regression_method", "ols")
        self.lbl_pipeline = QLabel(summarize(self.pipeline_choice, self.regression_choice))
        self.lbl_pipeline.setWordWrap(True)
        gpl.addWidget(self.lbl_pipeline, 0, 0)
        self.btn_pipeline = QPushButton("Pipeline options…")
        self.btn_pipeline.clicked.connect(self._choose_pipeline)
        gpl.addWidget(self.btn_pipeline, 0, 1)
        pipeline_note = QLabel(
            "The choices the processing makes: the motion-correction method and the stretch it is fitted over, the dF/F\n"
            "baseline, the low-pass filter, the smoothing every event-locked analysis starts with, and the baseline a\n"
            "z-score is taken against. Clicking OK reprocesses the currently loaded recording with them right away and\n"
            "they apply to anything opened after this point too, group analyses included. The Copy pipeline button at the\n"
            "bottom of the window writes down what the recording on screen was processed with, as a methods paragraph."
        )
        pipeline_note.setStyleSheet("color: gray;")
        pipeline_note.setWordWrap(True)
        gpl.addWidget(pipeline_note, 1, 0, 1, 2)
        layout.addWidget(gb_pipeline)

        gb_folder = QGroupBox("Folders")
        g1 = QGridLayout(gb_folder)
        g1.addWidget(QLabel("Default folder (Open dialogs):"), 0, 0)
        self.e_folder = QLineEdit(ctx.settings["default_folder"])
        g1.addWidget(self.e_folder, 0, 1)
        btn_browse = QPushButton("📁 Browse…")
        btn_browse.clicked.connect(self._browse)
        g1.addWidget(btn_browse, 0, 2)

        g1.addWidget(QLabel("Output folder (exports):"), 1, 0)
        self.e_output_folder = QLineEdit(ctx.settings.get("output_folder", ""))
        self.e_output_folder.setPlaceholderText("(same as last-opened folder)")
        g1.addWidget(self.e_output_folder, 1, 1)
        btn_browse_output = QPushButton("📁 Browse…")
        btn_browse_output.clicked.connect(self._browse_output)
        g1.addWidget(btn_browse_output, 1, 2)

        output_note = QLabel(
            "When set, CSV/PNG/PDF/SVG exports (Curve Fit, FFT, PETH, AUC,\n"
            "plot exports, …) save straight here with no dialog at all — into\n"
            "<this folder>/<TDT or Oxysoft or Generic or …>/<recording name>/,\n"
            "so one recording's exports collect together across reloads and\n"
            "sessions instead of piling up flat. Leave blank to get a save\n"
            "dialog instead, seeded from wherever you last opened a file."
        )
        output_note.setStyleSheet("color: gray;")
        output_note.setWordWrap(True)
        g1.addWidget(output_note, 2, 0, 1, 3)
        layout.addWidget(gb_folder)

        gb_perf = QGroupBox("Performance (matplotlib engine)")
        g2 = QGridLayout(gb_perf)
        g2.addWidget(QLabel("Max rendered points per trace:"), 0, 0)
        self.spin_points = QSpinBox()
        self.spin_points.setRange(200, 20000)
        self.spin_points.setSingleStep(200)
        self.spin_points.setValue(ctx.settings["decimate_max_points"])
        g2.addWidget(self.spin_points, 0, 1)

        self.cb_threaded = QCheckBox(
            "Keep the window responsive while the analysis engine works (default: on)\n"
            "Loads, splices and long analyses run in a separate process either way;\n"
            "off makes the window wait for each one instead (the progress toast still moves)."
        )
        self.cb_threaded.setChecked(ctx.settings["background_loading"])
        g2.addWidget(self.cb_threaded, 1, 0, 1, 2)

        threaded_note = QLabel(
            "Turn this off only for debugging: with it off, nothing else can be\n"
            "clicked while an analysis runs, so what you do next cannot interleave\n"
            "with it."
        )
        threaded_note.setStyleSheet("color: gray;")
        threaded_note.setWordWrap(True)
        g2.addWidget(threaded_note, 2, 0, 1, 2)

        layout.addWidget(gb_perf)

        gb_repro = QGroupBox("Reproducibility")
        gp = QGridLayout(gb_repro)
        self.cb_provenance = QCheckBox("Save a provenance record beside every export (default: on)")
        self.cb_provenance.setChecked(bool(ctx.settings.get("save_provenance", True)))
        gp.addWidget(self.cb_provenance, 0, 0)
        prov_note = QLabel(
            "A small .provenance.json next to each export: the PyAT and PyATCLI versions, the recording\n"
            "(its files' fingerprint, motion-correction method, every splice), the filters and baseline the\n"
            "pipeline used, and the analysis's own parameters. With it, `python -m PyATCLI reproduce`\n"
            "runs the analysis again without the app and checks the numbers match. It holds no recording data."
        )
        prov_note.setStyleSheet("color: gray;")
        prov_note.setWordWrap(True)
        gp.addWidget(prov_note, 1, 0)
        layout.addWidget(gb_repro)

        gb_log = QGroupBox("Error log")
        gl = QGridLayout(gb_log)
        self.cb_log_paths = QCheckBox("Include file and folder names in the error log (default: off)")
        self.cb_log_paths.setChecked(bool(ctx.settings.get("log_file_paths", False)))
        gl.addWidget(self.cb_log_paths, 0, 0, 1, 2)
        log_note = QLabel(
            "PyAT keeps a log of what you did and of any errors, so a problem can be tracked\n"
            "down. It never contains your recording data. File and folder names can hold\n"
            "animal IDs or participant names, so they are hidden by default and appear as\n"
            "<path-xxxxxx>. If something goes wrong, the bug button (🐞) in the bottom-right\n"
            "corner saves a report you can send."
        )
        log_note.setStyleSheet("color: gray;")
        log_note.setWordWrap(True)
        gl.addWidget(log_note, 1, 0, 1, 2)
        btn_report = QPushButton("Save report…")
        btn_report.clicked.connect(lambda: errorlog.save_report_dialog(self))
        gl.addWidget(btn_report, 2, 0)
        btn_log_folder = QPushButton("Open log folder")
        btn_log_folder.clicked.connect(errorlog.open_log_folder)
        gl.addWidget(btn_log_folder, 2, 1)
        layout.addWidget(gb_log)

        btn_row = QHBoxLayout()
        btn_ok = QPushButton("OK")
        btn_ok.setDefault(True)
        btn_ok.clicked.connect(self._apply)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_ok)
        btn_row.addWidget(btn_cancel)
        outer.addLayout(btn_row)

        fit_dialog_to_content(self, body, min_width=500)

    def _browse(self):
        path = QFileDialog.getExistingDirectory(self, "Default Folder", self.e_folder.text())
        if path:
            self.e_folder.setText(path)

    def _browse_output(self):
        path = QFileDialog.getExistingDirectory(
            self, "Output Folder", self.e_output_folder.text() or self.e_folder.text())
        if path:
            self.e_output_folder.setText(path)

    def _choose_pipeline(self):
        description = api.pipeline.describe()
        dlg = PipelineDialog(self, description, {**description["defaults"], **self.pipeline_choice}, self.regression_choice)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.pipeline_choice = dlg.changed()
            self.regression_choice = dlg.regression_method()
            self.lbl_pipeline.setText(summarize(self.pipeline_choice, self.regression_choice))

    def _apply(self):
        from ..loading.common import pipeline_settings, reopen_current
        previous_pipeline = dict(self.ctx.settings.get("pipeline") or {})
        pipeline_changed = self.pipeline_choice != pipeline_settings(self.ctx)
        recording_loaded = self.ctx.cache is not None and self.ctx.recording_id is not None
        if pipeline_changed and recording_loaded and holds_unsaved_work(self.ctx) and not confirm_reload(self):
            return                                                   # (nothing is changed: the dialog stays open)

        folder = self.e_folder.text().strip()
        if folder and os.path.isdir(folder):
            self.ctx.settings["default_folder"] = folder

        output_folder = self.e_output_folder.text().strip()
        if not output_folder or os.path.isdir(output_folder):
            self.ctx.settings["output_folder"] = output_folder

        self.ctx.settings["decimate_max_points"] = self.spin_points.value()
        self.ctx.settings["background_loading"] = self.cb_threaded.isChecked()
        self.ctx.settings["log_file_paths"] = self.cb_log_paths.isChecked()
        self.ctx.settings["save_provenance"] = self.cb_provenance.isChecked()
        errorlog.configure(self.ctx.settings)

        new_engine = _ENGINE_VALUES[self.combo_engine.currentText()]
        engine_changed = new_engine != self.ctx.settings["plot_engine"]
        self.ctx.settings["plot_engine"] = new_engine

        new_regression = self.regression_choice
        regression_changed = new_regression != self.ctx.settings.get("regression_method", "ols")
        self.ctx.settings["regression_method"] = new_regression
        self.ctx.settings["pipeline"] = dict(self.pipeline_choice)

        new_theme = self.combo_theme.currentText().lower()
        theme_changed = new_theme != self.ctx.settings.get("theme", "light")
        self.ctx.settings["theme"] = new_theme

        from ..context import save_settings
        save_settings(self.ctx.settings)
        errorlog.action("options_changed", plot_engine=new_engine, theme=new_theme, regression_method=new_regression,
                        pipeline_options_changed=len(self.pipeline_choice),
                        background_loading=self.ctx.settings["background_loading"],
                        decimate_max_points=self.ctx.settings["decimate_max_points"],
                        output_folder_set=bool(self.ctx.settings.get("output_folder")))

        self.accept()

        if theme_changed:
            from .theme import apply_theme
            apply_theme(self.ctx.app, new_theme)
            if self.ctx.cache is not None:
                plotting.simple_plot(self.ctx)
            else:
                plotting.apply_theme_to_canvas(self.ctx)

        if engine_changed:
            from ..ui.main_window import switch_plot_engine
            switch_plot_engine(self.ctx)

        if pipeline_changed and recording_loaded:
            ctx = self.ctx

            def _refused(message):                                   # (the choices are not kept if the recording cannot be processed with them)
                ctx.settings["pipeline"] = previous_pipeline
                save_settings(ctx.settings)
                show_error(ctx, f"The recording could not be processed with these pipeline options, so they were not kept:\n{message}")

            def _applied(opened):
                from ..analysis.baseline import ask_for_region_if_missing       # (the analyses import the window, which imports Options)
                show_window_toast(ctx, "Pipeline options applied")
                ask_for_region_if_missing(ctx)

            reopen_current(ctx, after=_applied, on_error=_refused)     # (with the motion correction set above, too)
        elif regression_changed and self.ctx.cache is not None and self.ctx.cache.get('source') == 'TDT':
            from ..ui.toolbar import _reload_current
            _reload_current(self.ctx)


def open_options_dialog(ctx):
    dlg = OptionsDialog(ctx.win, ctx)
    dlg.exec()
