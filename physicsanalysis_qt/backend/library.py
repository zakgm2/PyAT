"""
backend/library.py
------------------
The real implementation of backend/ports.py: it answers each of the app's questions with PyATCLI. This is the module that knows what the
analysis code is called and where things are in it — when the library renames or moves something, this is the file to change, and a window
never notices. (backend/engine_client.py and recordings.py also touch the library, for the engine's own pipes and arrays; they are the other
half of the same boundary.)

Where the library's own type is the right thing to hand back (the group settings, which carry the rules for what is valid), it is handed back
as the port's type: the app uses it through that interface and never by its library name.
"""

import dataclasses

import PyATCLI as pl
from PyATCLI import outputs as _outputs
from PyATCLI import viewplan as _viewplan
from PyATCLI.analysis import group as _group
from PyATCLI.analysis.group import figure_stats as _figure_stats
from PyATCLI.analysis.group import rebuild as _rebuild
from PyATCLI.analysis.group import report as _report


class _Saved:
    highlight_colors = pl.saved_state.HIGHLIGHT_COLORS
    highlight_alpha = pl.saved_state.HIGHLIGHT_ALPHA
    default_text_font_size = pl.saved_state.DEFAULT_TEXT_FONT_SIZE

    def default_marker(self):
        return dict(pl.saved_state.DEFAULT_MARKER)

    def new_marker(self, time, label=None, color=None, fontsize=None):
        return pl.saved_state.new_marker(time, label, color, fontsize)

    def new_highlight(self, start, end, color="Yellow"):
        return pl.saved_state.new_highlight(start, end, color)

    def new_text_annotation(self, x, y, text, fontsize=None):
        if fontsize is None:
            return pl.saved_state.new_text_annotation(x, y, text)
        return pl.saved_state.new_text_annotation(x, y, text, fontsize)


class _Recording:
    splice_cut_out = pl.MODE_CUT_OUT
    splice_keep_inside = pl.MODE_KEEP_INSIDE

    def normalized_signal(self, cache):
        return pl.normalized_signal(cache)

    def current_signal_labels(self, cache):
        return pl.current_signal_labels(cache)

    def apply_signal_labels(self, cache, labels):
        pl.apply_signal_labels(cache, labels)

    def marker_sidecar_path(self, source_path):
        return pl.marker_sidecar_path(source_path)

    def name_problem(self, final_labels):
        return pl.recording.name_problem(final_labels)

    def plan_signal_renames(self, cache, renames):
        return pl.recording.plan_signal_renames(cache, renames)

    def trim_range(self, x, first, last):
        return pl.trim_range(x, first, last)

    def spliced_time(self, t, splices):
        return pl.spliced_time(t, splices)

    def recorded_time(self, t, splices):
        return pl.recorded_time(t, splices)

    def describe_duration(self, seconds):
        return pl.describe_duration(seconds)


class _Markers:
    def store_display_name(self, store_id, store_labels):
        return pl.store_display_name(store_id, store_labels)

    def marker_display_label(self, marker, store_labels):
        return pl.marker_display_label(marker, store_labels)

    def pool_events(self, groups, names):
        return pl.pool_events(groups, names)

    def pooled_event_name(self, names):
        return pl.pooled_event_name(names)

    def debounce_events(self, times, min_interval):
        return pl.debounce_events(times, min_interval)

    def group_by_name(self, cache, store_labels=None):
        return pl.group_markers_by_name(cache, store_labels)


class _Models:
    def curve_fit_model_names(self):
        return list(pl.CURVE_FIT_MODELS)


class _Group:
    settings_filename = pl.GROUP_SETTINGS_FILENAME
    metrics = _group.METRICS
    metric_labels = _group.METRIC_LABELS
    signals = _group.SIGNALS
    peak_directions = _group.PEAK_DIRECTIONS
    corrections = _group.CORRECTIONS
    correction_labels = _group.CORRECTION_LABELS
    all_stratum = _group.ALL_STRATUM
    all_animals = _group.ALL_ANIMALS

    def new_settings(self, **fields):
        if fields.get("pipeline"):
            return _group.GroupSpec.from_pipeline(fields.pop("pipeline"), **fields)
        return _group.GroupSpec(**fields)

    def default_subject_names(self, folders, base_path):
        return pl.default_subject_names(folders, base_path)

    def marker_index(self, scans):
        return pl.marker_index(scans)

    def design_summary(self, scans, markers, pre, post):
        return pl.design_summary(scans, markers, pre, post)

    def factor_names(self, entries):
        return pl.factor_names(entries)

    def factor_levels(self, entries):
        return pl.factor_levels(entries)

    def is_designed(self, entries):
        return pl.is_designed(entries)

    def design_problems(self, entries):
        return pl.design_problems(entries)

    def assign_sessions(self, entries, start_times=None):
        return pl.assign_sessions(entries, start_times)

    def recording_labels(self, entries):
        return pl.recording_labels(entries)

    def read_design(self, path):
        return pl.read_design(path)

    def write_design(self, path, entries):
        return pl.write_design(path, entries)

    def match_design(self, entries, folders):
        return pl.match_design(entries, folders)

    def comparison_plan(self, entries, compare):
        return pl.comparison_plan(entries, compare)

    def report_text(self, results):
        return pl.group_report_text(results)

    def comparison_points(self, results):
        return pl.comparison_points(results)

    def results_from_tables(self, tables, parameters=None, notes=None, software=None):
        return _rebuild.results_from_tables(tables, parameters, notes=notes, software=software)

    def measure_units(self, measure, signal):
        return _report.measure_units(measure, signal)

    def pooled_subject_values(self, means, measure, groups):
        return _figure_stats.pooled_subject_values(means, measure, groups)

    def summary_stats(self, values):
        return _figure_stats.summary_stats(values)

    def normal_qq(self, values):
        return _figure_stats.normal_qq(values)

    def significance_stars(self, p):
        return _figure_stats.significance_stars(p)


