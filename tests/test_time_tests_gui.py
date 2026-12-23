"""Time-resolved tests in the window: the modal they are chosen in; Event PETH's marks, Clusters and Interval views, exports and records; and a group
analysis's choice of them in the wizard and the marks on its figures. The tests themselves are the library's; what is on screen and exported is what it
computes for the record the window writes."""

import json
import os
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QDialog

import PyATCLI as pl
from PyATCLI import reproduce as R
from PyATCLI.analyses import run_analysis
from PyATCLI.analysis.group import GroupSpec

from physicsanalysis_qt import context, figures
from physicsanalysis_qt.analysis import event_peth, open_results, time_tests_dialog
from physicsanalysis_qt.analysis.group import run as gui_run
from physicsanalysis_qt.analysis.time_tests_dialog import TimeTestsDialog

from tests import test_gui_reproduces                                     # (the module: importing its test classes would run them here too)
from tests.test_baseline_options_gui import OpenPeth
from tests.test_draw_exported_csv import QUIET_TOAST, draw_csv
from tests.test_group_design_gui import LAPTOP_HEIGHT, WizardCase
from tests.test_group_pipeline import GroupCase, simulated_loader, spec
from tests.test_gui_reproduces import TOL, GuiCase

ACCEPTED = QDialog.DialogCode.Accepted
BOTH = {"cluster": True, "bootstrap": True}


def pick(modal, cluster=True, bootstrap=True):
    modal.chk_cluster.setChecked(cluster)
    modal.chk_bootstrap.setChecked(bootstrap)


class TimedPeth(OpenPeth):
    def time_tests(self, dlg, edit=pick):
        """Presses Time tests…, changes the modal with edit(modal) and presses Apply."""
        def fake_exec(modal):
            edit(modal)
            modal.btn_apply.click()
            return ACCEPTED if modal.result() == ACCEPTED else QDialog.DialogCode.Rejected

        with mock.patch.object(TimeTestsDialog, "exec", fake_exec), mock.patch("physicsanalysis_qt.app.background._new_toast", return_value=QUIET_TOAST):
            dlg._choose_time_tests()

    def view(self, dlg, name):
        dlg._view_buttons[name].setChecked(True)

    def legend(self, dlg):
        legend = dlg.ax_line.get_legend()
        return [] if legend is None else [t.get_text() for t in legend.get_texts()]

    def untick(self, dlg, *trials):
        with mock.patch("physicsanalysis_qt.app.background._new_toast", return_value=QUIET_TOAST):
            for i in trials:
                dlg.trial_list.item(i).setCheckState(Qt.CheckState.Unchecked)


