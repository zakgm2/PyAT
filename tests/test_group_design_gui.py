"""The app's side of a group design (animals, factors, sessions): the table of the wizard's first page and the design CSV it reads and writes, what the
later pages say of it, and a designed analysis run and opened again with a set of figures for each of its cells."""

import os
import tempfile
import types
import unittest
from dataclasses import replace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pandas as pd
from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWidgets import QApplication

import PyATCLI as pl
from PyATCLI.analysis.group import GroupSpec

from physicsanalysis_qt import figures
from physicsanalysis_qt.analysis import open_results
from physicsanalysis_qt.analysis.group import results_dialog
from physicsanalysis_qt.analysis.group import run as gui_run
from physicsanalysis_qt.analysis.group.setup_dialog import GroupSetupDialog
from physicsanalysis_qt.ui.workspace import present

from tests.test_group_pipeline import GroupCase, simulated_loader
from tests.test_gui_reproduces import WindowCase

NAMES = ["Rat1-a", "Rat1-b", "Rat2-a", "Rat2-b"]


def scans(base):
    """What group.scan answers for four recordings; the second of each animal was made first."""
    times = [30.0 + 20 * i for i in range(10)]
    out = []
    for name in NAMES:
        out.append({"folder": os.path.join(base, name), "label": name, "name": name, "error": None, "n_splices": 0, "n_saved_markers": 0,
                    "warnings": [], "n_events": len(times), "groups": {"lever": list(times)}, "t_range": (0.0, 300.0),
                    "start_time": "2025-01-01T10:00:00" if name.endswith("b") else "2025-01-02T10:00:00"})
    return out


class WizardCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = self._tmp.name
        ctx = types.SimpleNamespace(settings={}, win=None, store_labels={})
        self.dlg = GroupSetupDialog(None, ctx, scans(self.base), self.base)
        self.addCleanup(self.dlg.deleteLater)
        self.page = self.dlg.pages[0]

    def headers(self, table):
        return [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]

    def two_animals_two_conditions(self):
        self.assertEqual(self.page.add_factor("condition"), "")
        for rows, subject in (((0, 1), "Rat1"), ((2, 3), "Rat2")):
            self.page.fill("Subject", subject, rows)
        self.page.fill("condition", "sucrose", (0, 2))
        self.page.fill("condition", "extinction", (1, 3))


class TestTheDesignTable(WizardCase):
    def test_a_factor_is_a_column_that_is_filled_and_can_be_removed(self):
        self.assertEqual(self.page.add_factor(" condition "), "")
        self.assertEqual(self.headers(self.page.table)[1:4], ["Subject", "condition", "Session"])
        self.page.fill("condition", "sucrose", (0, 1))
        self.assertEqual([r["factors"]["condition"] for r in self.page.included()], ["sucrose", "sucrose", "", ""])
        self.page.remove_factor("condition")
        self.assertEqual(self.headers(self.page.table)[1:4], ["Subject", "Session", "Recording"])
        self.assertNotIn("factors", self.page.entries()[0])

    def test_a_factor_needs_a_name_of_its_own(self):
        self.page.add_factor("condition")
        for name in ("", "Condition", "subject", "Session", "marker"):
            self.assertNotEqual(self.page.add_factor(name), "", name)
        self.assertEqual(self.page.factors, ["condition"])
        self.assertFalse(self.page.lbl_design.isHidden())

    def test_one_recording_per_animal_is_set_up_as_it_always_was(self):
        spec = self.dlg.build_spec()
        self.assertEqual([sorted(s) for s in spec.subjects], [["folder", "subject"]] * 4)
        self.assertEqual(self.page.problems(), [])

    def test_the_settings_carry_the_animals_factors_and_sessions(self):
        self.page.add_factor("condition")
        self.page.fill("Subject", "Rat1", (0, 1))
        self.page.fill("Subject", "Rat2", (2, 3))
        self.page.fill("condition", "sucrose", range(4))
        spec = self.dlg.build_spec()
        self.assertEqual([(s["subject"], s["factors"]["condition"], s["session"]) for s in spec.subjects],
                         [("Rat1", "sucrose", 2), ("Rat1", "sucrose", 1), ("Rat2", "sucrose", 2), ("Rat2", "sucrose", 1)])    # by time recorded
        self.assertEqual(self.page.problems(), [])
        self.assertEqual(spec.problems(), ["Pick at least one marker."])                              # (the next page's business)

    def test_a_recording_without_a_level_stops_the_first_page(self):
        self.two_animals_two_conditions()
        self.page.fill("condition", "", (3,))
        self.dlg._go(1)
        self.assertEqual(self.dlg.stack.currentIndex(), 0)
        self.assertIn("has no condition", self.dlg.lbl_problem.text())

    def test_without_factors_an_animal_recorded_twice_needs_session_numbers(self):
        self.page.fill("Subject", "Rat1", (0, 1))
        self.assertIn("Subject names must be unique", " ".join(self.page.problems()))
        self.assertTrue(self.page.number_sessions())
        self.assertEqual(self.page.problems(), [])
        self.assertEqual([r["session"] for r in self.page.included()], ["2", "1", "1", "1"])

    def test_a_session_that_is_not_a_number_is_said_to_be_wrong(self):
        self.two_animals_two_conditions()
        for typed in ("two", "0", "1.5"):
            self.page.fill("Session", typed, (0,))
            self.assertIn("whole number", " ".join(self.page.problems()), typed)
            self.assertFalse(self.page.number_sessions())

    def test_recordings_all_of_one_animal_are_refused(self):
        self.page.add_factor("condition")
        self.page.fill("Subject", "Rat1", range(4))
        self.page.fill("condition", "sucrose", (0, 1))
        self.page.fill("condition", "extinction", (2, 3))
        self.assertIn("at least two animals", " ".join(self.page.problems()))


