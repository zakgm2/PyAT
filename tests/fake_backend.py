"""A backend (backend/ports.py) that is not PyATCLI: small, deterministic, in memory. A window that works with it is one that asks only the
interface. Use it with `backend.use(FakeBackend())` and put the previous one back afterwards."""

import os
from dataclasses import dataclass, field

import numpy as np
import pandas as pd


@dataclass
class FakeGroupSettings:
    group_name: str = ""
    subjects: list = field(default_factory=list)
    markers: list = field(default_factory=list)
    store_labels: dict = field(default_factory=dict)
    pre: float = 5.0
    post: float = 5.0
    baseline: tuple = (-5.0, -1.0)
    response: tuple = (0.0, 5.0)
    signal: str = "dff"
    smooth_seconds: float = 0.0
    metrics: list = field(default_factory=lambda: ["auc", "peak"])
    peak_direction: str = "positive"
    decay_fraction: float = 0.5
    correction: str = "holm"
    alpha: float = 0.05
    regression_method: str = "ols"
    pipeline: dict = field(default_factory=dict)
    compare: str = None
    time_tests: dict = field(default_factory=dict)

    def problems(self):
        return ["Name the group."] if not self.group_name else []

    def window_problems(self):
        return ["The window must be longer than the baseline."] if self.pre <= 0 else []

    def to_dict(self):
        return dict(self.__dict__)


class _Saved:
    highlight_colors = {"Fake": "#123456"}
    highlight_alpha = 0.5
    default_text_font_size = 11

    def default_marker(self):
        return {"label": "fake", "color": "#000000"}

    def new_marker(self, time, label=None, color=None, fontsize=None):
        return {"time": float(time), "label": label or "fake", "color": color or "#000000", "fontsize": fontsize or 8}

    def new_highlight(self, start, end, color="Yellow"):
        if start == end:
            raise ValueError("a highlight runs between two different times")
        lo, hi = sorted((float(start), float(end)))
        return {"start": lo, "end": hi, "color": color}

    def new_text_annotation(self, x, y, text, fontsize=None):
        if not str(text).strip():
            raise ValueError("a text box has to say something")
        return {"x": float(x), "y": float(y), "text": str(text).strip(), "fontsize": fontsize or 11}


class _Recording:
    splice_cut_out = "fake_cut"
    splice_keep_inside = "fake_keep"

    def trim_range(self, x, first, last):
        if first < 0 or last < 0 or (first == 0 and last == 0) or first + last >= float(x[-1]) - float(x[0]):
            raise ValueError("fake: nothing to trim")
        return float(x[0]) + first, float(x[-1]) - last

    def describe_duration(self, seconds):
        return f"{seconds:.4g} s" if abs(seconds) < 120 else f"{seconds / 60:.4g} min"

    def spliced_time(self, t, splices):
        for s in splices:                                                  # (the fake knows cut-outs only: that is what moves a time)
            if s["mode"] == "cut_out" and t >= s["start"]:
                t = max(s["start"], t - (s["end"] - s["start"]))
        return float(t)

    def recorded_time(self, t, splices):
        for s in reversed(list(splices)):
            if s["mode"] == "cut_out" and t >= s["start"]:
                t += s["end"] - s["start"]
        return float(t)

    def normalized_signal(self, cache):
        return "normalized", "Fake signal", cache.get("y")

    def current_signal_labels(self, cache):
        return dict(cache.get("labels", {}))

    def apply_signal_labels(self, cache, labels):
        cache.setdefault("labels", {}).update(labels)

    def marker_sidecar_path(self, source_path):
        return source_path + ".fake-markers"

    def name_problem(self, final_labels):
        names = list(final_labels.values())
        for name in names:
            if names.count(name) > 1:
                return f"Two signals can't both be called {name!r}."
        return None

    def plan_signal_renames(self, cache, renames):
        return dict(renames)


class _Markers:
    def store_display_name(self, store_id, store_labels):
        return store_labels.get(store_id, store_id)

    def marker_display_label(self, marker, store_labels):
        return "fake:" + str(marker.get("label", ""))

    def debounce_events(self, times, min_interval):
        kept = []
        for t in times:
            if not kept or t - kept[-1] >= min_interval:
                kept.append(t)
        return kept

    def group_by_name(self, cache, store_labels=None):
        return {}

    def pool_events(self, groups, names):
        found = {}
        for name in names:
            for t in groups[name]:
                found.setdefault(float(t), []).append(name)
        return {t: found[t] for t in sorted(found)}

    def pooled_event_name(self, names):
        return "fake:" + "+".join(names)


