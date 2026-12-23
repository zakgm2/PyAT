"""The z-score baseline region in the window: one stretch of a recording's dF/F, chosen on it and saved with it, that z-scores every event. Chosen from Event
PETH's Baseline button, asked for before anything is z-scored against a region that is not there, shown by the status bar, left out of the pipeline settings,
and picked recording by recording for a group. What is computed with it is what the library computes."""

import json
import os
import shutil
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from numpy.testing import assert_allclose
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QDialog

import PyATCLI as pl
from PyATCLI import saved_state

from physicsanalysis_qt.analysis import baseline, event_compare, event_peth, peth, result_window
from physicsanalysis_qt.analysis.group import setup_dialog
from physicsanalysis_qt.analysis.group.region_dialog import RegionPickerDialog
from physicsanalysis_qt.app.pipeline_dialog import PipelineDialog
from physicsanalysis_qt.backend import api
from physicsanalysis_qt.loading import common as loading

from tests.test_baseline_options_gui import ACCEPTED, QUIET, REJECTED, OpenPeth, answering, drag_on, select_on_graph
from tests.test_draw_exported_csv import QUIET_TOAST
from tests.test_gui_reproduces import GuiCase, WindowCase

REGION = {"zscore.reference": "recording_region", "zscore.region_start_s": 10.0, "zscore.region_end_s": 20.0}
CUT = [{"mode": "cut_out", "start": 2.0, "end": 4.0}]


def choose(start, end):
    """What a person does in the region window: types the times and presses Apply."""
    def edit(window):
        window.spin_start.setValue(start)
        window.spin_end.setValue(end)
        window.btn_apply.click()
    return edit


def cancel(window):
    window.reject()


def saved(folder):
    """(from, to) of the region saved with the recording."""
    options = saved_state.read_saved_pipeline(folder)
    return options.get("zscore.region_start_s"), options.get("zscore.region_end_s")


class Regions:
    def quiet(self):
        self.errors = []
        for module in (baseline,):
            p = mock.patch.object(module, "show_error", lambda ctx, msg: self.errors.append(msg))
            p.start()
            self.addCleanup(p.stop)

    def asked(self, *steps):
        """The region window answering with `steps`, and the engine quiet; a context that counts the windows opened."""
        patcher, opened = answering(baseline.RegionDialog, *steps)
        return patcher, opened

    def library_trials(self, options, splices=None):
        cache = pl.load_recording(self.folder, pipeline=options)["cache"]
        if splices:
            cache = pl.apply_splices(cache, splices)[0]
        return pl.run_analysis("event_peth", cache, {"event": "L1P¹", "pre_s": 3.0, "post_s": 6.0}).tables["trials"]["z_score"].to_numpy()


