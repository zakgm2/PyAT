"""Baselining options and single events in the window: Event PETH's Baseline button (the stretch before each event that is z-scored against), the status
bar's Baseline button (the dF/F's F0, a section's average among them), dragging either on a graph, and Compare
Events' Single occurrences mode. What is on screen and exported is what the library computes."""

import os
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pandas as pd
from matplotlib.backend_bases import MouseEvent
from numpy.testing import assert_allclose, assert_array_equal
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication, QDialog

import PyATCLI as pl
from PyATCLI import provenance as pv
from PyATCLI import reproduce as R

from physicsanalysis_qt import context
from physicsanalysis_qt.analysis import baseline, event_compare, event_peth, fft, peth
from physicsanalysis_qt.backend import api
from physicsanalysis_qt.backend.recordings import recording_ref
from physicsanalysis_qt.loading import common as loading
from physicsanalysis_qt.plot import section_pick
from physicsanalysis_qt.ui.main_window import switch_plot_engine

from tests.test_draw_exported_csv import QUIET_TOAST
from tests.test_event_compare import OpenCompare
from tests.test_gui_reproduces import GuiCase, TestEndToEnd, WindowCase

ACCEPTED, REJECTED = QDialog.DialogCode.Accepted, QDialog.DialogCode.Rejected
EARLIER = {"zscore.baseline_start_s": -2.0, "zscore.baseline_end_s": -0.5}
SECTION = {"dff.f0_method": "section_mean", "dff.f0_start_s": 10.0, "dff.f0_end_s": 20.0}
QUIET = "physicsanalysis_qt.app.background._new_toast"


def answering(cls, *steps):
    """Stands in for `cls`.exec: the i-th time the window opens, steps[i](window) does what a person would, and the window answers with what that left."""
    opened = []

    def exec_(window):
        step = steps[len(opened)]
        opened.append(window)
        window.setResult(REJECTED)
        step(window)
        return window.result()

    return mock.patch.object(cls, "exec", exec_), opened


def apply(window):
    window.btn_apply.click()


def select_on_graph(window):
    window.btn_pick.click()


def section(start, end):
    def edit(window):
        window.spin_start.setValue(start)
        window.spin_end.setValue(end)
        window.btn_apply.click()
    return edit


def drag_on(canvas, ax, start, end):
    """A left drag across `ax` from time `start` to time `end`, as matplotlib is told of one."""
    canvas.draw()
    y = np.mean(ax.get_ylim())
    (x0, py), (x1, _) = ax.transData.transform((start, y)), ax.transData.transform((end, y))
    MouseEvent("button_press_event", canvas, x0, py, button=1)._process()
    MouseEvent("motion_notify_event", canvas, (x0 + x1) / 2, py, button=1)._process()
    MouseEvent("motion_notify_event", canvas, x1, py, button=1)._process()
    MouseEvent("button_release_event", canvas, x1, py, button=1)._process()


class OpenPeth:
    """The real Event PETH window on the fixture recording (7 L1P presses, 40 s), at pre 3 s / post 6 s."""

    def open_peth(self):
        self.toasts = []
        self.modules(event_peth)
        patcher = mock.patch.object(event_peth, "show_window_toast", lambda ctx, msg, *a, **k: self.toasts.append(msg))   # (after modules(), which patches it too)
        patcher.start()
        self.addCleanup(patcher.stop)
        shown = []
        self.exec_side_effect = lambda dialog: shown.append(dialog) or 0
        with mock.patch(QUIET, return_value=QUIET_TOAST):
            event_peth.launch_event_peth(self.ctx)
            dlg = shown[0] if shown else self.ctx.workspace.pages[-1].dialog          # (a tab, where there is a main window)
            dlg.combo_event.setCurrentIndex(dlg.combo_event.findData("L1P¹"))
            dlg.e_pre.setText("3")
            dlg.e_post.setText("6")
            dlg._run("L1P¹")
        return dlg

    def choose_baseline(self, dlg, *steps):
        patcher, opened = answering(baseline.EventBaselineDialog, *steps)
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            dlg.btn_baseline.click()
            QApplication.processEvents()
        return opened

    def library_trials(self, options):
        """The trial matrix the library makes of the fixture recording with these pipeline options."""
        cache = pl.load_recording(self.folder, pipeline=options)["cache"]
        return pl.run_analysis("event_peth", cache, {"event": "L1P¹", "pre_s": 3.0, "post_s": 6.0}).tables["trials"]["z_score"].to_numpy()