class _Models:
    def curve_fit_model_names(self):
        return ["Fake line", "Fake curve"]


class _Group:
    settings_filename = "fake_settings.json"
    metrics = ("auc", "peak")
    metric_labels = {"auc": "Fake AUC", "peak": "Fake peak"}
    signals = ("dff", "zscore")
    peak_directions = ("positive", "negative")
    corrections = ("holm",)
    correction_labels = {"holm": "Fake Holm"}
    all_stratum = "(fake all)"
    all_animals = "(fake animals)"

    def new_settings(self, **fields):
        if fields.get("pipeline", {}).get("smoothing.window_s") is not None:
            fields.setdefault("smooth_seconds", fields["pipeline"]["smoothing.window_s"])
        return FakeGroupSettings(**fields)

    def default_subject_names(self, folders, base_path):
        return [f"S{i + 1}" for i, _ in enumerate(folders)]

    def marker_index(self, scans):
        return {}

    def design_summary(self, scans, markers, pre, post):
        return {"subjects": [], "markers": list(markers)}

    def factor_names(self, entries):
        return list(dict.fromkeys(n for e in entries for n in e.get("factors") or {}))

    def factor_levels(self, entries):
        return {n: list(dict.fromkeys(e["factors"][n] for e in entries)) for n in self.factor_names(entries)}

    def is_designed(self, entries):
        return bool(self.factor_names(entries)) or len({e["subject"] for e in entries}) < len(entries)

    def design_problems(self, entries):
        return ["Every subject needs a name."] if any(not e["subject"].strip() for e in entries) else []

    def assign_sessions(self, entries, start_times=None):
        out = []
        for e in entries:
            earlier = sum(1 for o in out if o["subject"] == e["subject"] and o.get("factors") == e.get("factors"))
            out.append(dict(e, session=e.get("session") or earlier + 1))
        return out

    def recording_labels(self, entries):
        return [f"{e['subject']} #{i + 1}" for i, e in enumerate(entries)]

    def read_design(self, path):
        with open(path, encoding="utf-8") as f:
            lines = [line.split(",") for line in f.read().split()]
        if not lines:
            raise ValueError("fake: an empty design")
        return [{"folder": folder, "subject": subject, "factors": {}, "session": None} for folder, subject in lines]

    def write_design(self, path, entries):
        with open(path, "w", encoding="utf-8") as f:
            f.write("".join(f"{e['folder']},{e['subject']}\n" for e in entries))
        return path

    def comparison_plan(self, entries, compare):
        levels = list(dict.fromkeys((e.get("factors") or {}).get(compare) for e in entries))
        if None in levels or len(levels) < 2:
            return {"within": [], "across": [], "missing": []}
        a, b = levels[:2]
        counts = {s: [sum(1 for e in entries if e["subject"] == s and e["factors"][compare] == level) for level in (a, b)]
                  for s in dict.fromkeys(e["subject"] for e in entries)}
        within = [{"subject": s, "stratum": "(all)", "level_a": a, "level_b": b, "n_a": n[0], "n_b": n[1], "p_smallest": 0.5} for s, n in counts.items() if all(n)]
        return {"within": within, "across": [{"stratum": "(all)", "level_a": a, "level_b": b, "n_subjects": len(within), "p_smallest": 0.5}], "missing": []}

    def match_design(self, entries, folders):
        by = {e["folder"]: e for e in entries}
        return {f: by[f] for f in folders if f in by}, [e for e in entries if e["folder"] not in folders]

    def comparison_points(self, results):
        import pandas as pd

        columns = ["stratum", "subject", "level", "session", "marker", "measure", "mean", "level_mean"]
        compare = results.spec.compare
        if not compare:
            return pd.DataFrame(columns=columns)
        table = results.session_means.assign(stratum=self.all_stratum, level=results.session_means[compare])
        table["level_mean"] = table.groupby(["subject", "level", "marker", "measure"])["mean"].transform("mean")
        return table[columns]

    def report_text(self, results):
        return "fake report"

    def results_from_tables(self, tables, parameters=None, notes=None, software=None):
        if "mean_traces" not in tables and "subject_means" not in tables:
            return None
        return {"tables": tables, "parameters": parameters}

    def pooled_subject_values(self, means, measure, groups):
        return {label: {} for label in groups}

    def summary_stats(self, values):
        values = [float(v) for v in values]
        n = len(values)
        mean = sum(values) / n if n else None
        return {"n": n, "mean": mean, "sem": None, "q1": min(values) if n else None, "median": mean, "q3": max(values) if n else None}

    def normal_qq(self, values):
        return {"theoretical": [0.0] * len(values), "ordered": [float(v) for v in values], "slope": 1.0, "intercept": 0.0}

    def significance_stars(self, p):
        return "" if p != p else ("*" if p < 0.05 else "ns")

    def measure_units(self, measure, signal):
        return "units"


