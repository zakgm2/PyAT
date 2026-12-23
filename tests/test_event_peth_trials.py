"""Event PETH: it computes again by itself when the window typed changes, the left and right arrows show one trial at a time in the Trials view,
and Combine… averages differently named events together."""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from numpy.testing import assert_allclose
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton

import PyATCLI as pl

from physicsanalysis_qt.analysis import event_peth

from tests.test_baseline_options_gui import QUIET, OpenPeth, answering
from tests.test_draw_exported_csv import QUIET_TOAST
from tests.test_gui_reproduces import GuiCase, TOL

POOLED = "L1P¹ + L1P⁰"


class PethCase(OpenPeth, GuiCase):
    def quiet(self):
        return mock.patch(QUIET, return_value=QUIET_TOAST)

    def shown(self, dlg):
        """The labels of the traces under the heatmap."""
        return [line.get_label() for line in dlg.ax_line.lines if not str(line.get_label()).startswith("_")]


class TestItComputesByItself(PethCase):
    def test_a_changed_window_computes_again_keeping_what_was_unchecked(self):
        dlg = self.open_peth()
        self.assertEqual([b.text() for b in dlg.findChildren(QPushButton) if b.text() == "Recalculate"], [])
        dlg.trial_list.item(2).setCheckState(Qt.CheckState.Unchecked)
        dlg.e_post.setText("5")
        dlg.e_post.editingFinished.emit()                                                # Enter, or leaving the field
        with self.quiet():
            dlg.auto.flush()
        self.assertEqual((dlg.post, tuple(dlg.ax_line.get_xlim())), (5.0, (-3.0, 5.0)))
        self.assertEqual(dlg.trial_list.item(2).checkState(), Qt.CheckState.Unchecked)
        with mock.patch.object(event_peth, "run_engine") as asked:
            dlg.e_post.editingFinished.emit()                                            # left as it was
            dlg.auto.flush()
        asked.assert_not_called()

    def test_enter_in_a_field_presses_no_button(self):
        dlg = self.open_peth()
        self.assertEqual([b.text() for b in dlg.findChildren(QPushButton) if b.autoDefault() or b.isDefault()], [])


class TestOneTrialAtATime(PethCase):
    def open_trials(self):
        dlg = self.open_peth()
        dlg.show()
        dlg.activateWindow()
        QApplication.processEvents()
        dlg._view_buttons["trials"].click()
        QApplication.processEvents()
        return dlg

    def press(self, dlg, key):
        QTest.keyClick(QApplication.focusWidget() or dlg.canvas, key)
        QApplication.processEvents()

    def test_the_arrows_step_through_the_trials_and_back_to_all_of_them(self):
        dlg = self.open_trials()
        n = dlg.trial_list.count()
        self.assertEqual(self.shown(dlg), [f"Trial {i}" for i in range(1, n + 1)])
        self.assertIn("← →", dlg.lbl_group.text())
        self.press(dlg, Qt.Key.Key_Right)
        self.assertEqual(self.shown(dlg), ["Mean of checked trials", "Trial 1"])
        self.assertTrue(dlg.lbl_group.text().startswith(f"Trial 1 of {n} — "), dlg.lbl_group.text())
        self.assertEqual((len(dlg.ax_heat.patches), dlg.trial_list.currentRow()), (1, 0))     # its row boxed in the heatmap, and in the list
        assert_allclose(dlg.ax_line.lines[1].get_ydata(), dlg.peth_result["trial_matrix"][0])
        self.press(dlg, Qt.Key.Key_Right)
        self.assertEqual(self.shown(dlg)[-1], "Trial 2")
        self.press(dlg, Qt.Key.Key_Left)
        self.press(dlg, Qt.Key.Key_Left)
        self.assertEqual(len(self.shown(dlg)), n)                                             # before the first: all of them
        self.press(dlg, Qt.Key.Key_Left)
        self.assertEqual(self.shown(dlg)[-1], f"Trial {n}")
        self.assertEqual(dlg._view_buttons["trials"].isChecked(), True)                       # (the arrows did not move to another view)

    def test_a_trial_left_out_can_be_looked_at_and_the_list_picks_one(self):
        dlg = self.open_trials()
        dlg.trial_list.item(1).setCheckState(Qt.CheckState.Unchecked)
        self.press(dlg, Qt.Key.Key_Right)
        self.press(dlg, Qt.Key.Key_Right)
        self.assertEqual(self.shown(dlg)[-1], "Trial 2")
        self.assertIn("left out of the average", dlg.lbl_group.text())
        dlg.trial_list.setCurrentRow(3)
        self.assertEqual(self.shown(dlg)[-1], "Trial 4")

    def test_another_view_leaves_the_arrows_alone(self):
        dlg = self.open_trials()
        self.press(dlg, Qt.Key.Key_Right)
        dlg._view_buttons["auc"].click()
        self.assertIsNone(dlg.one_trial)
        self.assertFalse(any(arrow.isEnabled() for arrow in dlg.arrows))