class TestEventPethTimeTests(TimedPeth, GuiCase):
    def test_none_is_chosen_to_begin_with_and_the_window_and_its_record_are_as_before(self):
        dlg = self.open_peth()
        self.assertFalse(dlg._view_buttons["clusters"].isVisibleTo(dlg))
        self.assertFalse(dlg._view_buttons["interval"].isVisibleTo(dlg))
        self.assertEqual(dlg.lbl_group.text(), "Group Z-Score trace — 7 of 7 trial(s)")
        self.assertFalse([name for name in dlg._provenance()["parameters"] if name.startswith("time_")])
        self.assertIn("none", dlg.btn_time.toolTip())

    def test_choosing_them_marks_the_figure_says_what_was_found_and_remembers_the_choice(self):
        dlg = self.open_peth()
        with mock.patch.object(context, "save_settings") as saved:
            self.time_tests(dlg)
        self.assertEqual(self.ctx.settings["peth_time_tests"], {"tests": BOTH, "alpha": 0.05})
        saved.assert_called_once()
        self.assertTrue(dlg._view_buttons["clusters"].isVisibleTo(dlg))
        self.assertTrue(dlg._view_buttons["interval"].isVisibleTo(dlg))
        text = dlg.lbl_group.text()
        self.assertIn("Clusters with p < 0.05 (7 trials, smallest possible p 0.0156): ", text)
        self.assertIn("Bootstrap 95% interval off zero (7 trials): ", text)
        self.assertIn(" s above", text)                                    # (every press of the fixture is followed by a response)
        labels = self.legend(dlg)
        self.assertIn("Cluster p < 0.05", labels)
        self.assertIn("Bootstrap 95%", labels)
        self.assertIn("Interval off zero", labels)
        self.view(dlg, "trials")                                           # every trial's own trace: nothing about their mean
        self.assertNotIn("Clusters with", dlg.lbl_group.text())
        self.assertNotIn("Cluster p < 0.05", self.legend(dlg))
        self.view(dlg, "auc")
        self.assertIn("Cluster p < 0.05", self.legend(dlg))
        self.assertIn("Group AUC", dlg.lbl_group.text())
        self.assertIn("Clusters with", dlg.lbl_group.text())

    def test_the_exported_tables_are_the_librarys_for_the_record_beside_them(self):
        dlg = self.open_peth()
        self.time_tests(dlg)
        for view, table in (("clusters", "time_clusters"), ("interval", "time_band")):
            with self.subTest(view=view):
                self.view(dlg, view)
                header, rows = self.rec.csv_table()
                provenance = dlg._provenance()
                library = self.lib_table(provenance, table)
                self.assertEqual(header, list(library.columns))
                self.assert_same_export(header, rows, library, table)
        parameters = dlg._provenance()["parameters"]
        self.assertEqual((parameters["time_cluster"], parameters["time_bootstrap"], parameters["time_alpha"]), (True, True, 0.05))
        self.assertGreater(parameters["time_consecutive_s"], 0)            # the one the bootstrap used, written out

    def test_unticking_a_trial_tests_the_ones_left(self):
        dlg = self.open_peth()
        self.time_tests(dlg)
        self.untick(dlg, 0)
        self.assertIn("(6 trials, smallest possible p 0.0312)", dlg.lbl_group.text())
        self.assertEqual(dlg._provenance()["parameters"]["selected_trials"], [2, 3, 4, 5, 6, 7])

    def test_too_few_trials_are_said_and_there_is_nothing_to_export_for_the_interval(self):
        dlg = self.open_peth()
        self.time_tests(dlg)
        self.untick(dlg, 0, 1, 2, 3)
        text = dlg.lbl_group.text()
        self.assertIn("Note: with 3 trials the cluster test cannot go below p = 0.25", text)
        self.assertIn("Note: no bootstrap interval from fewer than 6 trials (there are 3)", text)
        self.view(dlg, "interval")
        self.assertEqual(self.rec.csv_table(), ([], []))
        self.assertIn("There is no interval to export.", self.rec.csv[0]["why_nothing"]())
        self.assertIn("fewer than 6 trials", self.rec.csv[0]["why_nothing"]())
        self.view(dlg, "zscore")
        self.assertIsNone(self.rec.csv[0]["why_nothing"]())

    def test_with_no_trial_checked_nothing_is_asked_of_the_engine(self):
        dlg = self.open_peth()
        self.time_tests(dlg)
        with mock.patch.object(event_peth, "request_analysis") as asked:
            dlg._set_all_trials_checked(False)
        asked.assert_not_called()
        self.assertIn("Time-resolved tests: no trial is checked.", dlg.lbl_group.text())

    def test_the_same_trials_are_not_tested_twice(self):
        dlg = self.open_peth()
        self.time_tests(dlg)
        with mock.patch.object(event_peth, "request_analysis") as asked:
            self.view(dlg, "clusters")
            self.view(dlg, "peak")
            dlg._redraw()
        asked.assert_not_called()
        self.assertIn("Clusters with", dlg.lbl_group.text())

    def test_turning_a_test_off_takes_its_view_away_and_cancelling_changes_nothing(self):
        dlg = self.open_peth()
        self.time_tests(dlg)
        self.view(dlg, "interval")

        def cancel(modal):
            pick(modal, False, False)
            return QDialog.DialogCode.Rejected

        with mock.patch.object(TimeTestsDialog, "exec", cancel):
            dlg._choose_time_tests()
        self.assertEqual(dlg.time_settings, BOTH)
        self.assertEqual(dlg.active_view, "interval")
        self.time_tests(dlg, lambda m: pick(m, True, False))
        self.assertEqual(dlg.active_view, "zscore")
        self.assertFalse(dlg._view_buttons["interval"].isVisibleTo(dlg))
        self.assertNotIn("Bootstrap", dlg.lbl_group.text())
        self.time_tests(dlg, lambda m: m.btn_defaults.click())
        self.assertIsNone(self.ctx.settings["peth_time_tests"])
        self.assertEqual(dlg.lbl_group.text(), "Group Z-Score trace — 7 of 7 trial(s)")
        self.assertNotIn("Cluster p < 0.05", self.legend(dlg))

    def test_a_remembered_choice_is_made_when_the_window_opens_and_an_unusable_one_is_dropped(self):
        self.ctx.settings["peth_time_tests"] = {"tests": {"cluster": True}, "alpha": 0.01}
        dlg = self.open_peth()
        self.assertIn("Clusters with p < 0.01", dlg.lbl_group.text())
        self.assertTrue(dlg._view_buttons["clusters"].isVisibleTo(dlg))
        self.assertFalse(dlg._view_buttons["interval"].isVisibleTo(dlg))
        for kept in ("nonsense", {"tests": {"cluster": True, "no_such_setting": 1}}, {"tests": {"cluster": True}, "alpha": 7}):
            with self.subTest(kept=kept):
                self.assertEqual(time_tests_dialog.saved_in({"peth_time_tests": kept}, "peth_time_tests"), ({}, 0.05))

    def test_a_failure_is_said_once_and_not_tried_again_by_looking_around(self):
        dlg = self.open_peth()

        def refuse(ctx, kind, parameters, on_result, label=None, on_error=None, **k):
            on_error("the engine said no")

        with mock.patch.object(event_peth, "request_analysis", side_effect=refuse) as asked, mock.patch.object(event_peth, "show_error") as error:
            self.time_tests(dlg)
            self.view(dlg, "clusters")
            dlg._redraw()
        self.assertEqual(asked.call_count, 1)
        error.assert_called_once()
        self.assertIn("Time-resolved tests failed: the engine said no", dlg.lbl_group.text())

    def test_with_background_loading_it_says_it_is_working_and_draws_the_answer_when_it_comes(self):
        dlg = self.open_peth()
        self.ctx.settings["background_loading"] = True
        self.time_tests(dlg)
        self.assertIn("Time-resolved tests: working…", dlg.lbl_group.text())
        end = time.monotonic() + 60
        while dlg._time_answer() is None and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.005)
        self.assertIsNotNone(dlg._time_answer(), "no answer came")
        self.assertIn("Clusters with p < 0.05 (7 trials", dlg.lbl_group.text())