class _FakeTrace:
    def __init__(self, label, x, y):
        self.label, self.x, self.y, self.csv_name, self.y_full = label, x, y, label, y
        self.key, self.role, self.signal, self.color = label, "signal", "normalized", None


class _FakePlan:
    def __init__(self, cache, **options):
        x = np.asarray(cache["x"])
        self.traces = [_FakeTrace("Fake", x, x)]
        self.xlim, self.ylim, self.x_name, self.x, self.markers, self.signals = (float(x[0]), float(x[-1])), None, "time_s", x, [], None
        self.show_grid, self.title, self.x_label, self.y_label, self.in_view = True, "Fake", "Time (s)", "Signal", []
        self.attributes = dict(options.get("attributes") or {})

    def parameters(self):
        return {"x_range": list(self.xlim), "y_range": None, "signals": None, "show_grid": True, "attributes": self.attributes, "traces": ["Fake"]}

    def data_table(self):
        return None

    def markers_table(self):
        return None

    def write_data(self, base_path):
        return []


class _View:
    def view_traces(self, cache, *, signals=None, active=None):
        return _FakePlan(cache).traces, "Fake", "Time (s)", "Signal"

    def plan_view(self, cache, **options):
        return _FakePlan(cache, **options)

    def padded_xlim(self, x):
        lo, hi = float(np.min(x)), float(np.max(x))
        pad = 0.02 * (hi - lo)
        return lo - pad, hi + pad


class _Stats:
    def auc_from_trace(self, x, y):
        total = float(np.trapezoid(y, x))
        return {"total_auc": total, "positive_auc": max(total, 0.0), "negative_auc": min(total, 0.0)}

    def auc_matrix(self, time_axis, trial_matrix):
        return [self.auc_from_trace(time_axis, row) for row in trial_matrix]

    def group_stats(self, trial_matrix):
        m = np.asarray(trial_matrix, dtype=float)
        n = m.shape[0]
        return m.mean(axis=0), (m.std(axis=0, ddof=1) / np.sqrt(n) if n > 1 else np.zeros(m.shape[1]))

    def peri_event_from_trace(self, rel_x, y, post, bin_width=1.0):
        return []

    def peri_event_matrix(self, time_axis, trial_matrix, post, bin_width=1.0):
        return []

    def bin_ranges(self, edges):
        for decimals in range(1, 7):
            names = [f"{b['bin_start']:.{decimals}f}-{b['bin_end']:.{decimals}f}" for b in edges]
            if len(set(names)) == len(names) and all(abs(round(v, decimals) - v) < 1e-9 for b in edges for v in (b["bin_start"], b["bin_end"])):
                break
        return names

    def uses_region(self, options):
        return (options or {}).get("zscore.reference") == "recording_region"

    def region_problem(self, options, splices, x, y):
        if not self.uses_region(options):
            return None
        start, end = options.get("zscore.region_start_s"), options.get("zscore.region_end_s")
        if start is None or end is None:
            return "fake: no baseline region has been chosen for this recording"
        recording = _Recording()
        first, last = recording.spliced_time(start, splices), recording.spliced_time(end, splices)
        if int(((x >= first) & (x < last)).sum()) < 100:
            return "fake: the region holds too few samples"
        return None

    def event_baseline(self, options, pre, post):
        options = options or {}
        if self.uses_region(options):
            return None
        start, end = options.get("zscore.baseline_start_s"), options.get("zscore.baseline_end_s", 0.0)
        first, last = (-pre if start is None else max(start, -pre)), min(end, post)
        return (float(first), float(last)) if first < last else (float(-pre), float(post))

    def time_test_defaults(self):
        return {"cluster": False, "bootstrap": False, "cluster_p": 0.05, "permutations": 10_000, "resamples": 5_000, "consecutive_s": None, "seed": 0}

    def time_test_problems(self, settings, alpha=0.05):
        out = [f"unknown time test setting(s): {name}." for name in settings if name not in self.time_test_defaults()]
        if settings.get("permutations", 100) < 100:
            out.append("Time tests: permutations must be a whole number of at least 100.")
        if not 0 < alpha < 1:
            out.append("The significance level must be between 0 and 1.")
        return out

    def event_time_tests(self, time_axis, trial_matrix, pre, settings, alpha=0.05, cache=None):
        """Stand-in arithmetic: one "cluster", and one period, wherever the mean of the trials is more than 1 from zero after the event."""
        t, matrix = np.asarray(time_axis, float), np.asarray(trial_matrix, float)
        tables, rows, n = {}, [], len(matrix)
        if not (settings.get("cluster") or settings.get("bootstrap")):
            return {"tables": {}, "summary": {}, "notes": [], "consecutive_s": None}
        mean = matrix.mean(axis=0) if n else np.zeros(len(t))
        away = (np.abs(mean) > 1) & (t >= 0)
        found = [(float(t[away][0]), float(t[away][-1]))] if away.any() else []
        if settings.get("cluster"):
            rows.append(["cluster permutation", "trial", n, 2 ** n, 2.0 ** (1 - n), len(found), "; ".join(f"{a:g} to {b:g} s above" for a, b in found)])
            tables["time_clusters"] = pd.DataFrame([[a, b, 1, 10.0, 2.0 ** (1 - n), True] for a, b in found],
                                                   columns=["start_s", "end_s", "sign", "mass", "p", "significant"])
        if settings.get("bootstrap"):
            rows.append(["bootstrap", "trial", n, 5000, float("nan"), len(found), "; ".join(f"{a:g} to {b:g} s above" for a, b in found)])
            tables["time_band"] = pd.DataFrame({"time_from_event_s": t, "mean": mean, "lower": mean - 0.2, "upper": mean + 0.2, "excludes_zero": away,
                                                "sustained": away})
        columns = ["procedure", "unit_kind", "n", "n_arrangements", "p_smallest", "n_periods", "periods"]
        return {"tables": {"time_tests": pd.DataFrame(rows, columns=columns), **tables}, "summary": {}, "notes": [],
                "consecutive_s": 0.5 if settings.get("bootstrap") else None}

    def check_event_baseline(self, start, end, pre, post):
        start = -pre if start is None else start
        if not (-pre <= start < end <= post):
            raise ValueError("the baseline must run from an earlier to a later time inside the window around the event")

    def find_fft_peaks(self, freqs, power, n_peaks=3):
        return []

    def bin_for_heatmap(self, z_seg, num_bins=300):
        return np.asarray(z_seg, dtype=float)