class TestFromEventPeth(Regions, OpenPeth, GuiCase):
    def setUp(self):
        super().setUp()
        self.quiet()

    def choose_region(self, dlg, *region_steps):
        first, _ = answering(baseline.EventBaselineDialog, lambda m: m.btn_region.click())
        second, opened = answering(baseline.RegionDialog, *region_steps)
        with first, second, mock.patch(QUIET, return_value=QUIET_TOAST):
            dlg.btn_baseline.click()
            QApplication.processEvents()
        return opened

    def test_a_region_chosen_z_scores_every_trial_against_it_and_is_saved_with_the_recording(self):
        dlg = self.open_peth()
        dlg.trial_list.item(1).setCheckState(Qt.CheckState.Unchecked)
        opened = self.choose_region(dlg, choose(10.0, 20.0))
        self.assertEqual(len(opened), 1)
        self.assertEqual(dlg.btn_baseline.text(), "Baseline: region 10–20 s")
        self.assertIn("region 10–20 s", dlg.btn_baseline.toolTip())
        assert_allclose(dlg.peth_result["trial_matrix"].ravel(), self.library_trials(REGION), rtol=0, atol=1e-12)
        self.assertEqual(dlg._selected_trial_indices(), [0, 2, 3, 4, 5, 6])
        self.assertEqual(saved(self.folder), (10.0, 20.0))
        self.assertEqual(self.ctx.settings["pipeline"], {"zscore.reference": "recording_region"})              # the region is the recording's, not a setting
        self.assertEqual(self.errors, [])

    def test_the_record_replays_it(self):
        dlg = self.open_peth()
        self.choose_region(dlg, choose(10.0, 20.0))
        parameters = dlg._provenance()["parameters"]
        replay = pl.run_analysis("event_peth", pl.load_recording(self.folder, pipeline={"zscore.reference": "recording_region"})["cache"], parameters)
        assert_allclose(replay.tables["trials"]["z_score"].to_numpy(), dlg.peth_result["trial_matrix"].ravel(), rtol=0, atol=1e-12)

    def test_back_to_before_the_event_leaves_the_region_saved_for_next_time(self):
        dlg = self.open_peth()
        plain = np.array(dlg.peth_result["trial_matrix"])
        self.choose_region(dlg, choose(10.0, 20.0))
        self.choose_baseline(dlg, lambda m: (m.radio_before.setChecked(True), m.btn_apply.click()))
        self.assertEqual(dlg.btn_baseline.text(), "Baseline: before event")
        assert_allclose(dlg.peth_result["trial_matrix"], plain, rtol=0, atol=0)
        self.assertNotIn("zscore.reference", self.ctx.settings["pipeline"])
        self.assertEqual(saved(self.folder), (10.0, 20.0))
        seen = []
        self.choose_baseline(dlg, lambda m: (seen.append(m.radio_region.text()), m.radio_region.setChecked(True), m.btn_apply.click()))
        self.assertIn("10–20 s", seen[0])
        self.assertEqual(dlg.btn_baseline.text(), "Baseline: region 10–20 s")                               # (it had one: not asked again)
        assert_allclose(dlg.peth_result["trial_matrix"].ravel(), self.library_trials(REGION), rtol=0, atol=1e-12)

    def test_a_region_too_short_to_use_is_said_and_the_window_stays(self):
        dlg = self.open_peth()
        opened = self.choose_region(dlg, choose(10.0, 10.05))
        self.assertEqual(opened[0].result(), REJECTED)
        self.assertIn("at least", opened[0].problem.text())
        self.assertEqual(self.ctx.live_pipeline, {})
        self.assertEqual(saved(self.folder) if os.path.exists(saved_state.pipeline_sidecar_path(self.folder)) else (None, None), (None, None))

    def test_apply_with_nothing_chosen_asks_for_a_choice(self):
        dlg = self.open_peth()
        opened = self.choose_region(dlg, lambda m: m.btn_apply.click())
        self.assertIn("Choose a region first", opened[0].problem.text())
        self.assertEqual(self.ctx.live_pipeline, {})