class TestAnExportFromDiskReplays(TimedPeth, GuiCase):
    def test_a_clusters_export_is_reproduced_from_the_record_written_with_it(self):
        dlg = self.open_peth()
        self.time_tests(dlg, lambda m: (pick(m), m.spin_seed.setValue(5), m.spin_permutations.setValue(500)))
        self.view(dlg, "clusters")
        header, rows = self.rec.csv_table()
        self.assertGreater(len(rows), 0)
        csv_path, record = test_gui_reproduces.TestEndToEnd.write_exports(self, header, rows, dlg._provenance())      # (the app's own export funnel)
        replay = R.reproduce(record, compare=[csv_path], tolerance=TOL, strict=True)
        self.assertTrue(replay.ok, replay.comparisons)
        self.assertEqual(replay.comparisons[0]["table"], "time_clusters")
        self.assertEqual(replay.result.parameters["time_seed"], 5)

    def test_each_test_view_exported_is_drawn_by_open_results_and_a_replay_marks_the_whole_figure(self):
        dlg = self.open_peth()
        self.time_tests(dlg)
        for view in ("clusters", "interval"):
            with self.subTest(view=view):
                self.view(dlg, view)
                header, rows = self.rec.csv_table()
                csv_path, _record = test_gui_reproduces.TestEndToEnd.write_exports(self, header, rows, dlg._provenance())
                ax = draw_csv(csv_path).axes[0]
                if view == "clusters":
                    self.assertEqual([t.get_text() for t in ax.get_yticklabels()], [f"Cluster {i + 1}" for i in range(len(rows))])
                else:
                    self.assertIn("Interval off zero", legends(ax))
        provenance = dlg._provenance()
        replayed = run_analysis("event_peth", self.ctx.cache, provenance["parameters"], store_labels=self.ctx.store_labels)
        figure = figures.build_figure(replayed.tables, "event_peth", replayed.parameters)
        found = [t for ax in figure.axes if ax.get_legend() for t in (x.get_text() for x in ax.get_legend().get_texts())]
        for label in ("Cluster p < 0.05", "Bootstrap 95%", "Interval off zero"):
            self.assertIn(label, found)