class TestTheDesignFile(WizardCase):
    def write(self, text):
        path = os.path.join(self.base, "design.csv")
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return path

    def test_it_fills_the_table_and_unticks_what_it_does_not_list(self):
        self.page.add_factor("old")
        path = self.write("folder,subject,session,condition\nRat1-a,Rat1,2,sucrose\nRat1-b,Rat1,1,sucrose\nRat2-a,Rat2,,sucrose\ngone,Rat9,,sucrose\n")
        self.assertTrue(self.page.import_design(path))
        self.assertEqual(self.page.factors, ["condition"])
        self.assertEqual([(e["subject"], e["factors"]["condition"], e.get("session")) for e in self.page.entries()],
                         [("Rat1", "sucrose", 2), ("Rat1", "sucrose", 1), ("Rat2", "sucrose", None)])
        self.assertEqual(self.page.table.item(3, 0).checkState(), Qt.CheckState.Unchecked)
        self.assertIn("Not found here, though listed: gone", self.page.lbl_design.text())
        self.assertIn("3 of 4", self.page.lbl_count.text())

    def test_a_file_that_is_not_a_design_says_why_and_changes_nothing(self):
        before = self.page.entries()
        for text, words in (("a,b\n1,2\n", "needs the columns folder and subject"), ("folder,subject\nelsewhere,x\n", "None of the recordings"),
                            ("folder,subject,marker\nRat1-a,Rat1,x\n", "cannot be a factor's name")):
            self.assertFalse(self.page.import_design(self.write(text)))
            self.assertIn(words, self.page.lbl_design.text())
        self.assertEqual(self.page.entries(), before)
        self.assertEqual(self.page.factors, [])

    def test_what_is_exported_is_what_the_library_reads_back(self):
        self.two_animals_two_conditions()
        path = os.path.join(self.base, "mine.csv")
        self.assertTrue(self.page.export_design(path))
        back = pl.read_design(path)
        self.assertEqual([(e["subject"], e["factors"]["condition"], e["session"]) for e in back],
                         [("Rat1", "sucrose", 1), ("Rat1", "extinction", 1), ("Rat2", "sucrose", 1), ("Rat2", "extinction", 1)])