class TestAskedBeforeZScoring(Regions, OpenPeth, GuiCase):
    """With z-scores set to a region of each recording and none chosen on this one."""

    def make_ctx(self, splices=None):
        ctx = super().make_ctx(splices)
        ctx.settings["pipeline"] = {"zscore.reference": "recording_region"}
        ctx.recording_pipeline = {**ctx.recording_pipeline, "zscore.reference": "recording_region"}
        ctx.live_pipeline = {"zscore.reference": "recording_region"}
        return ctx

    def setUp(self):
        super().setUp()
        self.quiet()
        self.modules(peth)

    def click(self, *steps):
        patcher, opened = answering(baseline.RegionDialog, *steps)
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            peth.launch_zscore_peth(self.ctx, 20.0)
            QApplication.processEvents()
        return opened

    def test_a_clicked_z_score_asks_first_and_then_runs(self):
        opened = self.click(choose(10.0, 20.0))
        self.assertEqual(len(opened), 1)
        header, rows = self.rec.csv_table()
        prov = self.rec.csv[0]["provenance"]
        cache = pl.load_recording(self.folder, pipeline={"zscore.reference": "recording_region"})["cache"]
        self.assert_same_export(header, rows, pl.run_analysis(prov["kind"], cache, prov["parameters"]).tables["window"], "region_zscore")

    def test_cancelled_nothing_is_computed(self):
        self.click(cancel)
        self.assertEqual(self.rec.csv, [])

    def test_with_a_region_saved_it_is_not_asked(self):
        self.click(choose(10.0, 20.0))
        self.assertEqual(self.click(), [])
        self.assertEqual(len(self.rec.csv), 2)

    def test_event_peth_asks_before_it_opens(self):
        shown = []
        patcher, opened = answering(baseline.RegionDialog, cancel)
        self.modules(event_peth)
        self.exec_side_effect = lambda dialog: shown.append(dialog) or 0
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            event_peth.launch_event_peth(self.ctx)
        self.assertEqual((len(opened), shown), (1, []))

    def test_compare_events_asks_too(self):
        shown = []
        patcher, opened = answering(baseline.RegionDialog, cancel)
        self.modules(event_compare)
        self.exec_side_effect = lambda dialog: shown.append(dialog) or 0
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            event_compare.launch_event_compare(self.ctx, ["L1P¹"], (3.0, 6.0, 1.0))
        self.assertEqual((len(opened), shown), (1, []))


class TestOnASplicedRecording(Regions, OpenPeth, GuiCase):
    def make_ctx(self, splices=None):
        return super().make_ctx(CUT)

    def setUp(self):
        super().setUp()
        self.quiet()

    def test_it_is_chosen_on_the_axis_shown_and_kept_in_times_as_recorded(self):
        patcher, _ = answering(baseline.RegionDialog, choose(10.0, 20.0))
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            baseline.choose_region(self.ctx)
        self.assertEqual(saved(self.folder), (12.0, 22.0))                                  # 2 s were cut out before it
        self.assertEqual(baseline.shown_region(self.ctx), (10.0, 20.0))
        dlg = self.open_peth()
        recorded = {**REGION, "zscore.region_start_s": 12.0, "zscore.region_end_s": 22.0}
        expected = self.library_trials(recorded)
        assert_allclose(dlg.peth_result["trial_matrix"].ravel(), expected, rtol=0, atol=1e-12)

    def test_one_a_splice_cut_out_is_asked_for_again(self):
        saved_state.set_pipeline(self.folder, {"zscore.region_start_s": 2.5, "zscore.region_end_s": 3.5})
        self.ctx.recording_pipeline = {**self.ctx.recording_pipeline, "zscore.reference": "recording_region",
                                       "zscore.region_start_s": 2.5, "zscore.region_end_s": 3.5}
        said = []
        patcher, _ = answering(baseline.RegionDialog, lambda m: (said.append(m.findChildren(baseline.QLabel)[0].text()), m.reject()))
        self.modules(peth)
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            peth.launch_zscore_peth(self.ctx, 20.0)
        self.assertIn("cut out", said[0])
        self.assertEqual(self.rec.csv, [])