class TestTheGroupWizardsTimeTests(WizardCase):
    def choose(self, edit, accept=True):
        measures = self.dlg.pages[3]

        def fake_exec(modal):
            self.assertFalse(modal.spin_alpha.isVisibleTo(modal))          # (the level is the Measures page's)
            edit(modal)
            if not accept:
                return QDialog.DialogCode.Rejected
            modal.btn_apply.click()
            return modal.result()

        with mock.patch.object(TimeTestsDialog, "exec", fake_exec):
            measures.btn_time.click()
        return measures

    def test_none_to_begin_with_and_what_is_chosen_goes_into_the_settings(self):
        self.assertEqual(self.dlg.build_spec().time_tests, {})
        self.assertIn("none", self.dlg.pages[3].lbl_time.text())
        measures = self.choose(lambda m: (pick(m), m.spin_permutations.setValue(2000)))
        self.assertIn("cluster permutation, bootstrap intervals", measures.lbl_time.text())
        self.assertEqual(self.dlg.build_spec().time_tests, {**BOTH, "permutations": 2000})
        self.choose(lambda m: pick(m, False, False), accept=False)
        self.assertEqual(self.dlg.build_spec().time_tests, {**BOTH, "permutations": 2000})
        self.choose(lambda m: m.btn_defaults.click())
        self.assertEqual(self.dlg.build_spec().time_tests, {})

    def test_the_review_says_they_will_be_made_and_the_pages_still_fit_a_laptop(self):
        self.two_animals_two_conditions()
        self.choose(pick)
        self.dlg.pages[1].on_show()
        self.dlg._show_page(4)
        self.assertIn("Time-resolved tests", self.dlg.pages[4].lbl_summary.text())
        for index in range(len(self.dlg.pages)):
            self.dlg._show_page(index)
            self.assertLessEqual(self.dlg.minimumSizeHint().height(), LAPTOP_HEIGHT, index)


def condition_loader(n_recordings, stronger):
    """The stand-in recordings, those in `stronger` with a much larger response to "big"."""
    base = simulated_loader(n_recordings)

    def load(folder, regression_method, store_labels, progress):
        out = base(folder, regression_method, store_labels, progress)
        if folder in stronger:
            y = out["y"].copy()
            for event in out["groups"]["big"]:
                since = out["x"] - event
                y += np.where(since >= 0, 8.0 * np.exp(-np.clip(since, 0, None) / 1.5), 0.0)
            out["y"] = y
        return out

    return load


def legends(ax):
    legend = ax.get_legend()
    return [] if legend is None else [t.get_text() for t in legend.get_texts()]


class TestTheGroupFigures(unittest.TestCase):
    def test_a_response_found_across_animals_is_marked_under_the_mean_traces(self):
        group = spec(8)
        group.time_tests = dict(BOTH)
        results = pl.run_group_analysis(group, load=simulated_loader(8))
        ax = figures.build_all_figures(results)["traces_big"].axes[0]
        found = legends(ax)
        for label in ("cluster p < 0.05", "bootstrap 95% interval", "interval off zero"):
            self.assertIn(label, found)
        self.assertLess(ax.get_ylim()[0], min(line.get_ydata().min() for line in ax.lines if line.get_transform() == ax.transData))

    def test_without_tests_the_mean_traces_are_as_before(self):
        results = pl.run_group_analysis(spec(8), load=simulated_loader(8))
        found = legends(figures.build_all_figures(results)["traces_big"].axes[0])
        self.assertFalse([label for label in found if "cluster" in label or "interval" in label], found)

    def test_levels_that_differ_within_an_animal_are_marked_on_its_panel_of_the_compared_traces(self):
        subjects = [{"subject": f"S{a}", "folder": f"f{8 * a + 4 * c + k}", "factors": {"condition": level}, "session": k + 1}
                    for a in range(2) for c, level in enumerate(("sucrose", "extinction")) for k in range(4)]
        group = GroupSpec(group_name="G", subjects=subjects, markers=["big"], metrics=["auc"], smooth_seconds=0.5, compare="condition",
                          time_tests={"cluster": True})
        results = pl.run_group_analysis(group, load=condition_loader(16, {s["folder"] for s in subjects if s["factors"]["condition"] == "sucrose"}))
        drawn = {plot.label: figures.build_plot(results, plot) for plot in figures.design_plots(results) if plot.kind == "compare_traces"}
        panels = {name: figure.axes[0] for name, figure in drawn.items()}
        mark = "sucrose vs extinction: p < 0.05"
        for animal in ("S0", "S1"):                                          # 4 sessions against 4: p can be 2/70
            self.assertIn(mark, legends(panels[animal]))
        self.assertNotIn(mark, legends(panels["All animals"]))               # across 2 animals it cannot be below 0.5
        self.assertEqual(len({ax.get_ylim() for ax in panels.values()}), 1)  # (room made once for the axis they share)


