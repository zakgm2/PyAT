"""
backend/ports.py
----------------
What the app needs from "the analysis code", written from the app's side: these are the only things the windows know about it. Nothing here names
PyATCLI. An implementation (backend/library.py is the real one; a test can bring a fake) supplies them, and a window reaches them through
`backend.api` — it never imports the analysis library itself. A test (tests/test_backend_boundary.py) keeps it that way.

Each port is what one part of the app asks for:

    saved       how what the app edits is saved with a recording: the highlighter's colours, the text tool's default size, a new marker
    recording   a loaded recording as the windows hold it: its signals and their names (and the rules for naming them), where its markers are saved,
                the splice modes
    markers     how event markers are named and tidied
    models      the curve-fit models on offer
    group       Group Analysis: the settings the wizard fills in, the choices it offers, the checks it shows, results rebuilt from their tables
    view        what the main plot shows (its lines, range and markers, as data), which both plot engines and Export View share
    stats       the arithmetic the Event PETH window redoes when trials are ticked or unticked, and what the figures it draws are made of
    outputs     where an export lands under the Output folder
    pipeline    the choices the processing makes (the dF/F baseline, the filter, ...) as data, for the Options window to offer

Every port is a Protocol: an object with these members satisfies it, whatever it is made of. Drawing is not behind a port: the figures are the app's
own (physicsanalysis_qt/figures), made from the numbers these ports hand over.
"""

from typing import Any, Mapping, Protocol, Sequence


class GroupSettings(Protocol):
    """Everything the person decides for one group analysis, as the wizard fills it in. The rules for what is valid are the implementation's:
    problems() and window_problems() say what is wrong, in words a person can read."""

    group_name: str
    subjects: list            # [{"subject": name, "folder": path}, ...]
    markers: list
    store_labels: dict
    pre: float
    post: float
    baseline: tuple
    response: tuple
    signal: str
    smooth_seconds: float
    metrics: list
    peak_direction: str
    decay_fraction: float
    correction: str
    alpha: float
    regression_method: str
    pipeline: dict            # pipeline options every recording is processed with, {option name: value} (only those that are not their default)
    compare: str | None       # a design: the factor whose levels are compared (None: nothing is)
    time_tests: dict          # time-resolved tests of the mean traces, {setting: value} as stats.time_test_defaults names them (empty: none)

    def problems(self) -> Sequence[str]: ...
    def window_problems(self) -> Sequence[str]: ...
    def to_dict(self) -> dict: ...