class TestTheStatusBarButton(Regions, WindowCase):
    def setUp(self):
        super().setUp()
        self.quiet()
        self.ctx.win.resize(1000, 700)
        self.ctx.win.show()
        QApplication.processEvents()
        with mock.patch(QUIET, return_value=QUIET_TOAST):
            loading.open_recording(self.ctx, self.folder)
        QApplication.processEvents()

    def region_mode(self):
        self.ctx.settings["pipeline"] = {"zscore.reference": "recording_region"}
        with mock.patch(QUIET, return_value=QUIET_TOAST):
            loading.reopen_current(self.ctx)
        QApplication.processEvents()

    def test_it_is_shown_only_while_z_scores_are_against_a_region(self):
        self.assertTrue(self.ctx.btn_region.isHidden())
        self.region_mode()
        self.assertFalse(self.ctx.btn_region.isHidden())
        self.assertEqual(self.ctx.btn_region.text(), "Z-score region: choose…")

    def test_a_drag_on_the_plot_chooses_it_and_a_reload_keeps_it(self):
        self.region_mode()
        seen = []

        def filled_in(window):
            seen.append(window.values())
            window.btn_apply.click()

        patcher, opened = answering(baseline.RegionDialog, select_on_graph, filled_in)
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            self.ctx.btn_region.click()
            self.assertIn("Drag on the plot", self.ctx.btn_region.text())
            drag_on(self.ctx.canvas, self.ctx.ax, 10.0, 20.0)
            QApplication.processEvents()
        self.assertEqual(len(opened), 2)
        assert_allclose(seen[0], (10.0, 20.0), atol=0.2)
        self.assertEqual(saved(self.folder), seen[0])
        self.assertTrue(self.ctx.btn_region.text().startswith("Z-score region: "))
        with mock.patch(QUIET, return_value=QUIET_TOAST):
            loading.reopen_current(self.ctx)
        QApplication.processEvents()
        self.assertEqual(baseline.saved_region(self.ctx), seen[0])
        self.assertEqual(baseline.shown_region(self.ctx), seen[0])

    def test_options_ask_for_it_once_applied(self):
        self.region_mode()
        patcher, opened = answering(baseline.RegionDialog, choose(5.0, 15.0))
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            baseline.ask_for_region_if_missing(self.ctx)
            QApplication.processEvents()
        self.assertEqual((len(opened), saved(self.folder)), (1, (5.0, 15.0)))


class TestThePipelineOptions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, **values):
        description = api.pipeline.describe()
        dlg = PipelineDialog(None, description, {**description["defaults"], **values})
        self.addCleanup(dlg.deleteLater)
        return dlg

    def test_the_region_itself_is_not_a_setting(self):
        dlg = self.dialog()
        self.assertNotIn("zscore.region_start_s", dlg.editors)
        self.assertNotIn("zscore.region_end_s", dlg.editors)

    def test_it_is_named_in_words_and_the_stretch_before_the_event_stands_aside(self):
        dlg = self.dialog()
        combo = dlg.editors["zscore.reference"].combo
        self.assertEqual(combo.itemText(combo.findData("recording_region")), "A region of each recording that you choose")
        self.assertTrue(dlg.region_note.isHidden())
        combo.setCurrentIndex(combo.findData("recording_region"))
        self.assertFalse(dlg.region_note.isHidden())
        self.assertFalse(dlg.editors["zscore.baseline_start_s"].isEnabled())
        self.assertEqual(dlg.changed(), {"zscore.reference": "recording_region"})
        dlg.btn_reset.click()
        self.assertTrue(dlg.editors["zscore.baseline_start_s"].isEnabled())