class _Outputs:
    source_marker_filename = ".fake_source.json"

    def safe_folder_name(self, name):
        return "".join("_" if c in '\\/:*?"<>|' else c for c in name).strip() or "unnamed"

    def group_dir(self, output_folder, group_name):
        return os.path.join(output_folder, "Group Analysis", self.safe_folder_name(group_name))

    def recording_dir(self, output_folder, recording_type, recording_source):
        return os.path.join(output_folder, recording_type, os.path.basename(str(recording_source)) + " (Analysis)")

    def unique_path(self, path):
        base, ext = os.path.splitext(path)
        candidate, n = path, 1
        while os.path.exists(candidate):
            n += 1
            candidate = f"{base} ({n}){ext}"
        return candidate


class _Pipeline:
    def describe(self):
        cutoff = {"name": "denoise.cutoff_hz", "key": "cutoff_hz", "kind": "float", "default": 5.0, "label": "Cutoff", "doc": "The filter's cutoff.",
                  "choices": [], "minimum": 0.001, "maximum": None, "unit": "Hz"}
        window = {"name": "smoothing.window_s", "key": "window_s", "kind": "float", "default": 0.5, "label": "Smoothing window", "doc": "The window.",
                  "choices": [], "minimum": 0.0, "maximum": 60.0, "unit": "s"}
        return {"steps": [{"name": "denoise", "title": "Low-pass filter", "sources": ["TDT"], "options": [cutoff]},
                          {"name": "smoothing", "title": "Smoothing", "sources": None, "options": [window]}],
                "defaults": {"denoise.cutoff_hz": 5.0, "smoothing.window_s": 0.5}}

    def problem(self, values):
        known = self.describe()["defaults"]
        unknown = sorted(set(values) - set(known))
        if unknown:
            return f"unknown pipeline option {', '.join(unknown)}"
        return "the cutoff must be above 0" if values.get("denoise.cutoff_hz", 5.0) <= 0 else None


class FakeBackend:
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
        return {"python": "fake", "implementation": "fake", "bits": 64, "platform": "fake", "frozen": False, "library": "fake",
                "packages": {}, "app": dict(app)}