class GroupPort(Protocol):
    settings_filename: str                         # the file a run's settings are saved in, beside its results
    metrics: Sequence[str]                         # the measures a trial gets, in the order they are offered
    metric_labels: Mapping[str, str]
    signals: Sequence[str]                         # what is measured ("dff", "zscore")
    peak_directions: Sequence[str]
    corrections: Sequence[str]                     # multiple-comparison corrections
    correction_labels: Mapping[str, str]
    all_stratum: str                               # what a comparison calls its one stratum when the factor compared is the only one
    all_animals: str                               # the subject of the animals put together, in a comparison's traces

    def new_settings(self, **fields: Any) -> GroupSettings:
        """Settings with every default, except what is given. new_settings() is also how a window reads a default. With `pipeline` (the pipeline options every
        recording is to be processed with) the smoothing window and the baseline start from what those options say, unless given."""

    def default_subject_names(self, folders: Sequence[str], base_path: str) -> list[str]: ...
    def marker_index(self, scans: Sequence[dict]) -> dict: ...
    def design_summary(self, scans: Sequence[dict], markers: Sequence[str], pre: float, post: float) -> dict: ...

    # The design: which animal (subject) each recording is of, under which levels of named factors (condition, region, ...), and which session.
    # An entry is {"subject", "folder"}, with "factors": {name: level} and "session" where the design has them.
    def factor_names(self, entries: Sequence[dict]) -> list[str]: ...

    def factor_levels(self, entries: Sequence[dict]) -> Mapping[str, Sequence[str]]:
        """{factor: its levels, in the order the entries name them}."""

    def is_designed(self, entries: Sequence[dict]) -> bool:
        """True with factors, or a subject recorded more than once."""

    def design_problems(self, entries: Sequence[dict]) -> list[str]:
        """Why these recordings cannot be one design, in words."""

    def assign_sessions(self, entries: Sequence[dict], start_times: Mapping | None = None) -> list[dict]:
        """Copies of the entries, each with a session number: the ones without one numbered in the order of their start times."""

    def recording_labels(self, entries: Sequence[dict]) -> list[str]:
        """A name per recording that tells it apart from the others."""

    def read_design(self, path: str) -> list[dict]:
        """The recordings a design CSV lists; ValueError in words for a file that is not one."""

    def write_design(self, path: str, entries: Sequence[dict]) -> str: ...

    def match_design(self, entries: Sequence[dict], folders: Sequence[str]) -> tuple:
        """({folder: the design's entry for it}, [entries about none of the folders])."""

    def comparison_plan(self, entries: Sequence[dict], compare: str) -> dict:
        """What comparing the levels of the factor `compare` would test: {"within": [per animal: sessions on both sides, smallest possible p], "across":
        [per stratum: animals with both, smallest possible p], "missing": [sentences]}. All empty for a factor without two levels."""
    def report_text(self, results: Any) -> str: ...

    def comparison_points(self, results: Any) -> Any:
        """For a finished analysis that compares a factor: every session mean with its stratum and level and, as level_mean, the animal's mean over its
        sessions in that level (a table: stratum, subject, level, session, marker, measure, mean, level_mean). Empty for any other group."""

    def results_from_tables(self, tables: Mapping, parameters: Any = None, notes: Any = None, software: Any = None) -> Any:
        """A finished group analysis's results rebuilt from its tables (and the settings, notes and software no table holds); None if the
        tables are not a group analysis's."""

    def measure_units(self, measure: str, signal: str) -> str:
        """The units a measure is in, as text."""

    def pooled_subject_values(self, means: Any, measure: str, groups: Mapping[str, Sequence[str]]) -> dict:
        """{label: {subject: value}} for one measure: each group of markers ({label: [marker names]}, in order) pooled into one value per subject — the
        average of whichever of the group's markers the subject has data for. `means` is the group results' per-subject, per-marker table."""

    def summary_stats(self, values: Sequence[float]) -> dict:
        """{"n", "mean", "sem", "q1", "median", "q3"} of a group's values (None where there are too few to say)."""

    def normal_qq(self, values: Sequence[float]) -> dict:
        """What a normal Q-Q plot draws: {"theoretical", "ordered", "slope", "intercept"} (the points, and the reference line through them)."""

    def significance_stars(self, p: float) -> str:
        """A p-value as stars: "***", "**", "*", "ns", or "" if it is not a number."""


class SavedPort(Protocol):
    highlight_colors: Mapping[str, str]            # the highlighter's choices: name -> colour
    highlight_alpha: float
    default_text_font_size: int

    def default_marker(self) -> dict:
        """What a marker placed now looks like until the person changes it (a fresh dict each time)."""

    def new_marker(self, time: float, label: str = None, color: str = None, fontsize: int = None) -> dict:
        """A marker as Add Marker stamps it: {"time", "label", "color", "fontsize"}, with the defaults for what is left out. ValueError if the time is not a number."""

    def new_highlight(self, start: float, end: float, color: str = "Yellow") -> dict:
        """A highlight as the Highlighter makes it: {"start", "end", "color"}, the two times put in order. `color` is one of highlight_colors' names or a hex
        colour. ValueError, in words, if the two times are the same or the colour is not one."""

    def new_text_annotation(self, x: float, y: float, text: str, fontsize: int = None) -> dict:
        """A text box as the Text tool places it: {"x", "y", "text", "fontsize"} (x in seconds, y in the plot's units). ValueError if it has no text or
        its size is not a whole number from 6 to 72."""