class TestTheBaselineButton(OpenPeth, GuiCase):
    def test_it_says_what_the_trials_are_compared_with(self):
        dlg = self.open_peth()
        self.assertEqual(dlg.btn_baseline.text(), "Baseline: before event")
        self.assertIn("-3 to 0 s", dlg.btn_baseline.toolTip())
        self.assertIn("mean and SD", dlg.btn_baseline.toolTip())

    def test_a_stretch_chosen_is_applied_to_the_trials_kept_and_recorded(self):
        dlg = self.open_peth()
        before = dlg.peth_result["trial_matrix"].copy()
        dlg.trial_list.item(1).setCheckState(Qt.CheckState.Unchecked)
        self.choose_baseline(dlg, section(-2.0, -0.5))
        self.assertEqual(dlg.btn_baseline.text(), "Baseline: -2 to -0.5 s")
        self.assertEqual({k: self.ctx.settings["pipeline"][k] for k in EARLIER}, EARLIER)                    # one setting, the pipeline's
        context.save_settings.assert_called_with(self.ctx.settings)                                          # (patched by the test case)
        self.assertEqual(recording_ref(self.ctx)["pipeline"], EARLIER)                                       # sent with every request from now on
        self.assertFalse(np.array_equal(dlg.peth_result["trial_matrix"], before))
        assert_allclose(dlg.peth_result["trial_matrix"].ravel(), self.library_trials(EARLIER), rtol=0, atol=1e-12)
        self.assertEqual(dlg._selected_trial_indices(), [0, 2, 3, 4, 5, 6])                                  # what was unchecked stays unchecked

    def test_before_the_event_again_takes_the_setting_back_out(self):
        dlg = self.open_peth()
        plain = np.array(dlg.peth_result["trial_matrix"])
        self.choose_baseline(dlg, section(-2.0, -0.5))
        self.choose_baseline(dlg, lambda m: (m.radio_before.setChecked(True), m.btn_apply.click()))
        self.assertEqual(dlg.btn_baseline.text(), "Baseline: before event")
        self.assertFalse([k for k in self.ctx.settings["pipeline"] if k.startswith("zscore.")])
        assert_array_equal(dlg.peth_result["trial_matrix"], plain)

    def test_apply_with_nothing_changed_changes_nothing(self):
        dlg = self.open_peth()
        serial = dlg._run_serial
        self.choose_baseline(dlg, apply)
        self.assertEqual((dlg._run_serial, self.ctx.live_pipeline), (serial, {}))
        context.save_settings.assert_not_called()

    def test_a_stretch_that_does_not_run_forwards_is_said_and_the_window_stays(self):
        dlg = self.open_peth()
        opened = self.choose_baseline(dlg, section(2.0, 1.0))
        self.assertEqual(opened[0].result(), REJECTED)
        self.assertFalse(opened[0].problem.isHidden())
        self.assertEqual(self.ctx.live_pipeline, {})

    def test_not_while_the_engine_is_busy(self):
        dlg = self.open_peth()
        self.ctx._bg_request = mock.Mock(done=lambda: False)
        self.addCleanup(setattr, self.ctx, "_bg_request", None)
        self.assertEqual(self.choose_baseline(dlg), [])
        self.assertTrue(any("Wait" in t for t in self.toasts), self.toasts)

    def test_it_can_be_dragged_on_the_trace(self):
        dlg = self.open_peth()
        seen = {}

        def filled_in(window):
            seen["values"] = window.values()
            window.btn_apply.click()

        patcher, opened = answering(baseline.EventBaselineDialog, select_on_graph, filled_in)
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            dlg.btn_baseline.click()
            self.assertIn("Drag on the trace", dlg.btn_baseline.text())
            drag_on(dlg.canvas, dlg.ax_line, -2.0, -0.5)
            QApplication.processEvents()
        self.assertEqual(len(opened), 2)                                                       # the window came back with the times filled in
        assert_allclose(seen["values"], (-2.0, -0.5), atol=0.05)
        self.assertEqual(tuple(self.ctx.live_pipeline[k] for k in EARLIER), seen["values"])
        self.assertIsNone(self.ctx.section_pick)
        self.assertTrue(dlg.btn_baseline.text().startswith("Baseline: -"))

    def test_a_click_that_drags_nowhere_goes_on_waiting_and_the_button_ends_it(self):
        dlg = self.open_peth()
        patcher, opened = answering(baseline.EventBaselineDialog, select_on_graph)
        with patcher:
            dlg.btn_baseline.click()
            drag_on(dlg.canvas, dlg.ax_line, -1.0, -1.0)
            QApplication.processEvents()
            self.assertIsNotNone(self.ctx.section_pick)
            dlg.btn_baseline.click()
        self.assertIsNone(self.ctx.section_pick)
        self.assertEqual((len(opened), dlg.btn_baseline.text()), (1, "Baseline: before event"))

    def test_the_drag_is_taken_up_again_after_the_figure_is_drawn_again(self):
        dlg = self.open_peth()
        patcher, opened = answering(baseline.EventBaselineDialog, select_on_graph, apply)
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            dlg.btn_baseline.click()
            dlg._view_buttons["peak"].setChecked(True)                                        # drawn again, on new axes
            drag_on(dlg.canvas, dlg.ax_line, -2.5, -1.0)
            QApplication.processEvents()
        assert_allclose([self.ctx.live_pipeline[k] for k in EARLIER], (-2.5, -1.0), atol=0.05)

    def test_closing_the_window_ends_the_drag(self):
        dlg = self.open_peth()
        patcher, _ = answering(baseline.EventBaselineDialog, select_on_graph)
        with patcher:
            dlg.btn_baseline.click()
        dlg.reject()
        self.assertIsNone(self.ctx.section_pick)

    def test_the_methods_paragraph_says_it(self):
        dlg = self.open_peth()
        self.choose_baseline(dlg, section(-2.0, -0.5))
        text = self.ctx.engine.call("methods.text", {"recording": recording_ref(self.ctx)}, timeout=60)["text"]
        self.assertIn("2 s before the event until 0.5 s before the event", text)