class TestForAGroup(Regions, GuiCase):
    def setUp(self):
        super().setUp()
        self.quiet()
        self.folders = [self.folder]
        for name in ("Rat8-250101-101010", "Rat9-250101-101010"):
            folder = os.path.join(self.tmp, name)
            shutil.copytree(self.folder, folder, ignore=shutil.ignore_patterns("JSON saves"))
            os.rename(os.path.join(folder, "Rat7-250101-101010.Tbk"), os.path.join(folder, f"{name}.Tbk"))
            self.folders.append(folder)
        saved_state.set_pipeline(self.folders[1], {"zscore.region_start_s": 1.0, "zscore.region_end_s": 4.0})
        self.scans = self.ctx.engine.call("group.scan", {"folders": self.folders, "base_path": self.tmp}, timeout=60)["scans"]
        self.dlg = setup_dialog.GroupSetupDialog(None, self.ctx, self.scans, self.tmp)
        self.addCleanup(self.dlg.deleteLater)
        self.window = self.dlg.pages[2]
        self.dlg.pages[1].on_show()

    def pick(self, step):
        patcher, opened = answering(RegionPickerDialog, step)
        with patcher, mock.patch(QUIET, return_value=QUIET_TOAST):
            self.window.btn_regions.click()
            QApplication.processEvents()
        return opened

    def test_the_wizard_counts_the_regions_saved_and_waits_for_the_rest(self):
        self.assertTrue(self.window.radio_stretch.isChecked())
        self.window.radio_region.setChecked(True)
        self.assertEqual(self.window.lbl_regions.text(), "1 of 3 chosen")
        self.assertFalse(self.window.b0.isEnabled())
        self.assertTrue(any("2 still to go" in p for p in self.window.problems()), self.window.problems())

    def test_the_picker_shows_each_trace_and_saves_what_is_chosen_with_its_recording(self):
        self.window.radio_region.setChecked(True)
        seen = {}

        def step(picker):
            seen["start"] = picker.current()                               # (the first without a region)
            picker.list.setCurrentRow(0)
            QApplication.processEvents()
            trace = picker.traces[self.folders[0]]
            seen["samples"] = len(trace["x"])
            picker.dragged(20.0, 10.0)                                       # either way round
            picker.list.setCurrentRow(2)
            QApplication.processEvents()
            picker.spin_start.setValue(25.0)
            picker.spin_end.setValue(35.0)
            seen["count"] = picker.lbl_count.text()
            picker.btn_apply.click()

        self.pick(step)
        self.assertEqual(seen["start"], self.folders[0])
        self.assertEqual(seen["samples"], 40_000)
        self.assertEqual(seen["count"], "3 of 3 recordings have a region")
        self.assertEqual(saved(self.folders[0]), (10.0, 20.0))
        self.assertEqual(saved(self.folders[1]), (1.0, 4.0))
        self.assertEqual(saved(self.folders[2]), (25.0, 35.0))
        self.assertEqual(self.window.lbl_regions.text(), "3 of 3 chosen")
        self.assertEqual(self.window.problems(), [])
        spec = self.dlg.build_spec()
        self.assertEqual(spec.pipeline, {"zscore.reference": "recording_region"})
        self.assertEqual([e["region"] for e in spec.subjects], [[10.0, 20.0], [1.0, 4.0], [25.0, 35.0]])

    def test_the_same_times_can_be_given_to_all(self):
        self.window.radio_region.setChecked(True)

        def step(picker):
            picker.list.setCurrentRow(0)
            QApplication.processEvents()
            picker.dragged(12.0, 18.0)
            picker.btn_all.click()
            picker.btn_apply.click()

        self.pick(step)
        self.assertEqual([saved(f) for f in self.folders], [(12.0, 18.0)] * 3)

    def test_a_region_a_recording_cannot_use_stops_apply(self):
        self.window.radio_region.setChecked(True)
        said = {}

        def step(picker):
            picker.list.setCurrentRow(0)
            QApplication.processEvents()
            picker.dragged(12.0, 12.05)
            picker.btn_apply.click()
            said["problem"] = picker.problem.text()
            picker.reject()

        self.pick(step)
        self.assertIn("at least", said["problem"])
        self.assertFalse(os.path.exists(saved_state.pipeline_sidecar_path(self.folders[0])))

    def test_the_group_runs_with_them(self):
        self.window.radio_region.setChecked(True)

        def step(picker):
            picker.list.setCurrentRow(0)
            QApplication.processEvents()
            picker.dragged(12.0, 18.0)
            picker.btn_all.click()
            picker.btn_apply.click()

        self.pick(step)
        spec = self.dlg.build_spec()
        spec.markers = ["L1P¹"]
        out = os.path.join(self.tmp, "group")
        answer = self.ctx.engine.call("group.run", {"settings": spec.to_dict(), "out": out, "write_settings": True, "scans": self.scans}, timeout=120)
        with open(os.path.join(out, "analysis_settings.json"), encoding="utf-8") as f:
            written = json.load(f)
        self.assertEqual([e["region"] for e in written["spec"]["subjects"]], [[12.0, 18.0]] * 3)
        self.assertTrue(answer["files"])


if __name__ == "__main__":
    unittest.main()