class TestTheLaterPages(WizardCase):
    def to_page(self, index):
        while self.dlg.stack.currentIndex() < index:
            at = self.dlg.stack.currentIndex()
            if at == 1:
                self.dlg.pages[1].table.item(0, 0).setCheckState(Qt.CheckState.Checked)
            self.dlg._go(1)
            self.assertEqual(self.dlg.stack.currentIndex(), at + 1, self.dlg.lbl_problem.text())

    def test_the_markers_are_counted_in_recordings(self):
        self.two_animals_two_conditions()
        self.to_page(1)
        table = self.dlg.pages[1].table
        self.assertEqual((table.item(0, 3).text(), table.item(0, 4).text()), ("4 of 4", "10"))

    def test_the_review_lists_every_recording_under_its_cell(self):
        self.two_animals_two_conditions()
        self.to_page(4)
        page = self.dlg.pages[4]
        self.assertIn("2 animals, 4 recordings", page.lbl_summary.text())
        self.assertIn("condition (sucrose, extinction)", page.lbl_summary.text())
        self.assertEqual(self.headers(page.table), ["Usable trials", "Cell", "Session", "lever"])
        rows = [[page.table.item(r, c).text() for c in range(4)] for r in range(page.table.rowCount())]
        self.assertEqual(rows, [["Rat1", "sucrose", "1", "10"], ["Rat2", "sucrose", "1", "10"], ["All of sucrose", "", "", "20"],
                                ["Rat1", "extinction", "1", "10"], ["Rat2", "extinction", "1", "10"], ["All of extinction", "", "", "20"]])
        self.assertEqual(page.lbl_problems.text(), "")

    def test_a_plain_groups_review_is_a_row_per_subject_and_a_total(self):
        self.to_page(4)
        page = self.dlg.pages[4]
        self.assertIn("4 subjects", page.lbl_summary.text())
        self.assertEqual(self.headers(page.table), ["Usable trials", "lever"])
        self.assertEqual((page.table.rowCount(), page.table.item(4, 0).text(), page.table.item(4, 1).text()), (5, "All subjects", "40"))


class TestComparingAFactor(WizardCase):
    def to_measures(self):
        self.dlg._go(1)
        self.assertEqual(self.dlg.stack.currentIndex(), 1, self.dlg.lbl_problem.text())
        self.dlg.pages[1].table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        self.dlg._go(1)
        self.dlg._go(1)
        self.assertEqual(self.dlg.stack.currentIndex(), 3, self.dlg.lbl_problem.text())
        return self.dlg.pages[3]

    def test_the_first_factor_with_two_levels_is_offered_and_chosen(self):
        self.two_animals_two_conditions()
        self.page.add_factor("region")
        self.page.fill("region", "mPFC", range(4))
        page = self.to_measures()
        combo = page.combo_compare
        self.assertEqual([combo.itemData(i) for i in range(combo.count())], ["condition", ""])           # (one region: nothing to compare)
        self.assertTrue(page.lbl_between.isHidden())
        self.assertFalse(page.box_compare.isHidden())
        self.assertEqual(self.dlg.build_spec().compare, "condition")
        self.assertEqual(self.dlg.build_spec().problems(), [])

    def test_a_factor_that_only_differs_between_animals_is_not_offered_and_why_is_said(self):
        self.two_animals_two_conditions()
        self.page.add_factor("region")
        self.page.fill("region", "mPFC", [0, 1])
        self.page.fill("region", "NaC", [2, 3])
        page = self.to_measures()
        combo = page.combo_compare
        self.assertEqual([combo.itemData(i) for i in range(combo.count())], ["condition", ""])
        self.assertFalse(page.lbl_between.isHidden())
        self.assertIn("Not offered: region.", page.lbl_between.text())

    def test_choosing_not_to_compare_is_kept(self):
        self.two_animals_two_conditions()
        page = self.to_measures()
        page.combo_compare.setCurrentIndex(1)
        page.combo_compare.activated.emit(1)
        self.dlg._go(-1)
        self.dlg._go(1)
        self.assertEqual(page.combo_compare.currentData(), "")
        self.assertIsNone(self.dlg.build_spec().compare)

    def test_a_group_without_factors_has_nothing_to_compare(self):
        page = self.to_measures()
        self.assertTrue(page.box_compare.isHidden())
        self.assertNotIn("compare", self.dlg.build_spec().to_dict())

    def test_the_review_says_what_will_be_tested_and_how_small_p_can_get(self):
        self.two_animals_two_conditions()
        self.to_measures()
        self.dlg._go(1)
        text = self.dlg.pages[4].lbl_summary.text()
        self.assertIn("the levels of condition are then compared", text)
        self.assertIn("Rat1: 1 sucrose and 1 extinction sessions", text)
        self.assertIn("2 animals with both sucrose and extinction", text)
        self.assertIn("smallest possible p 0.5", text)