class RecordingPort(Protocol):
    splice_cut_out: str                            # the two ways to splice
    splice_keep_inside: str

    def normalized_signal(self, cache: dict) -> tuple:
        """(key, label, trace) of the recording's normalized (dF/F) signal."""

    def current_signal_labels(self, cache: dict) -> dict:
        """{signal key: the name it is shown under}."""

    def apply_signal_labels(self, cache: dict, labels: Mapping[str, str]) -> None:
        """Renames the recording's signals, in place."""

    def marker_sidecar_path(self, source_path: str) -> str:
        """Where the recording's markers are saved."""

    def name_problem(self, final_labels: Mapping[str, str]) -> Any:
        """Why these signal names ({signal key: name}) cannot all be used (None if they can)."""

    def plan_signal_renames(self, cache: dict, renames: Mapping[str, str]) -> dict:
        """{signal key: new name} for what would change; ValueError, with nothing changed, if two would share a name."""

    def trim_range(self, x: Any, first: float, last: float) -> tuple:
        """(start, end) of what is left of a recording with time axis `x` after `first` seconds are taken off its start and `last` off its end.
        ValueError, in words a person can read, if an amount is negative, both are zero, or nothing would be left."""

    def describe_duration(self, seconds: float) -> str:
        """A length of time for a message: "44 s", "2.5 min" (seconds up to two minutes, minutes beyond)."""

    def spliced_time(self, t: float, splices: Sequence[Mapping]) -> float:
        """Where the time `t` of the recording as recorded is on its axis after `splices` ([{"mode", "start", "end"}], applied in order)."""

    def recorded_time(self, t: float, splices: Sequence[Mapping]) -> float:
        """The time of the recording as recorded that is at `t` on its axis after `splices` (spliced_time's way back)."""


class MarkersPort(Protocol):
    def store_display_name(self, store_id: str, store_labels: Mapping[str, str]) -> str: ...
    def marker_display_label(self, marker: Mapping, store_labels: Mapping[str, str]) -> str: ...
    def group_by_name(self, cache: dict, store_labels: Mapping[str, str] = None) -> dict:
        """{marker name as listed: its times}."""

    def pool_events(self, groups: Mapping[str, Sequence[float]], names: Sequence[str]) -> dict:
        """{time: [names]} of the occurrences of those events taken together as one, in time order (an instant two share is one occurrence)."""

    def pooled_event_name(self, names: Sequence[str]) -> str:
        """What events averaged together are called."""

    def debounce_events(self, times: Sequence[float], min_interval: float) -> list[float]:
        """The times that remain once events closer together than `min_interval` are merged into the first of them."""


class ModelsPort(Protocol):
    def curve_fit_model_names(self) -> list[str]: ...


class PlannedTrace(Protocol):
    """One line of the main plot as the analysis code plans it: what it holds, not how it looks."""

    label: str
    x: Any
    y: Any
    csv_name: str
    y_full: Any
    key: Any
    role: str                                      # what the line is ("signal", "corrected", "o2hb_mean", "column", ...): the app styles it by that
    signal: Any                                    # a TDT signal's key in the recording's signals
    color: Any                                     # the colour the recording itself gives the signal, if it gives one


class ViewPlan(Protocol):
    """What the main plot shows of a recording: its lines, the range, the markers in it — the numbers of an Export View."""

    traces: Sequence[PlannedTrace]
    xlim: tuple
    ylim: Any
    x_name: str
    x: Any
    markers: list
    signals: Any
    show_grid: bool
    title: str
    x_label: str
    y_label: str
    in_view: list
    attributes: dict

    def parameters(self) -> dict: ...
    def data_table(self) -> Any: ...
    def markers_table(self) -> Any: ...
    def write_data(self, base_path: str) -> list[str]: ...


class ViewPort(Protocol):
    def view_traces(self, cache: dict, *, signals: Any = None, active: Any = None) -> tuple:
        """(planned lines, title, x label, y label) the main plot shows for a recording, before any edit of its title, labels or legend."""

    def plan_view(self, cache: dict, **options: Any) -> ViewPlan:
        """The plan of a view. The keywords: signals, active, xlim, ylim, show_grid, store_labels, attributes."""

    def padded_xlim(self, x: Any) -> tuple: ...