class TestEventsAveragedTogether(PethCase):
    def combine(self, dlg, *names):
        def tick(window):
            for i in range(window.list.count()):
                item = window.list.item(i)
                item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole) in names else Qt.CheckState.Unchecked)
            window.accept()

        patcher, _ = answering(event_peth._CombineEventsDialog, tick)
        with patcher, self.quiet():
            dlg.btn_combine.click()

    def test_their_occurrences_are_the_trials_of_one_event(self):
        dlg = self.open_peth()
        self.combine(dlg, "L1P¹", "L1P⁰")
        self.assertEqual(dlg.event_name, POOLED)
        self.assertEqual(dlg.combo_event.currentData(), POOLED)
        pooled = sorted(float(t) for name in ("L1P¹", "L1P⁰") for t in dlg.base_groups[name])
        self.assertEqual(dlg.groups[POOLED], pooled)
        self.assertEqual(dlg.trial_list.count(), len(pooled))
        self.assertTrue(dlg.trial_list.item(0).text().endswith(" · L1P¹"), dlg.trial_list.item(0).text())      # which event each trial was
        self.assertNotIn(POOLED, dlg.base_groups)                                             # (the recording's events are as they were)
        params = dlg._provenance()["parameters"]
        self.assertEqual((params["events"], params["event_times"]), (["L1P¹", "L1P⁰"], pooled))
        replayed = pl.run_analysis("event_peth", self.ctx.cache, params).tables["zscore"]["z_score"]
        assert_allclose(dlg.last_mean_trace, replayed.to_numpy(), rtol=TOL, atol=TOL)

    def test_combined_again_it_is_the_same_entry_and_compare_gets_the_events_in_it(self):
        dlg = self.open_peth()
        self.combine(dlg, "L1P¹", "L1P⁰")
        entries = dlg.combo_event.count()
        self.combine(dlg, "L1P¹", "L1P⁰")
        self.assertEqual(dlg.combo_event.count(), entries)
        with mock.patch.object(event_peth, "launch_event_compare") as compare:
            next(b for b in dlg.findChildren(QPushButton) if b.text() == "Compare events…").click()
        self.assertEqual(compare.call_args.args[1], ["L1P¹", "L1P⁰"])
        self.combine(dlg, "L1P⁰")                                                             # one alone is that event
        self.assertEqual(dlg.event_name, "L1P⁰")
        self.assertNotIn("events", dlg._provenance()["parameters"])

    def test_the_dialog_starts_with_what_is_shown_and_needs_something_ticked(self):
        dlg = self.open_peth()
        window = event_peth._CombineEventsDialog(dlg, dlg.base_groups, ["L1P¹"])
        self.assertEqual(window.values(), ["L1P¹"])
        for i in range(window.list.count()):
            window.list.item(i).setCheckState(Qt.CheckState.Unchecked)
        self.assertFalse(window.btn_ok.isEnabled())


if __name__ == "__main__":
    unittest.main()