class _View:
    def view_traces(self, cache, *, signals=None, active=None):
        return _viewplan.view_traces(cache, signals=signals, active=active)

    def plan_view(self, cache, **options):
        return _viewplan.plan_view(cache, **options)

    def padded_xlim(self, x):
        return _viewplan.padded_xlim(x)


class _Stats:
    def auc_from_trace(self, x, y):
        return pl.compute_auc_from_trace(x, y)

    def auc_matrix(self, time_axis, trial_matrix):
        return pl.compute_auc_matrix(time_axis, trial_matrix)

    def group_stats(self, trial_matrix):
        return pl.compute_group_stats(trial_matrix)

    def peri_event_from_trace(self, rel_x, y, post, bin_width=1.0):
        return pl.compute_peri_event_from_trace(rel_x, y, post, bin_width)

    def peri_event_matrix(self, time_axis, trial_matrix, post, bin_width=1.0):
        return pl.compute_peri_event_matrix(time_axis, trial_matrix, post, bin_width)

    def bin_ranges(self, edges):
        return pl.bin_ranges(edges)

    def check_event_baseline(self, start, end, pre, post):
        return pl.check_event_baseline(start, end, pre, post)

    def event_baseline(self, options, pre, post):
        return pl.zscore_baseline_window(options, pre, post)

    def uses_region(self, options):
        return pl.uses_region(options or {})

    def region_problem(self, options, splices, x, y):
        try:
            pl.region_reference(x, y, pl.zscore_options({"pipeline": dict(options or {}), "applied_splices": list(splices or [])}))
        except pl.NoBaselineRegion as e:
            return str(e)
        return None

    def time_test_defaults(self):
        return dataclasses.asdict(pl.TimeTests())

    def time_test_problems(self, settings, alpha=0.05):
        try:
            wrong = pl.TimeTests.from_dict(settings).problems()
        except (TypeError, ValueError) as e:
            wrong = [f"{e}."]
        return wrong + ([] if 0 < alpha < 1 else ["The significance level must be between 0 and 1."])

    def event_time_tests(self, time_axis, trial_matrix, pre, settings, alpha=0.05, cache=None):
        return pl.event_time_tests(time_axis, trial_matrix, pre, settings, alpha, (cache or {}).get("pipeline"))

    def find_fft_peaks(self, freqs, power, n_peaks=3):
        return pl.find_fft_peaks(freqs, power, n_peaks=n_peaks)

    def bin_for_heatmap(self, z_seg, num_bins=300):
        return pl.bin_for_heatmap(z_seg, num_bins)


class _Outputs:
    source_marker_filename = _outputs.SOURCE_MARKER_FILENAME

    def group_dir(self, output_folder, group_name):
        return _outputs.group_dir(output_folder, group_name)

    def recording_dir(self, output_folder, recording_type, recording_source):
        return _outputs.recording_dir(output_folder, recording_type, recording_source)

    def safe_folder_name(self, name):
        return _outputs.safe_folder_name(name)

    def unique_path(self, path):
        return _outputs.unique_path(path)


class _Pipeline:
    def describe(self):
        return pl.describe_pipeline()

    def problem(self, values):
        try:
            pl.PipelineOptions(dict(values))
        except ValueError as e:
            return str(e)
        return None


class PyATCLIBackend:
    """backend/ports.Backend, answered by PyATCLI."""

    def __init__(self):
        self.saved = _Saved()
        self.recording = _Recording()
        self.markers = _Markers()
        self.models = _Models()
        self.group = _Group()
        self.view = _View()
        self.stats = _Stats()
        self.outputs = _Outputs()
        self.pipeline = _Pipeline()

    def software_versions(self, app):
        return pl.software_versions(dict(app))