class StatsPort(Protocol):
    def auc_from_trace(self, x: Any, y: Any) -> Any: ...
    def auc_matrix(self, time_axis: Any, trial_matrix: Any) -> Any: ...
    def group_stats(self, trial_matrix: Any) -> tuple: ...
    def peri_event_from_trace(self, rel_x: Any, y: Any, post: float, bin_width: float = 1.0) -> Any: ...
    def peri_event_matrix(self, time_axis: Any, trial_matrix: Any, post: float, bin_width: float = 1.0) -> Any: ...
    def bin_ranges(self, edges: Any) -> list:
        """The names of mean-time bins ("0.0-1.0", "1.0-2.0", ...: "0.00-0.05" for bins of 0.05 s), no two alike: what a table's
        "Bin <range>s Mean" columns are called. `edges` is a `mean_bins` list ({"bin_start", "bin_end", "mean"} each)."""
    def check_event_baseline(self, start: Any, end: float, pre: float, post: float) -> None:
        """ValueError, in words, if the stretch start..end (seconds from the event; start None: from where the window starts) cannot be the baseline of
        a window from -pre to +post."""

    def event_baseline(self, options: Any, pre: float, post: float) -> Any:
        """(start, end), in seconds from the event, of the stretch each trial is z-scored against with these pipeline options ({option name: value}; None: the
        defaults) and `pre` s before and `post` s after the event. None when they z-score against one region of the recording instead."""

    def uses_region(self, options: Any) -> bool:
        """Whether these pipeline options z-score every trial of a recording against one baseline region of it."""

    def region_problem(self, options: Mapping, splices: Sequence[Mapping], x: Any, y: Any) -> Any:
        """Why a recording (time axis `x` and dF/F `y` as they are after `splices`) cannot be z-scored against its baseline region under these options (its
        region in times of the recording as recorded), in words: none chosen, too short, flat, cut out. None if it can, or no region is asked for."""

    def time_test_defaults(self) -> dict:
        """Every setting of the time-resolved tests and its default: {"cluster", "bootstrap", "cluster_p", "permutations", "resamples", "consecutive_s"
        (None: automatic), "seed"}."""

    def time_test_problems(self, settings: Mapping, alpha: float = 0.05) -> list:
        """What makes time test settings ({setting: value}; the ones left out are their default) or a significance level unusable, as sentences."""

    def event_time_tests(self, time_axis: Any, trial_matrix: Any, pre: float, settings: Mapping, alpha: float = 0.05, cache: Any = None) -> dict:
        """The time-resolved tests of an Event PETH's trials: {"tables": {"time_tests", "time_clusters" (with a cluster test), "time_band" (with a bootstrap
        interval)} as DataFrames, "summary", "notes", "consecutive_s"}; empty tables if the settings ask for no test. `cache` is the recording, for the
        pipeline options it was processed with."""

    def find_fft_peaks(self, freqs: Any, power: Any, n_peaks: int = 3) -> list:
        """The top peaks of a power spectrum, as [{"freq_hz", "power", "bpm"}] by power."""

    def bin_for_heatmap(self, z_seg: Any, num_bins: int = 300) -> Any:
        """A signal binned into equal segments for a heatmap."""


class OutputsPort(Protocol):
    source_marker_filename: str

    def group_dir(self, output_folder: str, group_name: str) -> str: ...
    def recording_dir(self, output_folder: str, recording_type: str, recording_source: str) -> str: ...
    def safe_folder_name(self, name: str) -> str: ...
    def unique_path(self, path: str) -> str: ...


class PipelinePort(Protocol):
    def describe(self) -> dict:
        """The processing pipeline's choices as plain data: {"steps": [{"name", "title", "sources", "options": [{"name", "key", "kind", "default", "label",
        "doc", "choices", "minimum", "maximum", "unit"}]}], "defaults": {option name: default}}. `kind` is "choice", "bool", "float", "int" or
        "seconds_or_none" (a time in seconds, or None for "not set"); a step's `sources` lists the kinds of recording it applies to (["TDT"]), None for all."""

    def problem(self, values: Mapping) -> Any:
        """Why these options ({option name: value}; the rest are at their defaults) cannot be used, in words a person can read (an unknown option, a value that is
        not allowed, a choice that contradicts another); None if they can."""


class Backend(Protocol):
    saved: SavedPort
    recording: RecordingPort
    markers: MarkersPort
    models: ModelsPort
    group: GroupPort
    view: ViewPort
    stats: StatsPort
    outputs: OutputsPort
    pipeline: PipelinePort

    def software_versions(self, app: Mapping[str, str]) -> dict:
        """The versions the error log starts with: the app (given), the analysis code, Python, the OS, the numerical libraries."""