class TestAGroupRunWithTimeTests(GroupCase):
    def test_the_run_writes_the_tables_and_marks_the_figures_and_opens_again_with_both(self):
        group = spec()
        group.time_tests = dict(BOTH)
        gui_run.start_group_run(self.ctx, group, self.out)
        self.assertEqual(self.errors, [])
        (results, _), = self.shown
        for name in ("time_tests.csv", "time_clusters.csv", "time_bands.csv", "figure_traces_big.png"):
            self.assertTrue(os.path.isfile(os.path.join(self.out, name)), name)
        with open(os.path.join(self.out, "analysis_settings.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["spec"]["time_tests"], BOTH)
        marked = legends(figures.build_all_figures(results)["traces_big"].axes[0])
        self.assertIn("cluster p < 0.05", marked)
        self.shown.clear()
        with mock.patch.object(open_results, "show_error", lambda ctx, msg, *a, **k: self.fail(msg)):
            open_results.open_results(self.ctx, self.out)
        (opened, _), = self.shown
        self.assertEqual(legends(figures.build_all_figures(opened)["traces_big"].axes[0]), marked)
        self.assertEqual(pl.group_report_text(opened), pl.group_report_text(results))


class TestTheTimeTestsModal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make(self, settings=None, alpha=0.05):
        modal = TimeTestsDialog(None, settings or {}, alpha, about="What is tested.")
        self.addCleanup(modal.deleteLater)
        return modal

    def test_it_holds_what_it_was_given_and_gives_back_only_what_differs_from_the_defaults(self):
        modal = self.make()
        self.assertEqual(modal.values(), ({}, 0.05))
        given = {"cluster": True, "bootstrap": True, "cluster_p": 0.01, "permutations": 2000, "resamples": 3000, "consecutive_s": 0.75, "seed": 4}
        self.assertEqual(self.make(given, 0.01).values(), (given, 0.01))

    def test_settings_of_tests_that_are_not_made_are_not_kept(self):
        modal = self.make({"cluster": True, "seed": 3})
        modal.chk_cluster.setChecked(False)
        self.assertEqual(modal.values(), ({}, 0.05))

    def test_the_boxes_of_a_test_that_is_not_chosen_are_greyed(self):
        modal = self.make()
        self.assertFalse(modal.spin_permutations.isEnabled())
        self.assertFalse(modal.spin_resamples.isEnabled())
        self.assertFalse(modal.spin_seed.isEnabled())
        pick(modal, True, False)
        self.assertTrue(modal.spin_permutations.isEnabled())
        self.assertFalse(modal.spin_resamples.isEnabled())
        pick(modal, False, True)
        self.assertTrue(modal.chk_automatic.isEnabled())
        self.assertFalse(modal.spin_consecutive.isEnabled())               # automatic
        modal.chk_automatic.setChecked(False)
        self.assertTrue(modal.spin_consecutive.isEnabled())

    def test_without_a_level_of_its_own_the_analysis_s_is_used(self):
        modal = self.make({"cluster": True}, alpha=None)
        self.assertEqual(modal.values(), ({"cluster": True}, None))
        self.assertFalse(modal.spin_alpha.isVisibleTo(modal))

    def test_what_the_library_will_not_take_is_said_and_the_modal_stays(self):
        modal = self.make()
        pick(modal)
        with mock.patch.object(time_tests_dialog.api.stats, "time_test_problems", return_value=["That cannot be."]):
            modal.btn_apply.click()
        self.assertNotEqual(modal.result(), ACCEPTED)
        self.assertEqual(modal.problem.text(), "That cannot be.")
        modal.chk_cluster.setChecked(False)                                # (a change puts the complaint away)
        self.assertFalse(modal.problem.isVisibleTo(modal))
        modal.btn_apply.click()
        self.assertEqual(modal.result(), ACCEPTED)


if __name__ == "__main__":
    unittest.main()