class TestWhatIsExportedAfterTheBaselineChanged(OpenPeth, GuiCase):
    write_exports = TestEndToEnd.write_exports

    def test_the_record_holds_the_new_baseline_and_replays_it(self):
        dlg = self.open_peth()
        self.choose_baseline(dlg, section(-2.0, -0.5))
        dlg._view_buttons["auc"].setChecked(True)
        header, rows = self.rec.csv_table(0)
        csv_path, record = self.write_exports(header, rows, dlg._provenance())
        rec = pv.read_record(record)
        self.assertEqual({k: rec["pipeline"]["options"][k] for k in EARLIER}, EARLIER)
        self.assertEqual(rec["pipeline"]["zscore"]["baseline"], "the samples from -2 s from the event until -0.5 s from the event")
        rep = R.reproduce(record, compare=[csv_path], tolerance=1e-4, strict=True)
        self.assertTrue(rep.ok, rep.comparisons)

    def test_a_clicked_z_score_uses_it_too(self):
        dlg = self.open_peth()
        self.choose_baseline(dlg, section(-2.0, -0.5))
        self.rec.csv.clear()
        self.modules(peth)
        peth.launch_zscore_peth(self.ctx, 20.0)
        header, rows = self.rec.csv_table()
        csv_path, record = self.write_exports(header, rows, self.rec.csv[0]["provenance"])
        rep = R.reproduce(record, compare=[csv_path], tolerance=1e-4, strict=True)
        self.assertTrue(rep.ok, rep.comparisons)


