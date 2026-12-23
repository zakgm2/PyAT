"""figures/group.py: the figures of a group analysis — each marker's mean trace and heatmap, each measure, each model's diagnostics, one plot to an image — drawn from the
results in memory or from the results rebuilt from a run's tables (api.group.results_from_tables), so a group analysis run in another session is
drawn with the code the window draws it with."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd
from matplotlib.collections import PathCollection

from PyATCLI import analyses as A
from PyATCLI.analysis.group import run as group_run
from PyATCLI.analysis.group.rebuild import results_from_tables

from physicsanalysis_qt import figures
from physicsanalysis_qt.figures import group as G

from tests.figure_fixtures import simulated_loader, simulated_spec


def png(fig):
    out = io.BytesIO()
    fig.savefig(out, format="png", dpi=100)
    return out.getvalue()


class GroupCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pyat-groupfig-")
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        load, _ = simulated_loader()
        runner = lambda spec, out_dir=None, progress=None: group_run.run_group_analysis(spec, out_dir=out_dir, progress=progress, load=load)
        with mock.patch.object(A, "run_group_analysis", side_effect=runner):
            self.result, self.raw = A.run_group_from_spec(simulated_spec())
        self.tables, self.parameters = self.result.tables, self.result.parameters


EVERY = ["traces_big", "traces_small", "heatmap_big", "heatmap_small", "measures_auc", "measures_peak", "diagnostics_auc", "diagnostics_peak"]


class TestTheFigures(GroupCase):
    def test_the_figures_there_are(self):
        results = results_from_tables(self.tables, self.parameters)
        self.assertEqual(G.group_figure_names(results), EVERY)
        self.assertEqual(list(G.build_all_figures(results)), EVERY)

    def test_each_is_one_plot(self):
        built = G.build_all_figures(results_from_tables(self.tables, self.parameters))
        for name, fig in built.items():
            with self.subTest(name=name):
                plots = [ax for ax in fig.axes if ax.get_label() != "<colorbar>"]
                self.assertEqual(len(plots), 2 if name.startswith("diagnostics") else 1)       # (the residuals of a model and their Q-Q plot go together)

    def test_a_figure_rebuilt_from_the_tables_is_the_one_built_from_the_results_in_memory(self):
        every = G.build_all_figures(self.raw)                                                # what the app draws, from the run itself
        for name in G.group_figure_names(self.raw):
            with self.subTest(name=name):
                self.assertEqual(png(G.figure_from_tables(self.tables, self.parameters, which=name)), png(every[name]))

    def test_the_default_is_the_first_markers_mean_trace(self):
        self.assertEqual(png(G.figure_from_tables(self.tables, self.parameters)), png(G.figure_from_tables(self.tables, self.parameters, which="traces_big")))

    def test_an_unknown_figure_names_the_known_ones(self):
        with self.assertRaisesRegex(ValueError, "No figure 'bars'.*" + ", ".join(EVERY)):
            G.figure_from_tables(self.tables, self.parameters, which="bars")
        with self.assertRaisesRegex(ValueError, "No figure 'heatmap_nobody'"):
            G.figure_from_tables(self.tables, self.parameters, which="heatmap_nobody")

    def test_with_no_model_fitted_there_are_no_diagnostics(self):
        tables = {k: v for k, v in self.tables.items() if k not in ("models", "diagnostics")}
        results = results_from_tables(tables, self.parameters)
        self.assertFalse([name for name in G.group_figure_names(results) if name.startswith("diagnostics")])
        self.assertIsNone(G.build_diagnostics_figure(results, "auc"))
        with self.assertRaisesRegex(figures.NothingToPlot, "no model diagnostics"):
            G.figure_from_tables(tables, self.parameters, which="diagnostics_auc")

    def test_a_marker_nobody_has_data_for_has_no_trace_and_no_heatmap(self):
        traces = self.tables["mean_traces"]
        tables = {**self.tables, "mean_traces": traces[traces["marker"] != "small"]}
        names = G.group_figure_names(results_from_tables(tables, self.parameters))
        self.assertTrue({"traces_big", "heatmap_big"} <= set(names))
        self.assertFalse({"traces_small", "heatmap_small"} & set(names))

    def test_with_no_traces_the_trace_figure_says_so(self):
        tables = {k: v for k, v in self.tables.items() if k != "mean_traces"}
        fig = G.figure_from_tables(tables, self.parameters)
        self.assertEqual([t.get_text() for t in fig.axes[0].texts], ["No trials to trace."])

    def test_the_markers_mean_traces_share_a_y_axis_so_they_compare(self):
        results = results_from_tables(self.tables, self.parameters)
        self.assertEqual(G.build_trace_figure(results, "big").axes[0].get_ylim(), G.build_trace_figure(results, "small").axes[0].get_ylim())

    def test_under_a_region_baseline_no_window_before_the_events_is_shaded(self):
        results = results_from_tables(self.tables, self.parameters)
        shaded = lambda: [t.get_text() for t in G.build_trace_figure(results, "big").axes[0].get_legend().get_texts()]
        self.assertIn("baseline", shaded())
        results.spec.pipeline = {**results.spec.pipeline, "zscore.reference": "recording_region"}
        self.assertTrue(results.spec.region_baseline)
        self.assertNotIn("baseline", shaded())
        self.assertIn("response", shaded())

    def test_the_title_is_set_the_way_each_figure_holds_it(self):
        results = results_from_tables(self.tables, self.parameters)
        traces, diagnostics = G.build_trace_figure(results), G.build_diagnostics_figure(results, "auc")
        self.assertEqual(G.figure_title_text(traces), "G: big, mean response")                              # an axes' title
        self.assertEqual(G.figure_title_text(diagnostics), "G: AUC, model diagnostics (trial-level)")        # a figure's
        G.set_figure_title_text(traces, "Figure 4")
        G.set_figure_title_text(diagnostics, "Figure 5")
        self.assertEqual((traces.axes[0].get_title(), diagnostics._suptitle.get_text()), ("Figure 4", "Figure 5"))


class TestTheMeasures(GroupCase):
    def results(self):
        return results_from_tables(self.tables, self.parameters)

    def test_a_measure_is_an_image_of_its_own(self):
        fig = G.build_measures_figure(self.results(), "peak")
        self.assertEqual([ax.get_title() for ax in fig.axes], ["G: Peak amplitude"])

    def test_the_subject_dots_can_be_left_out(self):
        fig = G.build_measures_figure(self.results(), "auc", G.MeasuresDisplayOptions(show_samples=False))
        for ax in fig.axes:
            self.assertEqual([c for c in ax.collections if isinstance(c, PathCollection)], [])
        self.assertEqual(len(fig.axes[0].patches), 2)

    def test_markers_given_the_same_label_share_one_bar_and_no_comparison(self):
        options = G.MeasuresDisplayOptions(marker_labels={"big": "Both", "small": "Both"})
        fig = G.build_measures_figure(self.results(), "auc", options)
        for ax in fig.axes:
            self.assertEqual(len(ax.patches), 1)
            self.assertEqual([t.get_text() for t in ax.get_xticklabels()], ["Both"])
            self.assertEqual(len(ax.texts), 0)                                               # the model never saw this grouping: no p-value

    def test_a_marker_can_be_given_a_name_of_its_own(self):
        fig = G.build_measures_figure(self.results(), "auc", G.MeasuresDisplayOptions(marker_labels={"big": "Large"}))
        self.assertEqual([t.get_text() for t in fig.axes[0].get_xticklabels()], ["Large", "small"])

    def test_the_bars_are_named_under_the_axis_and_a_legend_only_if_asked_for(self):
        results = self.results()
        fig = G.build_measures_figure(results, "auc")
        self.assertEqual((fig.legends, fig.axes[0].get_legend()), ([], None))
        beside = G.build_measures_figure(results, "auc", G.MeasuresDisplayOptions(legend_visible=True))
        self.assertEqual([t.get_text() for t in beside.legends[0].get_texts()], ["big", "small"])
        inside = G.build_measures_figure(results, "auc", G.MeasuresDisplayOptions(legend_visible=True, legend_position="lower left"))
        self.assertEqual(([t.get_text() for t in inside.axes[0].get_legend().get_texts()], inside.legends), (["big", "small"], []))

    def test_the_bars_are_drawn_in_grey_shades_the_dots_in_colour(self):
        fig = G.build_measures_figure(self.results(), "auc")
        faces = [tuple(np.round(p.get_facecolor()[:3], 2)) for p in fig.axes[0].patches]
        self.assertTrue(all(r == g == b for r, g, b in faces), faces)


class TestSavingTheFigures(GroupCase):
    def test_each_figure_is_saved_as_png_and_pdf_with_the_data_behind_it(self):
        results = results_from_tables(self.tables, self.parameters)
        figs = {"traces_big": G.build_trace_figure(results), "measures_auc": G.build_measures_figure(results, "auc")}
        out = os.path.join(self.tmp, "figs")
        paths = G.save_figures(figs, out, software="Test 1.0")
        names = sorted(os.path.basename(p) for p in paths)
        self.assertEqual(names, ["figure_measures_auc.pdf", "figure_measures_auc.png", "figure_measures_auc_data.csv",
                                 "figure_traces_big.pdf", "figure_traces_big.png", "figure_traces_big_data.csv"])
        self.assertEqual(Path(out, "figure_traces_big.pdf").read_bytes()[:5], b"%PDF-")
        self.assertEqual(Path(out, "figure_traces_big.png").read_bytes()[:8], bytes([137, 80, 78, 71, 13, 10, 26, 10]))
        self.assertIn(b"Test 1.0", Path(out, "figure_traces_big.png").read_bytes())                  # whose figure it is, in the file
        data = pd.read_csv(Path(out, "figure_traces_big_data.csv"))
        self.assertGreater(len(data), 0)

    def test_a_marker_or_an_animal_called_anything_still_names_a_file(self):
        results = results_from_tables(self.tables, self.parameters)
        out = os.path.join(self.tmp, "figs")
        G.save_figures({"traces_L1/P: 2?": G.build_trace_figure(results)}, out)
        self.assertIn("figure_traces_L1_P_ 2_.png", os.listdir(out))


class TestEveryFigureComesWithItsData(GroupCase):
    def test_the_files_next_to_a_group_runs_figures_say_what_was_drawn(self):
        results = results_from_tables(self.tables, self.parameters)
        built = G.build_all_figures(results)
        out = os.path.join(self.tmp, "figs")
        files = G.save_figures(built, out, software="Test 1.0")
        names = {os.path.basename(p) for p in files}
        for expected in ("figure_traces_big_data.csv", "figure_measures_auc_data.csv", "figure_diagnostics_auc_data.csv",
                         "figure_heatmap_big_image_1.csv", "figure_heatmap_small_image_1.csv"):
            self.assertIn(expected, names)
        read = lambda name: pd.read_csv(os.path.join(out, name))
        traces = read("figure_traces_big_data.csv")
        self.assertEqual(sorted(traces["kind"].unique()), ["band", "line"])
        self.assertEqual(sorted(traces["series"].unique()), ["big  (n=6)", "big  (n=6) band"])
        heat = read("figure_heatmap_big_image_1.csv")
        self.assertEqual(list(heat["row"]), [f"S{i}" for i in range(6)])                   # a row per subject, by name
        measures = read("figure_measures_auc_data.csv")
        self.assertEqual(sorted(measures[measures["kind"] == "bar"]["x_tick"].unique()), ["big", "small"])
        pdf = Path(out, "figure_traces_big.pdf").read_bytes()
        self.assertIn(b"FontFile2", pdf)                                                   # the fonts are embedded as TrueType (editable), not Type 3
        self.assertNotIn(b"/Type3", pdf)
        for fig in built.values():
            fig.clf()


class TestFromTablesThatAreNotAGroup(GroupCase):
    def test_tables_that_are_not_a_group_analysis_are_no_figure(self):
        self.assertIsNone(G.figure_from_tables({"x": pd.DataFrame({"a": [1]})}))

    def test_tables_keyed_by_the_csv_they_were_written_to_draw_the_same_figure(self):
        from PyATCLI.analysis.group.report import CSV_NAMES
        by_file = {os.path.splitext(CSV_NAMES.get(name, name))[0]: table for name, table in self.tables.items()}
        self.assertEqual(png(G.figure_from_tables(by_file, self.parameters, which="measures_auc")),
                         png(G.figure_from_tables(self.tables, self.parameters, which="measures_auc")))


if __name__ == "__main__":
    unittest.main()