def designed_spec(compare=None):
    """Three animals, each recorded once under each of two conditions: the stand-in recordings f0 to f5 (tests/test_group_pipeline.py)."""
    subjects = [{"subject": f"S{i % 3}", "folder": f"f{i}", "factors": {"condition": "sucrose" if i < 3 else "extinction"}, "session": 1}
                for i in range(6)]
    return GroupSpec(group_name="G", subjects=subjects, markers=["big", "small"], metrics=["auc", "peak"], smooth_seconds=0.5, compare=compare)


# The tallest the main window may be made to need: what is left of a 1366x768 laptop screen once the taskbar and title bar are off it.
LAPTOP_HEIGHT = 700


class TestTheResultsLeaveTheWindowOnTheScreen(WindowCase):
    """A group's results are a tab of the main window, so what they cannot be made smaller than, the main window cannot either. Their larger figures
    are taller than a screen: shown at that size and no smaller, they once held the main window taller than the screen, and maximised it ran on under
    the taskbar."""

    def results_tab(self):
        self.narrowest = self.ctx.win.minimumSizeHint().width()                             # (with the recording alone: the fonts decide it)
        every = replace(designed_spec("condition"), metrics=["auc", "peak", "mean", "latency", "decay"])        # (the more measures, the taller)
        results = pl.run_group_analysis(every, load=simulated_loader())
        dialog = results_dialog.GroupResultsDialog(self.ctx.win, self.ctx, results, self.tmp)
        self.addCleanup(dialog.reject)
        present(self.ctx, dialog, "Group results", recording=False)
        dialog.tabs.setCurrentIndex(1)
        return dialog

    def test_no_figure_makes_the_main_window_need_more_than_a_laptop_screen(self):
        dialog = self.results_tab()
        for _folder, page in dialog.figures_tab.pages.values():
            dialog.figures_tab.combo_cell.setCurrentIndex(dialog.figures_tab.stack.indexOf(page))
            for index in range(page.combo_kind.count()):                                    # (one of each kind of figure)
                page.combo_kind.setCurrentIndex(index)
                self.app.processEvents()
                key = page.current.key
                needed = self.ctx.win.minimumSizeHint()
                self.assertLessEqual(needed.width(), self.narrowest, key)
                self.assertLessEqual(needed.height(), LAPTOP_HEIGHT, key)
                # ... and the figure is still not drawn smaller than it can be read at: the area around it scrolls instead
                self.assertIs(page.scroll.widget(), page.stack)
                self.assertEqual((page.stack.minimumWidth(), page.stack.minimumHeight()), page.min_sizes[key], key)

    def cell_page(self):
        """The figures of the first cell, shown (the whole design's come before them)."""
        tab = self.results_tab().figures_tab
        tab.combo_cell.setCurrentIndex(tab.combo_cell.findData("sucrose"))
        return tab.pages["sucrose"][1]

    def test_a_figure_keeps_its_readable_size_however_often_it_has_been_shown(self):
        page = self.cell_page()
        diagnostics = next(plot for plot in page.plots if plot.key == "diagnostics_auc")
        wanted = results_dialog._min_canvas_size(results_dialog.figures.build_plot(page.results, diagnostics))
        for _ in range(3):                                      # a canvas resizes its figure to itself each time it is shown at another size
            for key in ("diagnostics_auc", "traces_big"):
                page.show_key(key)
                page.canvases[key].resize(600, 400)
                self.app.processEvents()
        page.show_key("diagnostics_auc")
        self.assertEqual((page.stack.minimumWidth(), page.stack.minimumHeight()), wanted)

    def test_another_measure_is_drawn_in_the_same_scrolling_area(self):
        page = self.cell_page()
        page.show_key("measures_auc")
        page.choosers["measure"][1].setCurrentIndex(1)
        self.assertEqual(page.current.key, "measures_peak")
        canvas = page.canvases["measures_peak"]
        self.assertIsInstance(canvas, results_dialog._FigureCanvas)
        self.assertIs(page.stack.currentWidget(), canvas)
        self.app.processEvents()
        self.assertLessEqual(self.ctx.win.minimumSizeHint().height(), LAPTOP_HEIGHT)

    def test_so_is_another_figure_of_the_whole_design(self):
        tab = self.results_tab().figures_tab
        page = tab.stack.currentWidget()
        page.choosers["measure"][1].setCurrentIndex(1)
        canvas = page.canvases["comparison_big_peak"]
        self.assertIsInstance(canvas, results_dialog._FigureCanvas)
        self.assertIs(page.stack.currentWidget(), canvas)
        self.app.processEvents()
        self.assertLessEqual(self.ctx.win.minimumSizeHint().height(), LAPTOP_HEIGHT)

    def test_the_wheel_over_a_figure_is_left_for_the_area_to_scroll_with(self):
        page = self.cell_page()
        canvas = page.stack.currentWidget()
        wheel = QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(0, 0), QPoint(0, -120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        canvas.wheelEvent(wheel)
        self.assertFalse(wheel.isAccepted())


def compared_sessions_spec():
    """Three animals, each recorded twice under each of two conditions: the stand-in recordings f0 to f11."""
    subjects = [{"subject": f"S{a}", "folder": f"f{4 * a + 2 * c + k}", "factors": {"condition": level}, "session": k + 1}
                for a in range(3) for c, level in enumerate(("sucrose", "extinction")) for k in range(2)]
    return GroupSpec(group_name="G", subjects=subjects, markers=["big", "small"], metrics=["auc", "peak"], smooth_seconds=0.5, compare="condition")


def panel_titles(figure):
    return [ax.get_title() for ax in figure.axes if ax.get_title()]


def box_items(page, attribute):
    """What one of the boxes above a figure lists, or None if the box is not there."""
    label, box = page.choosers[attribute]
    if box.isHidden():
        return None
    return [box.itemText(i) for i in range(box.count())]


def choose(page, attribute, text):
    box = page.choosers[attribute][1]
    box.setCurrentIndex(box.findText(text))


def choose_kind(page, text):
    page.combo_kind.setCurrentIndex(page.combo_kind.findText(text))


class TestTheFiguresOfTheWholeDesign(GroupCase):
    def window_for(self, group_spec, n_recordings):
        results = pl.run_group_analysis(group_spec, load=simulated_loader(n_recordings))
        dialog = results_dialog.GroupResultsDialog(self.ctx.win, self.ctx, results, self.out)
        self.addCleanup(dialog.deleteLater)
        return results, dialog

    def test_they_come_first_in_the_box_above_the_figures(self):
        _results, dialog = self.window_for(compared_sessions_spec(), 12)
        tab = dialog.figures_tab
        self.assertEqual([tab.combo_cell.itemText(i) for i in range(tab.combo_cell.count())],
                         ["Whole design: comparisons and sessions", "sucrose  (3 subjects)", "extinction  (3 subjects)"])
        page = tab.stack.currentWidget()
        self.assertEqual([page.combo_kind.itemText(i) for i in range(page.combo_kind.count())], ["Comparison", "Traces compared", "Across sessions"])
        self.assertEqual([p.key for p in page.plots if p.marker == "big"],
                         ["comparison_big_auc", "comparison_big_peak", "compare_traces_big_S0", "compare_traces_big_S1", "compare_traces_big_S2",
                          "compare_traces_big_All animals", "sessions_big_auc", "sessions_big_peak"])
        self.assertEqual([folder for folder, _results, _plots in dialog.figure_sets()], ["", "sucrose", "extinction"])

    def test_the_boxes_pick_one_plot_and_keep_the_choice_from_one_kind_of_figure_to_the_next(self):
        _results, dialog = self.window_for(compared_sessions_spec(), 12)
        page = dialog.figures_tab.stack.currentWidget()
        self.assertEqual((box_items(page, "marker"), box_items(page, "measure"), box_items(page, "label")), (["big", "small"], ["AUC", "Peak amplitude"], None))
        self.assertEqual(page.current.key, "comparison_big_auc")
        choose(page, "measure", "Peak amplitude")
        self.assertEqual(page.current.key, "comparison_big_peak")
        self.assertEqual(len(panel_titles(page.figures["comparison_big_peak"])), 1)
        self.assertIs(page.stack.currentWidget(), page.canvases["comparison_big_peak"])
        self.assertIs(page.canvases["comparison_big_peak"].figure, page.figures["comparison_big_peak"])            # (so Export Plot exports what is shown)
        choose_kind(page, "Traces compared")
        self.assertEqual((box_items(page, "measure"), box_items(page, "label")), (None, ["S0", "S1", "S2", "All animals"]))
        choose(page, "label", "S1")
        choose(page, "marker", "small")
        self.assertEqual(page.current.key, "compare_traces_small_S1")                    # (the animal stays when the marker changes)
        choose_kind(page, "Across sessions")
        self.assertEqual(page.current.key, "sessions_small_peak")                        # (and the marker and measure from kind to kind)
        self.assertIsNone(box_items(page, "label"))
        choose_kind(page, "Comparison")
        self.assertEqual(page.current.key, "comparison_small_peak")

    def test_sessions_without_factors_are_followed_among_the_other_figures(self):
        subjects = [{"subject": f"S{i // 2}", "folder": f"f{i}", "session": i % 2 + 1} for i in range(6)]
        _results, dialog = self.window_for(GroupSpec(group_name="G", subjects=subjects, markers=["big", "small"], metrics=["auc"], smooth_seconds=0.5), 6)
        page = dialog.figures_tab
        keys = [plot.key for plot in page.plots]
        self.assertEqual(keys[0], "traces_big")
        self.assertEqual(keys[-2:], ["sessions_big_auc", "sessions_small_auc"])
        self.assertEqual((box_items(page, "marker"), box_items(page, "measure")), (["big", "small"], None))
        choose_kind(page, "Across sessions")
        self.assertEqual(box_items(page, "measure"), ["AUC"])

    def test_animals_of_different_regions_are_set_apart_and_not_put_together(self):
        subjects = [{"subject": animal, "folder": f"f{4 * a + 2 * c + k}", "factors": {"condition": level, "region": region}, "session": k + 1}
                    for a, (animal, region) in enumerate((("A", "mPFC"), ("B", "NaC")))
                    for c, level in enumerate(("sucrose", "extinction")) for k in range(2)]
        group_spec = GroupSpec(group_name="G", subjects=subjects, markers=["big"], metrics=["auc"], smooth_seconds=0.5, compare="condition")
        results = pl.run_group_analysis(group_spec, load=simulated_loader(8))
        figure = figures.build_comparison_figure(results, "big", "auc")
        self.assertEqual([t.get_text() for t in figure.axes[0].get_xticklabels()], ["A\nmPFC", "B\nNaC"])
        self.assertNotIn("Across animals", figure.get_supxlabel())
        plots = figures.design_plots(results)
        for kind, titles in (("compare_traces", ["A, mPFC", "B, NaC"]), ("sessions", ["AUC, mPFC", "AUC, NaC"])):
            drawn = [figures.build_plot(results, plot) for plot in plots if plot.kind == kind]
            self.assertEqual([panel_titles(f) for f in drawn], [[t] for t in titles], kind)             # an image for each region
        lines = [figures.build_plot(results, plot).legends[0] for plot in plots if plot.kind == "sessions"]
        self.assertEqual([[t.get_text() for t in legend.get_texts()] for legend in lines], [["A, sucrose", "A, extinction"], ["B, sucrose", "B, extinction"]])

    def test_a_run_saves_them_in_the_groups_folder_with_the_numbers_behind_them(self):
        gui_run.start_group_run(self.ctx, designed_spec("condition"), self.out)
        self.assertEqual(self.errors, [])
        (results, _), = self.shown
        saved = os.listdir(self.out)
        for name in ("figure_comparison_big_auc.png", "figure_comparison_big_peak.pdf", "figure_compare_traces_small_All animals.png", "matrix_animals_by_time.csv"):
            self.assertIn(name, saved)
        drawn = pd.read_csv(os.path.join(self.out, "figure_comparison_big_auc_data.csv"), encoding="utf-8-sig", comment="#")
        means = results.session_means
        means = means[(means["marker"] == "big") & (means["measure"] == "auc")]
        for animal in ("S0", "S1", "S2"):                                          # the dots of an animal are its sessions
            dots = drawn[(drawn["kind"] == "points") & (drawn["x_tick"] == animal)]
            np.testing.assert_allclose(np.sort(dots["y"]), np.sort(means.loc[means["subject"] == animal, "mean"]), rtol=1e-6)
        self.shown.clear()
        with mock.patch.object(open_results, "show_error", lambda ctx, msg, *a, **k: self.fail(msg)):
            open_results.open_results(self.ctx, self.out)
        (opened, _), = self.shown
        keys = [plot.key for plot in figures.design_plots(opened)]
        self.assertEqual(keys, [plot.key for plot in figures.design_plots(results)])
        self.assertEqual([k for k in keys if "big" in k], ["comparison_big_auc", "comparison_big_peak", "compare_traces_big_S0", "compare_traces_big_S1",
                                                           "compare_traces_big_S2", "compare_traces_big_All animals"])


class TestCustomizeIsAPopup(GroupCase):
    """How the measures figures are drawn is chosen in a modal, applied with its Apply button."""

    def measures_page(self):
        results = pl.run_group_analysis(GroupSpec(group_name="G", subjects=[{"subject": f"S{i}", "folder": f"f{i}"} for i in range(6)],
                                                  markers=["big", "small"], metrics=["auc", "peak"], smooth_seconds=0.5), load=simulated_loader())
        dialog = results_dialog.GroupResultsDialog(self.ctx.win, self.ctx, results, self.out)
        self.addCleanup(dialog.deleteLater)
        return dialog.figures_tab

    def customize(self, page, choose, applied=True):
        """Opens Customize…, lets `choose` set the boxes, and applies or cancels."""
        def exec_(popup):
            self.assertTrue(popup.parent() is page)
            choose(popup)
            (popup.btn_apply.click() if applied else popup.reject())
            return popup.result()

        with mock.patch.object(results_dialog._CustomizeDialog, "exec", exec_):
            page.btn_customize.click()

    def test_the_button_is_there_for_the_measures_figures_only(self):
        page = self.measures_page()
        for plot in page.plots:
            page.show_plot(plot)
            self.assertEqual(page.btn_customize.isHidden(), plot.kind != "measures", plot.key)
            self.assertEqual(box_items(page, "measure") is None, plot.measure is None, plot.key)

    def test_what_is_chosen_is_drawn_on_apply_and_not_before(self):
        page = self.measures_page()
        page.show_key("measures_auc")
        other = page.figures["measures_auc"]
        page.show_key("measures_peak")
        shown = page.figures["measures_peak"]

        def pool(popup):
            popup.chk_box.setChecked(True)
            for row in range(popup.table_labels.rowCount()):
                popup.table_labels.item(row, 1).setText("both")
            self.assertIs(page.figures["measures_peak"], shown)                # (nothing is drawn while the boxes are being set)

        self.customize(page, pool, applied=False)
        self.assertIs(page.figures["measures_peak"], shown)
        self.assertFalse(page.measure_options.show_box)
        self.customize(page, pool)
        redrawn = page.figures["measures_peak"]
        self.assertIsNot(redrawn, shown)
        self.assertEqual(page.current.key, "measures_peak")                    # (the measure picked above the figure stays)
        self.assertIs(page.stack.currentWidget(), page.canvases["measures_peak"])
        self.assertEqual([t.get_text() for t in redrawn.axes[0].get_xticklabels()], ["both"])
        page.show_key("measures_auc")                                          # (it holds for every measure's figure)
        self.assertIsNot(page.figures["measures_auc"], other)
        self.assertEqual([t.get_text() for t in page.figures["measures_auc"].axes[0].get_xticklabels()], ["both"])

        def check(popup):
            self.assertTrue(popup.chk_box.isChecked())                          # (it opens with what is drawn)
            self.assertEqual(popup.table_labels.item(0, 1).text(), "both")
            popup.btn_reset.click()

        self.customize(page, check)
        self.assertFalse(page.measure_options.show_box)
        self.assertEqual([t.get_text() for t in page.figures["measures_auc"].axes[0].get_xticklabels()], ["big", "small"])


class TestADesignedRun(GroupCase):
    def run_it(self, compare=None):
        gui_run.start_group_run(self.ctx, designed_spec(compare), self.out)
        self.assertEqual(self.errors, [])
        (results, _), = self.shown
        return results

    def test_each_cell_has_its_figures_in_a_folder_of_its_own(self):
        results = self.run_it()
        self.assertEqual(list(results.cells), ["sucrose", "extinction"])
        for cell in results.cells:
            saved = os.listdir(os.path.join(self.out, cell))
            self.assertIn("figure_traces_big.png", saved)
            self.assertIn("figure_measures_auc.pdf", saved)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "design.csv")))
        self.assertFalse(os.path.exists(os.path.join(self.out, "figure_traces_big.png")))           # nothing pools the cells
        self.assertTrue(any(f.endswith(os.path.join("sucrose", "figure_traces_big.png")) for f in results.files))

    def test_the_results_window_shows_one_cell_at_a_time(self):
        from physicsanalysis_qt.analysis.group.results_dialog import GroupResultsDialog
        made = []
        shown = GroupResultsDialog.exec

        def keep(dialog):
            made.append(dialog)
            return shown(dialog)

        with mock.patch.object(GroupResultsDialog, "exec", keep):
            self.run_it()
        tab = made[0].figures_tab
        self.assertEqual([tab.combo_cell.itemText(i) for i in range(tab.combo_cell.count())], ["sucrose  (3 subjects)", "extinction  (3 subjects)"])
        tab.combo_cell.setCurrentIndex(1)
        self.assertEqual(tab.stack.currentIndex(), 1)
        sets = made[0].figure_sets()
        self.assertEqual([folder for folder, _results, _plots in sets], ["sucrose", "extinction"])
        self.assertEqual([plot.key for plot in sets[0][2]], [plot.key for plot in sets[1][2]])

    def test_a_compared_factor_is_in_the_report_and_comes_back_with_the_folder(self):
        from PyQt6.QtWidgets import QLabel, QPlainTextEdit
        from physicsanalysis_qt.analysis.group.results_dialog import GroupResultsDialog
        made = []
        shown = GroupResultsDialog.exec

        def keep(dialog):
            made.append(dialog)
            return shown(dialog)

        with mock.patch.object(GroupResultsDialog, "exec", keep):
            ran = self.run_it("condition")
        self.assertEqual(len(ran.comparisons_across), 2 * 2)                                        # two markers, two measures
        self.assertEqual(list(ran.comparisons_across["n_subjects"].unique()), [3])
        said = " ".join(label.text() for label in made[0].findChildren(QLabel))
        self.assertIn("The levels of condition are compared in the report", said)
        report = " ".join(box.toPlainText() for box in made[0].findChildren(QPlainTextEdit))
        self.assertIn("COMPARISONS: condition (sucrose / extinction)", report)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "comparisons_across_animals.csv")))
        self.shown.clear()
        with mock.patch.object(open_results, "show_error", lambda ctx, msg, *a, **k: self.fail(msg)):
            open_results.open_results(self.ctx, self.out)
        (opened, _), = self.shown
        self.assertEqual(pl.group_report_text(opened), pl.group_report_text(ran))

    def test_it_opens_again_from_its_folder_with_the_same_numbers(self):
        ran = self.run_it()
        self.shown.clear()
        errors = []
        with mock.patch.object(open_results, "show_error", lambda ctx, msg, *a, **k: errors.append(msg)):
            open_results.open_results(self.ctx, self.out)
        self.assertEqual(errors, [])
        (opened, _), = self.shown
        self.assertEqual(list(opened.cells), list(ran.cells))
        self.assertEqual(pl.group_report_text(opened), pl.group_report_text(ran))
        np.testing.assert_allclose(opened.subject_means["mean"].to_numpy(), ran.subject_means["mean"].to_numpy(), rtol=0, atol=0)


if __name__ == "__main__":
    unittest.main()