class TestWhichWindowsTheBaselineCloses(OpenPeth, WindowCase):
    """In the real main window, where analyses are tabs."""

    def tab_titles(self):
        return [page.title for page in self.ctx.workspace.pages]

    def test_the_other_z_scored_ones_go_and_the_one_that_asked_computes_again(self):
        self.modules(event_compare, fft, peth)
        dlg = self.open_peth()
        with mock.patch(QUIET, return_value=QUIET_TOAST):
            event_compare.launch_event_compare(self.ctx, ["L1P¹"], (3.0, 6.0, 1.0))
            fft.launch_fft(self.ctx, 20.0)
            peth.launch_zscore_peth(self.ctx, 20.0)
        QApplication.processEvents()
        self.assertEqual(len(self.ctx.workspace.pages), 4, self.tab_titles())
        kept = [t for t in self.tab_titles() if t == "Event PETH" or t.startswith("FFT")]
        toasts = []
        with mock.patch("physicsanalysis_qt.ui.workspace.show_window_toast", lambda ctx, msg: toasts.append(msg)):
            self.choose_baseline(dlg, section(-2.0, -0.5))
        self.assertEqual(self.tab_titles(), kept)
        self.assertEqual(toasts, ["Closed 2 analysis windows: made with the previous baseline"])
        assert_allclose(dlg.peth_result["trial_matrix"].ravel(), self.library_trials(EARLIER), rtol=0, atol=1e-12)
        self.ctx.workspace.check_basis()                                          # (and it is not closed the next time round either)
        self.assertEqual(self.tab_titles(), kept)


class RecordingBaseline:
    """The status bar's Baseline button, with the recording opened by the window as Open does."""

    def open_again(self):
        self.errors = []
        p = mock.patch.object(baseline, "show_error", lambda ctx, msg: self.errors.append(msg))
        p.start()
        self.addCleanup(p.stop)
        with mock.patch(QUIET, return_value=QUIET_TOAST):
            loading.open_recording(self.ctx, self.folder)
        QApplication.processEvents()

    def press(self, *steps):
        patcher, opened = answering(baseline.RecordingBaselineDialog, *steps)
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            self.ctx.btn_baseline.click()
            QApplication.processEvents()
        return opened

    def choose_section(self, start, end):
        def edit(window):
            method = window.editors["dff.f0_method"].combo
            method.setCurrentIndex(method.findData("section_mean"))
            for name, value in (("dff.f0_start_s", start), ("dff.f0_end_s", end)):
                window.editors[name].check.setChecked(True)
                window.editors[name].spin.setValue(value)
            window.btn_apply.click()
        return edit

    def choose_method(self, name):
        def edit(window):
            method = window.editors["dff.f0_method"].combo
            method.setCurrentIndex(method.findData(name))
            window.btn_apply.click()
        return edit

    def library_dff(self, options):
        return pl.load_recording(self.folder, pipeline=options)["cache"]["corr"]


class TestTheRecordingsBaselineButton(RecordingBaseline, WindowCase):
    def setUp(self):
        super().setUp()
        self.open_again()

    def test_it_is_in_the_status_bar_and_says_the_baseline_in_use(self):
        self.assertFalse(self.ctx.btn_baseline.isHidden())
        self.assertEqual(self.ctx.btn_baseline.text(), "Baseline: double exponential")

    def test_only_what_the_method_uses_is_asked(self):
        shown = {}

        def look(window):
            method = window.editors["dff.f0_method"].combo
            for choice in ("double_exponential", "running_median", "running_percentile", "section_mean"):
                method.setCurrentIndex(method.findData(choice))
                shown[choice] = sorted(n.split(".")[1] for n, e in window.editors.items() if not e.isHidden())
            self.assertEqual(method.itemText(method.findData("section_mean")), "Average of one section (a flat F0)")

        self.press(look)
        self.assertEqual(shown, {"double_exponential": ["f0_method"], "running_median": ["f0_method", "f0_window_s"],
                                 "running_percentile": ["f0_method", "f0_percentile", "f0_window_s"],
                                 "section_mean": ["f0_end_s", "f0_method", "f0_start_s"]})

    def test_a_sections_average_reads_the_recording_again_with_it_and_keeps_it(self):
        self.press(self.choose_section(10.0, 20.0))
        self.assertEqual(self.errors, [])
        assert_array_equal(self.ctx.cache["corr"], self.library_dff(SECTION))
        self.assertEqual({k: self.ctx.settings["pipeline"][k] for k in SECTION}, SECTION)
        self.assertEqual(self.ctx.btn_baseline.text(), "Baseline: average of 10 to 20 s")

    def test_going_back_to_the_default_is_said_by_name(self):
        self.press(self.choose_section(10.0, 20.0))
        self.press(self.choose_method("double_exponential"))
        self.assertEqual(self.ctx.recording_load["pipeline"]["dff.f0_method"], "double_exponential")        # wins over a baseline saved with the recording
        self.assertNotIn("dff.f0_method", self.ctx.settings["pipeline"])
        assert_array_equal(self.ctx.cache["corr"], self.library_dff(None))

    def test_the_event_baseline_chosen_stays_with_it(self):
        baseline.apply_event_baseline(self.ctx, -2.0, -0.5)
        self.press(self.choose_section(10.0, 20.0))
        self.assertEqual({k: self.ctx.recording_pipeline[k] for k in EARLIER}, EARLIER)
        self.assertEqual(self.ctx.live_pipeline, {})                                       # (it was read with them)

    def test_a_section_the_recording_does_not_have_leaves_everything_as_it_was(self):
        before = np.array(self.ctx.cache["corr"])
        self.press(self.choose_section(200.0, 300.0))
        self.assertEqual(len(self.errors), 1)
        self.assertIn("was not kept", self.errors[0])
        self.assertNotIn("dff.f0_method", self.ctx.settings["pipeline"])
        assert_array_equal(self.ctx.cache["corr"], before)

    def test_it_asks_before_unsaved_work_is_dropped(self):
        self.ctx.cache["markers"] = [{"time": 3.0, "label": "x"}]
        with mock.patch.object(baseline, "confirm_reload", return_value=False) as asked:
            opened = self.press(self.choose_section(10.0, 20.0))
        asked.assert_called_once()
        self.assertEqual(opened[0].result(), REJECTED)
        self.assertEqual(self.ctx.recording_pipeline["dff.f0_method"], "double_exponential")

    def test_cancel_changes_nothing(self):
        serial = self.ctx.recording_serial
        self.press(lambda window: window.reject())
        self.assertEqual(self.ctx.recording_serial, serial)


def let_the_plot_settle(viewbox, still_for=0.3, at_most=5.0):
    """Runs the event loop until the PyQtGraph view box has kept its place for a moment. After a redraw its layout takes several turns of the loop, and a
    point worked out before then lies somewhere else on screen by the time it is pressed."""
    end = time.monotonic() + at_most
    place, since = None, time.monotonic()
    while time.monotonic() < end:
        QApplication.processEvents()
        if viewbox.geometry() != place:
            place, since = viewbox.geometry(), time.monotonic()
        elif time.monotonic() - since >= still_for:
            return
        time.sleep(0.01)


class TestDraggingASectionOnTheRecording(RecordingBaseline, WindowCase):
    def setUp(self):
        super().setUp()
        self.ctx.win.resize(1000, 700)
        self.ctx.win.show()
        QApplication.processEvents()
        self.open_again()

    def filled_in(self, seen):
        def step(window):
            seen.update(window.values())
            window.btn_apply.click()
        return step

    def test_a_drag_on_the_plot_fills_the_section_in(self):
        seen = {}
        patcher, opened = answering(baseline.RecordingBaselineDialog, select_on_graph, self.filled_in(seen))
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            self.ctx.btn_baseline.click()
            self.assertIn("Drag on the plot", self.ctx.btn_baseline.text())
            limits = self.ctx.ax.get_xlim()
            drag_on(self.ctx.canvas, self.ctx.ax, 10.0, 20.0)
            self.assertEqual(self.ctx.ax.get_xlim(), limits)                              # the drag marks: it does not zoom
            QApplication.processEvents()
        self.assertEqual(len(opened), 2)
        self.assertEqual(seen["dff.f0_method"], "section_mean")
        assert_allclose((seen["dff.f0_start_s"], seen["dff.f0_end_s"]), (10.0, 20.0), atol=0.2)
        assert_array_equal(self.ctx.cache["corr"], self.library_dff({k: seen[k] for k in SECTION}))
        QApplication.processEvents()
        self.assertTrue(self.ctx.rect_selector.active)                                     # zooming by drag is back
        self.assertTrue(self.ctx.btn_baseline.text().startswith("Baseline: average of"))

    def test_esc_ends_it(self):
        patcher, opened = answering(baseline.RecordingBaselineDialog, select_on_graph)
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            self.ctx.btn_baseline.click()
            self.assertFalse(self.ctx.rect_selector.active)
            self.assertTrue(section_pick.cancel_pick(self.ctx))                           # (what Esc does first: ui/main_window.py)
            QApplication.processEvents()
        self.assertTrue(self.ctx.rect_selector.active)
        self.assertEqual((len(opened), self.ctx.btn_baseline.text()), (1, "Baseline: double exponential"))

    def test_the_button_ends_it_too_and_so_does_another_recording(self):
        patcher, opened = answering(baseline.RecordingBaselineDialog, select_on_graph, select_on_graph)
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            self.ctx.btn_baseline.click()
            self.ctx.btn_baseline.click()
            self.assertIsNone(self.ctx.section_pick)
            self.ctx.btn_baseline.click()
            self.assertIsNotNone(self.ctx.section_pick)
            loading.open_recording(self.ctx, self.folder)
            QApplication.processEvents()
        self.assertIsNone(self.ctx.section_pick)
        self.assertEqual(len(opened), 2)

    def test_on_the_pyqtgraph_plot_too(self):
        self.ctx.settings["plot_engine"] = "pyqtgraph"
        switch_plot_engine(self.ctx)
        let_the_plot_settle(self.ctx.pg_viewbox)
        seen = {}
        widget = self.ctx.pg_widget
        viewport = widget.viewport()

        def at(t):
            y = float(np.mean(self.ctx.pg_viewbox.viewRange()[1]))
            return QPointF(widget.mapFromScene(self.ctx.pg_viewbox.mapViewToScene(QPointF(t, y))))

        def send(kind, point, button, buttons, then_run=True):
            QApplication.sendEvent(viewport, QMouseEvent(kind, point, QPointF(viewport.mapToGlobal(point.toPoint())), button, buttons,
                                                         Qt.KeyboardModifier.NoModifier))
            if then_run:
                QApplication.processEvents()

        patcher, opened = answering(baseline.RecordingBaselineDialog, select_on_graph, self.filled_in(seen))
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            self.ctx.btn_baseline.click()
            let_the_plot_settle(self.ctx.pg_viewbox)
            limits = list(self.ctx.pg_viewbox.viewRange()[0])
            left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
            send(QEvent.Type.MouseButtonPress, at(10.0), left, left)
            for t in (12.0, 15.0, 18.0, 20.0):
                send(QEvent.Type.MouseMove, at(t), none, left)
            send(QEvent.Type.MouseButtonRelease, at(20.0), left, none, then_run=False)
            assert_allclose(self.ctx.pg_viewbox.viewRange()[0], limits, rtol=1e-3)      # the drag marks: it does not zoom or pan
            let_the_plot_settle(self.ctx.pg_viewbox)                 # (the window opens again, and the recording is read and drawn)
        self.assertEqual(len(opened), 2)
        assert_allclose((seen["dff.f0_start_s"], seen["dff.f0_end_s"]), (10.0, 20.0), atol=0.3)
        assert_array_equal(self.ctx.cache["corr"], self.library_dff({k: seen[k] for k in SECTION}))


class TestSingleOccurrences(OpenCompare, GuiCase):
    def single(self, dlg, picks):
        """Switches to Single occurrences and ticks `picks`: {event: [occurrence numbers, from 1]}."""
        dlg.combo_mode.setCurrentIndex(dlg.combo_mode.findData(event_compare.MODE_SINGLE))
        for top in dlg._tops():
            name = top.text(0).split("  (")[0]
            for j in range(top.childCount()):
                top.child(j).setCheckState(0, Qt.CheckState.Checked if j + 1 in picks.get(name, ()) else Qt.CheckState.Unchecked)

    def test_the_mode_swaps_the_list_for_every_occurrence_and_the_sem_is_off(self):
        dlg = self.open()
        self.assertTrue(dlg.occurrence_tree.isHidden())
        self.single(dlg, {})
        self.assertTrue(dlg.event_list.isHidden())
        self.assertFalse(dlg.occurrence_tree.isHidden())
        self.assertFalse(dlg.chk_sem.isEnabled())
        top = next(t for t in dlg._tops() if t.text(0).startswith("L1P¹"))
        self.assertEqual(top.childCount(), 7)
        self.assertEqual(top.child(0).text(0), "#1 — 5.00 s")
        dlg.combo_mode.setCurrentIndex(dlg.combo_mode.findData(event_compare.MODE_AVERAGE))
        self.assertTrue(dlg.chk_sem.isEnabled())

    def test_each_ticked_occurrence_is_a_line_of_its_own_and_is_the_trial_event_peth_shows(self):
        dlg = self.open()
        self.single(dlg, {"L1P¹": [2, 5]})
        self.compare(dlg)
        self.assertEqual(self.errors, [])
        lines = self.drawn_lines(dlg)
        self.assertEqual([label for label, _, _ in lines], ["L1P¹ @ 10.00 s", "L1P¹ @ 25.00 s"])         # (no "(n=1)")
        self.assertEqual(len(dlg.fig.axes[0].collections), 0)                                                 # (and no band)
        self.assertEqual(dlg.fig._suptitle.get_text(), "Compare Occurrences — L1P¹ (2)")                      # (the legend names each)
        peth = pl.run_analysis("event_peth", self.ctx.cache, {"event": "L1P¹", "pre_s": 3, "post_s": 6}).tables["trials"]
        for number, (_, x, y) in zip((2, 5), lines):
            assert_allclose(y, peth[peth["Trial"] == number]["z_score"].to_numpy(), rtol=0, atol=1e-12)
        self.assertEqual(dlg._provenance()["parameters"]["single_times"], {"L1P¹": [10.0, 25.0]})
        self.assertEqual(list(dlg.tables["summary"]["Trials"]), [1, 1])

    def test_occurrences_of_two_events_together_and_a_replay_of_the_record(self):
        dlg = self.open()
        self.single(dlg, {"L1P¹": [1], "L1P⁰": [1]})
        self.compare(dlg)
        provenance = dlg._provenance()
        self.assertEqual(len(self.drawn_lines(dlg)), 2)
        self.assertEqual(dlg.fig._suptitle.get_text(), "Compare Occurrences (2)")                             # (of two different events)
        replay = pl.run_analysis(provenance["kind"], self.ctx.cache, provenance["parameters"]).tables["traces"]
        pd.testing.assert_frame_equal(replay, dlg.tables["traces"], check_exact=False, atol=1e-12)

    def test_with_nothing_ticked_the_figure_says_what_to_tick(self):
        dlg = self.open()
        self.errors.clear()
        self.single(dlg, {})
        self.compare(dlg)
        self.assertEqual([t.get_text() for t in dlg.fig.axes[0].texts], ["Tick the occurrences to compare"])
        self.assertEqual((dlg.tables, self.errors), ({}, []))

    def test_all_ticks_the_occurrences_of_the_open_events_only(self):
        dlg = self.open(events=["L1P¹"])
        self.single(dlg, {})
        dlg._set_all_ticked(True)
        self.assertEqual(list(dlg._ticked_occurrences()), ["L1P¹"])
        dlg._set_all_ticked(False)
        self.assertEqual(dlg._ticked_occurrences(), {})

    def test_averages_are_as_they_were_after_going_back(self):
        dlg = self.open()
        self.single(dlg, {"L1P¹": [1]})
        self.compare(dlg)
        dlg.combo_mode.setCurrentIndex(dlg.combo_mode.findData(event_compare.MODE_AVERAGE))
        self.assertEqual([label for label, _, _ in self.drawn_lines(dlg)], ["L1P¹ @ 5.00 s"])       # (what was compared stays until Compare is pressed)
        self.compare(dlg)
        self.assertEqual([label for label, _, _ in self.drawn_lines(dlg)], ["L1P¹ (n=7)", "L1P⁰ (n=7)"])
        self.assertEqual(len(dlg.fig.axes[0].collections), 2)


class TestTheMovingAverageIsAmongThePipelineOptions(unittest.TestCase):
    def test_the_options_window_offers_it_because_the_librarys_registry_does(self):
        option = next(o for s in api.pipeline.describe()["steps"] for o in s["options"] if o["name"] == "dff.f0_method")
        self.assertIn("running_mean", option["choices"])


if __name__ == "__main__":
    unittest.main()
