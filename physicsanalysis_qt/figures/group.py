"""
figures/group.py
----------------
The figures for a finished group analysis (GroupResults), built with matplotlib: the mean trace of each marker, a subject x time heatmap of each, each
measure compared between the markers (with significance brackets), and each measure's residual/QQ diagnostics. Pure functions of `results` -> Figure, so
PyAT shows them in a canvas and saves them next to the tables, from the result in memory or from one rebuilt from the tables written to the group's folder
(api.group.results_from_tables) — the same code either way.

One plot to an image: nothing is packed into a grid, where panels, legends and p-values run into each other. group_plots(results) lists the images a group
(or one cell of a design) has, each a GroupPlot with the name of its files; build_plot draws one. Images of the same kind share their y axis where they are
there to be compared (the mean traces of the markers, the compared traces of the animals).

Output conventions, chosen to match what journals ask for:
  - Colors: the Okabe-Ito 8-color palette (Okabe & Ito 2002; the palette Nature/Nature Methods
    recommend for categorical data) for markers/subjects, so the figures are colorblind-safe by
    construction. Heatmaps use a diverging colormap (RdBu_r) centered on zero, scaled to the
    data instead of a fixed range.
  - Files: PNG (300 DPI) for a quick look and PDF (vector, text kept as editable text, so it re-scales
    and re-labels in a manuscript) are both written for every figure, each with a CSV of the data behind
    it (data.py) — the same file conventions as the Export Figure dialog (render.py).

Every builder takes `figure`, the factory to make its figure with: matplotlib.figure.Figure by default, pyplot.figure
when the figure is going to be shown in a window.

A group with factors in its design is analysed cell by cell (results.cells), and each cell has its own figures:
figure_sets(results) lists what to draw, and the builders take one of those. A design also has figures of its own,
drawn from the results as a whole (design_plots): the levels of the compared factor set beside each other (each
measure, with every session's value, and each animal's mean traces), and each measure from session to session.
"""

import itertools
import os
from dataclasses import dataclass, field

import numpy as np

from ..backend import api
from .data import write_figure_data
from .draw import draw_bars, flags, make_room_for_bars, period_bars, true_stretches
from .errors import NothingToPlot
from .render import render_figure


def _new_figure(figure=None, **kw):
    if figure is None:
        from matplotlib.figure import Figure
        figure = Figure
    return figure(**kw)


# Okabe & Ito (2008), "Color Universal Design" — the 8-color qualitative palette Nature Methods
# recommends for categorical data. Black is reserved for reference lines/annotations, not cycled
# through for data series.
OKABE_ITO = ["#E69F00", "#56B4E9", "#009E73", "#F0E442", "#0072B2", "#D55E00", "#CC79A7", "#000000"]

# The measures figure uses grayscale bars (white/light gray/dark gray/black), the classic
# print-journal look for a grouped bar chart — Okabe-Ito stays for the other, colored figures.
BAR_SHADES = ["white", "0.75", "0.35", "0.55", "0.15"]

SAVE_FORMATS = ("png", "pdf")     # a raster for a quick look, a vector one that rescales cleanly
_FEW_ANIMALS = 3                 # up to this many animals, each one's own response periods are marked under the mean traces too
_PAIR_COLORS = ("black", "0.45", "0.65")                          # the bars of one pair of levels, of the next, ...
SAVE_DPI = 300


def categorical_colors(labels):
    """{label: color}, cycling through OKABE_ITO in the given order — used for markers in most
    figures, and for subjects in the per-subject dots of build_measures_figure."""
    return {label: OKABE_ITO[i % len(OKABE_ITO)] for i, label in enumerate(labels)}


def _grayscale_colors(labels):
    return {label: BAR_SHADES[i % len(BAR_SHADES)] for i, label in enumerate(labels)}


@dataclass(frozen=True)
class GroupPlot:
    """One figure of a group analysis: one plot, an image of its own."""
    key: str                          # the name of its files: figure_<key>.png, .pdf and _data.csv
    kind: str                         # "traces", "heatmap", "measures", "diagnostics"; of a design as a whole: "comparison", "compare_traces", "sessions"
    marker: str | None = None
    measure: str | None = None
    panel: tuple | None = None        # compare_traces: (combination of the other factors, animal or all of them)
    label: str | None = None          # which one of several this is, where a marker and a measure do not say: an animal's traces, a region's sessions


@dataclass
class MeasuresDisplayOptions:
    """How build_measures_figure draws — every field has a sensible default, so
    build_measures_figure(results, measure) alone still gives the standard figure.

    marker_labels renames AND combines in one move: markers that map to the same label share one
    bar, with their subject-level values pooled (see api.group.pooled_subject_values). A pooled bar has no
    significance bracket against anything — the mixed model was fit on the original markers, not
    on whatever ad hoc groups the label mapping created, so there is no p-value for it to show.

    The bars are named under the axis, so there is no legend unless asked for.
    """
    show_samples: bool = True
    show_box: bool = False
    marker_labels: dict = field(default_factory=dict)
    legend_visible: bool = False
    legend_position: str = "outside right"     # beside the plot, or a corner inside it: "upper right", "upper left", "lower right", "lower left"

    def label_for(self, marker):
        text = self.marker_labels.get(marker, "").strip()
        return text or marker


def _pooled_groups(spec, options):
    """Display labels in first-seen order, and {label: [original markers]} pooled under each."""
    order, members = [], {}
    for m in spec.markers:
        label = options.label_for(m)
        if label not in members:
            order.append(label)
            members[label] = []
        members[label].append(m)
    return order, members


def figure_title_text(fig):
    """The one overall title a figure has, whichever form it takes — fig.suptitle for a
    multi-panel figure (measures, diagnostics), ax.set_title on the figure's main axes for a
    single-panel one (traces, a heatmap) — or "" if neither is set. Pairs with
    set_figure_title_text below; used by results_dialog.py's editable Title field so every
    figure kind is renamable the same way regardless of which of the two matplotlib APIs
    actually holds its title.

    axes[0] (not "the only axes") on purpose: a heatmap figure's colorbar is itself a second,
    auxiliary axes (fig.colorbar() appends it), so "exactly one axes" would never match a
    heatmap at all — the main plotting axes is always added first, whether or not a colorbar
    joins it later."""
    if fig._suptitle is not None:
        return fig._suptitle.get_text()
    if fig.axes:
        return fig.axes[0].get_title()
    return ""


def set_figure_title_text(fig, text):
    if fig._suptitle is not None:
        fig._suptitle.set_text(text)
    elif fig.axes:
        fig.axes[0].set_title(text)


def _no_data_figure(message, figure=None):
    fig = _new_figure(figure, figsize=(7, 4), dpi=100)
    ax = fig.subplots()
    ax.text(0.5, 0.5, message, ha="center", va="center", wrap=True, color="gray")
    ax.axis("off")
    return fig


def _style(ax):
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def _signal_label(spec):
    return "z-score" if spec.signal == "zscore" else "dF/F"


def _subjects(spec):
    """The subjects (animals) of a group, each once: one with several sessions is listed once per recording."""
    return list(dict.fromkeys(s["subject"] for s in spec.subjects))


def figure_sets(results):
    """[(cell, results)] — what the figures of a group analysis are drawn from: each cell of a design with factors, else the results themselves under ""."""
    cells = getattr(results, "cells", None)
    return list(cells.items()) if cells else [("", results)]


def _periods(rows):
    return [(float(start), float(end)) for start, end in zip(rows["start_s"], rows["end_s"])] if len(rows) else []


def _markers_with_traces(results):
    """The markers at least one subject has a mean trace of."""
    if results.trace_grid is None:
        return []
    return [m for m in results.spec.markers if any(results.traces.get(s, {}).get(m, {}).get("n", 0) > 0 for s in _subjects(results.spec))]


def _marker_trace(results, marker):
    """(mean, SEM, number of subjects) of a marker's trace across subjects."""
    rows = [d[marker]["mean"] for d in results.traces.values() if marker in d and d[marker]["n"] > 0]
    mean, sem = api.stats.group_stats(np.vstack(rows))            # (the analysis code's mean and SEM across subjects: nothing is worked out here)
    return mean, sem, len(rows)


def _response(results, marker, color):
    """What the time-resolved tests found of a marker's response against baseline: ([(time, lower, upper, label)] its bootstrap intervals, [the bars under the
    trace: significant clusters and the periods an interval stayed off zero]). Across animals; and within an animal (over its sessions) where there is only
    one, or so few that each can have a line of its own."""
    spec = results.spec
    if not len(_table_of(results.time_tests, against="baseline")):
        return [], []
    animals = [str(s) for s in _subjects(spec)]
    across = api.group.all_animals
    shown = ([across] if len(animals) >= 2 else []) + (animals if len(animals) <= _FEW_ANIMALS else [])
    bands, rows = [], []
    for subject in shown:
        before = "" if subject == across else f"{subject}: "
        clusters = _table_of(results.time_clusters, against="baseline", subject=subject, marker=marker)
        if len(clusters):
            rows.append((_periods(clusters[flags(clusters["significant"])]), color, f"{before}cluster p < {spec.alpha:g}"))
        band = _table_of(results.time_bands, subject=subject, marker=marker) if subject == across or len(animals) == 1 else []
        if len(band):
            band = band.sort_values("time")
            time = band["time"].to_numpy(float)
            bands.append((time, band["lower"].to_numpy(float), band["upper"].to_numpy(float), f"{before}bootstrap {100 * (1 - spec.alpha):g}% interval"))
            rows.append((true_stretches(time, band["sustained"]), color, f"{before}interval off zero", 0.45))
    return bands, [row for row in rows if row[0]]                 # (a test that found nothing takes no room)


def _padded_limits(lows, highs):
    """A y range around everything between these curves, with a little room."""
    low, high = float(np.nanmin(np.concatenate(lows))), float(np.nanmax(np.concatenate(highs)))
    pad = 0.05 * ((high - low) or 1.0)
    return low - pad, high + pad


def _shade_windows(ax, spec, baseline_alpha, response_alpha, label=True):
    """The windows the measures were taken from. Under a region baseline there is no baseline window before the events (each recording's region is it)."""
    if not spec.region_baseline:
        ax.axvspan(*spec.baseline, color="gray", alpha=baseline_alpha, zorder=0, label="baseline" if label else None)
    ax.axvspan(*spec.response, color="gold", alpha=response_alpha, zorder=0, label="response" if label else None)
    ax.axvline(0, color="black", lw=0.8, ls="--", zorder=0)


def _legend_below(ax, columns=3, fontsize=9):
    """The legend under the axis, where it covers nothing (the layout makes room for it)."""
    handles, labels = ax.get_legend_handles_labels()
    if handles:
        ax.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=min(len(labels), columns), fontsize=fontsize, frameon=False)


def _level_rows(results, marker, stratum, subject):
    """The bars of one panel of the compared traces: where each pair of levels differed (significant clusters of the time-resolved tests)."""
    table = _table_of(results.time_clusters, against="level", stratum=stratum, subject=subject, marker=marker)
    if not len(table):
        return []
    rows = []
    for i, (a, b) in enumerate(itertools.combinations(_levels(results.spec), 2)):
        found = table[(table["level_a"].astype(str) == a) & (table["level_b"].astype(str) == b) & flags(table["significant"])]
        if len(found):
            rows.append((_periods(found), _PAIR_COLORS[i % len(_PAIR_COLORS)], f"{a} vs {b}: p < {results.spec.alpha:g}"))
    return rows


def build_trace_figure(results, marker=None, figure=None):
    """Mean +/- SEM trace of one marker (the first, if none is named), across subjects (each subject already averaged over its own trials — see
    analysis/group/trials.py's extract_group_trials). The baseline and response windows the measures were taken from are shaded for reference, and what
    time-resolved tests found is marked under the trace. Every marker's image has the same y axis, so they compare."""
    spec = results.spec
    markers = _markers_with_traces(results)
    marker = marker if marker is not None else (markers[0] if markers else None)
    if marker not in markers:
        return _no_data_figure("No trials to trace.", figure)
    grid = results.trace_grid
    colors = categorical_colors(spec.markers)
    responses = {m: _response(results, m, colors[m]) for m in markers}

    fig = _new_figure(figure, figsize=(8.0, 5.4), dpi=100, layout="constrained")
    ax = fig.subplots()
    mean, sem, n = _marker_trace(results, marker)
    color = colors[marker]
    ax.plot(grid, mean, color=color, lw=1.8, label=f"{marker}  (n={n})")
    ax.fill_between(grid, mean - sem, mean + sem, color=color, alpha=0.25, linewidth=0)
    _shade_windows(ax, spec, 0.12, 0.12)

    lows, highs = [], []                                          # one y axis for every marker's image: around what any of them draws
    for m in markers:
        other_mean, other_sem, _n = _marker_trace(results, m)
        lows += [other_mean - np.nan_to_num(other_sem)] + [lower for _t, lower, _u, _label in responses[m][0]]
        highs += [other_mean + np.nan_to_num(other_sem)] + [upper for _t, _l, upper, _label in responses[m][0]]
    ax.set_ylim(*_padded_limits(lows, highs))
    ax.set_xlabel("Time from event (s)")
    ax.set_ylabel(f"{_signal_label(spec)} (mean ± SEM across subjects)")
    ax.set_title(f"{spec.group_name}: {marker}, mean response")

    bands, rows = responses[marker]
    for time, lower, upper, label in bands:
        ax.fill_between(time, lower, upper, facecolor="none", edgecolor=color, linewidth=0.9, linestyle=":", label=label)
    lines = max(len(found) for _bands, found in responses.values())
    make_room_for_bars(ax, lines)
    draw_bars(ax, rows, lines)
    _legend_below(ax)
    _style(ax)
    return fig


def build_heatmap_figure(results, marker, figure=None):
    """One subject x time heatmap of a marker, or None if no subject has a trace of it. Rows follow the order the subjects are listed in; a subject with no
    valid trials of the marker is shown as a blank row rather than silently dropped, so the row count stays meaningful."""
    spec = results.spec
    grid = results.trace_grid
    if marker not in _markers_with_traces(results):
        return None
    subjects = _subjects(spec)
    rows = []
    for s in subjects:
        d = results.traces.get(s, {}).get(marker)
        rows.append(d["mean"] if d and d["n"] > 0 else np.full(len(grid), np.nan))
    mat = np.vstack(rows)
    # Symmetric around zero, sized off the heatmap's own peak amplitude with 2 units of
    # headroom so the peak doesn't sit right at the colorbar's edge — e.g. a 2.5 peak scales
    # to -4..4, a 7 peak to -9..9.
    finite = mat[np.isfinite(mat)]
    peak = float(np.max(np.abs(finite))) if finite.size else 0.0
    scale = np.floor(peak) + 2

    fig = _new_figure(figure, figsize=(8, max(2.8, 0.35 * len(subjects) + 1.4)), dpi=100, layout="constrained")
    ax = fig.subplots()
    im = ax.imshow(mat, aspect="auto", cmap="RdBu_r", vmin=-scale, vmax=scale,
                   extent=[grid[0], grid[-1], len(subjects) - 0.5, -0.5], interpolation="nearest")
    ax.axvline(0, color="black", lw=0.8, ls="--")
    ax.set_yticks(range(len(subjects)))
    ax.set_yticklabels(subjects, fontsize=8)
    ax.pyat_row_labels = subjects                         # the figure's data CSV names each row by its subject
    ax.set_xlabel("Time from event (s)")
    ax.set_title(f"{spec.group_name}: {marker}")
    cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.02)
    cbar.set_label(_signal_label(spec))
    return fig


def _draw_brackets(ax, pairs, x_of, y_top, gap):
    """Draws each (marker_a, marker_b, text) as a bracket above the data, stacked so overlapping
    pairs don't collide — adjacent pairs sit lowest, pairs that span more markers sit higher."""
    order = sorted(pairs, key=lambda p: abs(x_of[p[1]] - x_of[p[0]]))
    levels = []  # (lo, hi, y) already placed
    for a, b, text in order:
        x0, x1 = sorted((x_of[a], x_of[b]))
        y = y_top
        for lo, hi, ly in levels:
            if x0 < hi and x1 > lo:
                y = max(y, ly + gap)
        levels.append((x0, x1, y))
        bracket, = ax.plot([x0, x0, x1, x1], [y, y + gap * 0.2, y + gap * 0.2, y], color="black", lw=1.0)
        bracket.pyat_skip = True                              # decoration, not data (figure_data.py)
        ax.text((x0 + x1) / 2, y + gap * 0.25, text, ha="center", va="bottom", fontsize=9)
    return max((y for _, _, y in levels), default=y_top) + gap if levels else y_top


def _draw_measure_bars(ax, group_values, order, colors, options):
    """Draws one bar (or box-and-whisker) per group, at integer x positions in `order`, plus
    jittered sample dots if asked for. Returns {label: x position} for bracket placement."""
    x_of = {}
    for i, label in enumerate(order):
        x = float(i)
        x_of[label] = x
        vals = list(group_values[label].values())
        color = colors[label]
        if not vals:
            continue
        stats = api.group.summary_stats(vals)                 # (the analysis code's mean, SEM and quartiles of the subjects' values)
        if options.show_box:
            parts = ax.boxplot([vals], positions=[x], widths=0.55, patch_artist=True, showfliers=False, zorder=2,
                               boxprops=dict(facecolor=color, edgecolor="black", linewidth=1.0),
                               medianprops=dict(color="black", linewidth=1.3),
                               whiskerprops=dict(color="black", linewidth=1.0),
                               capprops=dict(color="black", linewidth=1.0))
            for artists in parts.values():                    # the data CSV gets the box's statistics instead
                for artist in artists:
                    artist.pyat_skip = True
            ax.pyat_series = [*getattr(ax, "pyat_series", []), {
                "series": label, "kind": "box", "x": x, "y": stats["median"], "y_lower": stats["q1"], "y_upper": stats["q3"]}]
        else:
            ax.bar(x, stats["mean"], width=0.55, color=color, edgecolor="black", linewidth=1.0, zorder=2)
            if stats["sem"] is not None:
                ax.errorbar(x, stats["mean"], yerr=stats["sem"], color="black", capsize=4, elinewidth=1.2, zorder=3)
        if options.show_samples:
            rng = np.random.RandomState(i)                    # deterministic jitter, same figure every rebuild
            jitter = (rng.rand(len(vals)) - 0.5) * 0.28
            dot_face = "black" if color == "white" else "white"
            ax.scatter(np.full(len(vals), x) + jitter, vals, s=16, zorder=4,
                       facecolor=dot_face, edgecolor="black", linewidth=0.6, alpha=0.9)
    return x_of


def build_measures_figure(results, measure, options=None, figure=None):
    """One measure: a bar (mean +/- SEM across subjects) or a box-and-whisker per marker — grouped-bar-chart style, matching a typical journal figure —
    with individual subject values optionally overlaid as jittered dots. Markers renamed to the same label in `options` are combined into one pooled bar
    (see MeasuresDisplayOptions).

    With two or more markers left un-pooled, every pairwise comparison between them gets a significance bracket (Holm/Bonferroni/FDR-adjusted p, per
    spec.correction, from the mixed model's trial-level fit) — a pooled bar has no bracket, since the model never saw that grouping. With exactly one marker
    in the original design (pooling aside), a dashed zero line and the test-against-zero p-value are shown instead, for the measures that have one (AUC,
    mean amplitude)."""
    spec = results.spec
    options = options or MeasuresDisplayOptions()
    order, members = _pooled_groups(spec, options)
    colors = _grayscale_colors(order)
    pure_marker_to_label = {members[label][0]: label for label in order if len(members[label]) == 1}
    legend = options.legend_visible and len(order) > 1
    beside = legend and options.legend_position == "outside right"

    width = min(13.0, max(5.5, 1.3 * len(order) + 2.8)) + (1.8 if beside else 0.0)
    fig = _new_figure(figure, figsize=(width, 5.0), dpi=100, layout="constrained")
    ax = fig.subplots()
    label = api.group.metric_labels.get(measure, measure)
    group_values = api.group.pooled_subject_values(results.subject_means, measure, members)
    x_of = _draw_measure_bars(ax, group_values, order, colors, options)

    ax.set_xticks([x_of[name] for name in order])
    ax.set_xticklabels(order, rotation=15 if any(len(g) > 6 for g in order) else 0)
    ax.set_xlim(-0.6, len(order) - 0.4)
    ax.set_ylabel(f"{label} ({api.group.measure_units(measure, spec.signal)})")
    ax.set_title(f"{spec.group_name}: {label}")
    top = ax.get_ylim()[1]
    gap = 0.08 * (ax.get_ylim()[1] - ax.get_ylim()[0]) or 0.1

    if len(pure_marker_to_label) >= 2:
        pw = results.pairwise[(results.pairwise["measure"] == measure)
                              & (results.pairwise["basis"] == "trials")] if len(results.pairwise) else results.pairwise
        pairs = []
        for _, r in pw.iterrows():
            la, lb = pure_marker_to_label.get(r["marker_a"]), pure_marker_to_label.get(r["marker_b"])
            if la is not None and lb is not None and la != lb:
                pairs.append((la, lb, api.group.significance_stars(r["p_adjusted"])))
        if pairs:
            new_top = _draw_brackets(ax, pairs, x_of, top + gap, gap)
            ax.set_ylim(ax.get_ylim()[0], new_top + gap)
    elif len(spec.markers) == 1:
        fe = results.fixed_effects[(results.fixed_effects["measure"] == measure)
                                   & (results.fixed_effects["basis"] == "trials")] if len(results.fixed_effects) else results.fixed_effects
        if len(fe) and np.isfinite(fe.iloc[0]["p_t"]):
            ax.axhline(0, color="black", lw=0.8, ls="--", zorder=0)
            low, high = ax.get_ylim()
            ax.set_ylim(low, high + 0.12 * (high - low))                  # room above the bar for the line of text
            ax.text(0.5, 0.98, f"vs. 0: {api.group.significance_stars(fe.iloc[0]['p_t'])} (p={fe.iloc[0]['p_t']:.3g})",
                    transform=ax.transAxes, ha="center", va="top", fontsize=9)
    _style(ax)

    if legend:
        from matplotlib.patches import Patch

        handles = [Patch(facecolor=colors[g], edgecolor="black", label=g) for g in order]
        if beside:
            fig.legend(handles=handles, loc="outside right upper", frameon=False, fontsize=9)
        else:
            ax.legend(handles=handles, loc=options.legend_position, frameon=True, edgecolor="none", framealpha=0.85, fontsize=9)
    return fig


def _fitted_measures(results):
    """The measures whose trial-level model was fitted and left residuals to look at (mixed-model diagnostics only make sense on that basis — the
    subject-means check has too few points per measure to judge)."""
    if not len(results.models) or not len(results.diagnostics):
        return []
    models = results.models
    return [k for k in results.spec.metrics
            if ((models["measure"] == k) & (models["basis"] == "trials") & (models["status"] == "fitted")).any() and len(_table_of(results.diagnostics, measure=k))]


def build_diagnostics_figure(results, measure, figure=None):
    """Residuals vs fitted, and a QQ plot against a normal distribution, of one measure's trial-level model. None if no model of it was fitted."""
    if measure not in _fitted_measures(results):
        return None
    spec = results.spec
    colors = categorical_colors(spec.markers)
    fig = _new_figure(figure, figsize=(9.0, 4.6), dpi=100, layout="constrained")
    ax_r, ax_q = fig.subplots(1, 2)
    d = results.diagnostics[results.diagnostics["measure"] == measure]
    for marker in spec.markers:
        sub = d[d["marker"] == marker]
        if len(sub):
            ax_r.scatter(sub["fitted"], sub["resid"], s=10, alpha=0.5, color=colors[marker], label=marker)
    ax_r.axhline(0, color="black", lw=0.8, ls="--")
    ax_r.set_xlabel("Fitted")
    ax_r.set_ylabel("Residual")
    ax_r.set_title("Residuals vs fitted")

    qq = api.group.normal_qq(d["resid"].to_numpy(float))
    osm = qq["theoretical"]
    ax_q.scatter(osm, qq["ordered"], s=10, alpha=0.5, color="0.4", label="Residual quantiles")
    ax_q.plot(osm, qq["slope"] * osm + qq["intercept"], color="black", lw=1.0, label="Normal reference line")
    ax_q.set_xlabel("Theoretical quantiles")
    ax_q.set_ylabel("Residual quantiles")
    ax_q.set_title("Q-Q")
    _style(ax_r)
    _style(ax_q)
    if len(spec.markers) > 1:
        handles, labels = ax_r.get_legend_handles_labels()
        fig.legend(handles, labels, loc="outside lower center", ncol=min(len(labels) or 1, 5), frameon=False, fontsize=9)
    fig.suptitle(f"{spec.group_name}: {api.group.metric_labels.get(measure, measure)}, model diagnostics (trial-level)")
    return fig


# ---------------------------------------------------------------------------
# The figures of a design: its cells set beside each other, and its sessions in a row. Drawn from the results as a whole.
# ---------------------------------------------------------------------------

ANIMAL_SHAPES = ["o", "s", "^", "D", "v", "P", "X", "*"]


def _is_whole_design(results):
    """The results of a design as a whole: with its cells, or a design without factors (sessions only). Not a plain group, and not one cell."""
    entries = results.spec.subjects
    return api.group.is_designed(entries) and (bool(getattr(results, "cells", None)) or not api.group.factor_names(entries))


def _table_of(table, **where):
    """The rows of a results table where each named column has the value given; no rows from a table that is not there or empty."""
    if table is None or not len(table):
        return []
    rows = table
    for column, value in where.items():
        rows = rows[rows[column].astype(str) == str(value)]
    return rows


def _levels(spec):
    return [str(v) for v in api.group.factor_levels(spec.subjects)[spec.compare]]


def _first_seen(values):
    return list(dict.fromkeys(str(v) for v in values))


def _p_text(p):
    if p is None or not np.isfinite(p):
        return "-"
    return "< 0.001" if p < 0.001 else f"= {p:.3g}"


def _spread(n, width=0.46):
    """Where n points of one bar sit across it, in the order given (sessions: left to right)."""
    return np.zeros(1) if n < 2 else np.linspace(-width / 2, width / 2, n)


def _sessions_by_series(results, marker):
    """[(subject, cell or "", rows by session)] of a design's session means of a marker, for every subject (and cell) with two sessions or more."""
    rows = _table_of(results.session_means, marker=marker)
    if not len(rows):
        return []
    keys = [c for c in ("subject", "cell") if c in rows.columns]
    out = []
    for values, group in rows.groupby(keys, sort=False):
        if group["session"].nunique() < 2:
            continue
        values = [str(v) for v in values]
        out.append((values[0], values[1] if len(values) > 1 else "", group.sort_values("session")))
    return out


def build_comparison_figure(results, marker, measure, figure=None):
    """One measure of a marker with the compared factor's levels side by side: for each animal, a bar at the mean of its sessions in a level with every
    session as a dot (left to right in the order of the sessions) and the p of the permutation test within the animal; and, where two animals or more have
    both levels, the animals together: a bar at the mean of the animals' means with its SEM, each animal's mean as a dot joined across the levels, and the p
    of the paired t test and of the sign-flip permutation test across animals. Animals of different combinations of the other factors (regions, say) are set
    apart, not pooled. Every p is the one corrected for multiple comparisons."""
    spec = results.spec
    points = api.group.comparison_points(results) if spec.compare else []
    points = _table_of(points, marker=marker, measure=measure)
    if not len(points):
        return _no_data_figure("Nothing to compare for this marker.", figure)
    levels = _levels(spec)
    colors = categorical_colors(levels)
    animals = _first_seen(points["subject"])
    shapes = {a: ANIMAL_SHAPES[i % len(ANIMAL_SHAPES)] for i, a in enumerate(animals)}
    strata = _first_seen(points["stratum"])
    clusters = []                                                      # (stratum, animal), and (stratum, None) for the animals together
    for stratum in strata:
        here = _table_of(points, stratum=stratum)
        own = _first_seen(here["subject"])
        clusters += [(stratum, a) for a in own]
        if sum(_table_of(here, subject=a)["level"].nunique() >= 2 for a in own) >= 2:
            clusters.append((stratum, None))
    unit = len(levels) + 1
    width = max(7.0, 0.45 * len(clusters) * unit + 1.6) + 1.6          # (room for each group's p-values; 1.6: the legend beside)
    fig = _new_figure(figure, figsize=(width, 5.2), dpi=100, layout="constrained")
    ax = fig.subplots()

    values, x_of, pairs, centres, labels = [0.0], {}, [], [], []
    for i, (stratum, animal) in enumerate(clusters):
        here = _table_of(points, stratum=stratum)
        at = {level: float(i * unit + j) for j, level in enumerate(levels)}
        centres.append(i * unit + (len(levels) - 1) / 2)
        name = "All animals" if animal is None else animal
        labels.append(name if stratum == api.group.all_stratum else f"{name}\n{stratum}")
        if animal is None:
            means = {(str(s), str(level)): float(v) for (s, level), v in here.groupby(["subject", "level"], sort=False)["level_mean"].first().items()}
            order = _first_seen(s for s, _lv in means)
            offsets = dict(zip(order, _spread(len(order), 0.5)))       # the animals side by side, so the SEM of their means shows between them
            for level in levels:
                mine = [(s, v) for (s, lv), v in means.items() if lv == level]
                if not mine:
                    continue
                stats = api.group.summary_stats([v for _s, v in mine])
                ax.bar(at[level], stats["mean"], width=0.8, color=colors[level], alpha=0.35, edgecolor="black", linewidth=0.8, zorder=2, label=level)
                if stats["sem"] is not None:
                    ax.errorbar(at[level], stats["mean"], yerr=stats["sem"], color="black", capsize=3, elinewidth=1.1, fmt="none", zorder=3)
                for s, v in mine:
                    ax.scatter([at[level] + offsets[s]], [v], marker=shapes[s], s=34, facecolor=colors[level], edgecolor="black", linewidth=0.8, zorder=5,
                               label=s)
                values += [v for _s, v in mine] + [stats["mean"] + (stats["sem"] or 0), stats["mean"] - (stats["sem"] or 0)]
            for s in order:
                mine = [(at[level] + offsets[s], means[(s, level)]) for level in levels if (s, level) in means]
                if len(mine) > 1:
                    line, = ax.plot([x for x, _v in mine], [v for _x, v in mine], color="0.45", linewidth=0.9, zorder=4)
                    line.pyat_skip = True                              # joins an animal's own two dots, which are the data
            found = _table_of(results.comparisons_across, marker=marker, measure=measure, stratum=stratum)
            for row in found.itertuples() if len(found) else []:
                text = f"t: p {_p_text(row.p_t_adjusted)}\nperm.: p {_p_text(row.p_permutation_adjusted)}"
                pairs.append(((i, row.level_a), (i, row.level_b), text))
        else:
            for level in levels:
                rows = _table_of(here, subject=animal, level=level)
                if not len(rows):
                    continue
                rows = rows.sort_values("session")
                mean = float(rows["level_mean"].iloc[0])
                own = rows["mean"].to_numpy(float)
                ax.bar(at[level], mean, width=0.8, color=colors[level], alpha=0.35, edgecolor="black", linewidth=0.8, zorder=2, label=level)
                ax.scatter(at[level] + _spread(len(own)), own, marker=shapes[animal], s=20, facecolor=colors[level], edgecolor="black", linewidth=0.6,
                           zorder=4, label=level)
                values += [mean, *own]
            found = _table_of(results.comparisons_within, marker=marker, measure=measure, stratum=stratum, subject=animal)
            for row in found.itertuples() if len(found) else []:
                stars = api.group.significance_stars(row.p_adjusted)
                pairs.append(((i, row.level_a), (i, row.level_b), f"p {_p_text(row.p_adjusted)}" + (f" {stars}" if stars.startswith("*") else "")))
        x_of.update({(i, level): x for level, x in at.items()})
    low, high = min(values), max(values)
    span = (high - low) or 1.0
    top = high + 0.06 * span
    if pairs:
        top = _draw_brackets(ax, pairs, x_of, high + 0.07 * span, 0.17 * span)
    ax.set_ylim(low - (0.06 * span if low < 0 else 0), top + 0.04 * span)
    ax.set_xlim(-0.8, (len(clusters) - 1) * unit + len(levels) - 0.2)
    ax.set_xticks(centres)
    ax.set_xticklabels(labels, fontsize=9)
    ax.tick_params(axis="x", length=0)
    if low < 0:
        ax.axhline(0, color="black", linewidth=0.8)
    for stratum in strata[1:]:                                         # a dotted line between the strata: nothing is compared across it
        first = next(i for i, (s, _a) in enumerate(clusters) if s == stratum)
        ax.axvline(first * unit - 1, color="0.6", linewidth=0.8, linestyle=":", zorder=1)
    label = api.group.metric_labels.get(measure, measure)
    ax.set_title(label)
    ax.set_ylabel(f"{label} ({api.group.measure_units(measure, spec.signal)})")
    _style(ax)

    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch

    handles = [Patch(facecolor=colors[lv], alpha=0.55, edgecolor="black", label=lv) for lv in levels]
    handles += [Line2D([], [], linestyle="none", marker=shapes[a], markerfacecolor="white", markeredgecolor="black", label=a) for a in animals]
    fig.legend(handles=handles, loc="outside right upper", frameon=False, fontsize=9)
    correction = api.group.correction_labels.get(spec.correction, spec.correction)
    if any(animal is None for _stratum, animal in clusters):
        note = ("Dots: sessions; for all animals, each animal's mean (bar: their mean ± SEM).\n"
                f"p within an animal: permutation test of its sessions. {correction}-adjusted.\n"
                "Across animals: paired t test and sign-flip permutation.")
    else:
        note = f"Dots: sessions.\np within an animal: permutation test of its sessions. {correction}-adjusted."
    fig.supxlabel(note, fontsize=8, color="0.35")
    fig.suptitle(f"{spec.group_name}: {marker}, {spec.compare} compared")
    return fig


def _compare_panels(results, marker):
    """[(combination of the other factors, subject)] a marker's compared traces are drawn for: each animal, and the animals together where two or more have it."""
    table = _table_of(results.comparison_traces, marker=marker)
    if not len(table):
        return []
    out = []
    for stratum in _first_seen(table["stratum"]):
        here = _table_of(table, stratum=stratum)
        subjects = [s for s in _first_seen(here["subject"]) if s != api.group.all_animals]
        together = _table_of(here, subject=api.group.all_animals)
        if len(together) and int(together["n"].max()) >= 2:
            subjects.append(api.group.all_animals)
        out += [(stratum, s) for s in subjects]
    return out


def _panel_name(stratum, subject):
    """What one panel of the compared traces is called: the animal (or all of them), and the combination of the other factors if there are any."""
    name = "All animals" if subject == api.group.all_animals else subject
    return name if stratum == api.group.all_stratum else f"{name}, {stratum}"


def build_comparison_traces_figure(results, marker, stratum, subject, figure=None):
    """The mean trace of a marker in each level of the compared factor for one animal (the mean of its sessions' traces, ± SEM over sessions) or for the
    animals together (`subject` api.group.all_animals: the mean of the animals' traces, ± SEM over animals), within one combination of the other factors.
    Under the traces, a bar where time-resolved tests found two levels to differ. Every image of a marker has the same y axis, so they compare."""
    spec = results.spec
    table = _table_of(results.comparison_traces, marker=marker)
    mine = _table_of(table, stratum=stratum, subject=subject)
    if not len(mine):
        return _no_data_figure("No traces to compare for this marker.", figure)
    levels = _levels(spec)
    colors = categorical_colors(levels)
    together = subject == api.group.all_animals
    fig = _new_figure(figure, figsize=(8.0, 5.4), dpi=100, layout="constrained")
    ax = fig.subplots()
    _shade_windows(ax, spec, 0.10, 0.10, label=False)
    for level in levels:
        own = _table_of(mine, level=level)
        if not len(own):
            continue
        own = own.sort_values("time")
        count = int(own["n"].iloc[0])
        what = ("animal" if together else "session") + ("s" if count != 1 else "")
        time, value, sem = (own[name].to_numpy(float) for name in ("time", "value", "sem"))
        ax.plot(time, value, color=colors[level], linewidth=1.6, label=f"{level} ({count} {what})")
        if np.isfinite(sem).all():
            ax.fill_between(time, value - sem, value + sem, color=colors[level], alpha=0.25, linewidth=0)
    value, sem = table["value"].to_numpy(float), np.nan_to_num(table["sem"].to_numpy(float))
    ax.set_ylim(*_padded_limits([value - sem], [value + sem]))
    lines = max((len(_level_rows(results, marker, s, who)) for s, who in _compare_panels(results, marker)), default=0)
    make_room_for_bars(ax, lines)
    draw_bars(ax, _level_rows(results, marker, stratum, subject), lines)
    ax.set_title(_panel_name(stratum, subject))
    ax.set_xlabel("Time from event (s)")
    ax.set_ylabel(f"{_signal_label(spec)} (mean ± SEM)")
    _legend_below(ax)
    _style(ax)
    fig.suptitle(f"{spec.group_name}: {marker} by {spec.compare}")
    return fig


def _stratum_of(spec, rows):
    """The combination of the factors that are not compared (a region, say) that one line of sessions belongs to; None if there are none, or nothing is compared."""
    if not spec.compare:
        return None
    others = [name for name in api.group.factor_names(spec.subjects) if name != spec.compare]
    return ", ".join(str(rows[name].iloc[0]) for name in others) or None


def build_sessions_figure(results, marker, measure, stratum=None, figure=None):
    """One measure of a marker from session to session: a line per animal (and per cell of the design) through the mean of each of its sessions. With a factor
    compared the colour is its level and the shape of the points the animal, and each combination of the other factors (a region, say: `stratum`, all of them
    if None) has an image of its own, since their lines would look alike. The images of a measure share their y axis."""
    spec = results.spec
    every = _sessions_by_series(results, marker)
    series = [(s, c, g) for s, c, g in every if stratum is None or _stratum_of(spec, g) == stratum]
    if not any((g["measure"] == measure).any() for _s, _c, g in series):
        return _no_data_figure("No animal has two sessions to follow for this marker.", figure)
    animals = _first_seen(s for s, _c, _g in every)                   # (shapes and colours go by every line, so they are the same from image to image)
    shapes = {a: ANIMAL_SHAPES[i % len(ANIMAL_SHAPES)] for i, a in enumerate(animals)}
    if spec.compare:
        keys = [str(g[spec.compare].iloc[0]) for _s, _c, g in series]
        palette = categorical_colors(_levels(spec))
        names = [f"{subject}, {key}" + ("" if stratum is not None or _stratum_of(spec, g) is None else f", {_stratum_of(spec, g)}")
                 for (subject, _c, g), key in zip(series, keys)]
    else:
        keys = [cell or subject for subject, cell, _g in series]
        palette = categorical_colors(_first_seen(cell or subject for subject, cell, _g in every))
        names = [f"{subject}, {cell}" if cell else subject for subject, cell, _g in series]
    legend_rows = -(-len(names) // 3)
    fig = _new_figure(figure, figsize=(8.0, 4.8 + 0.22 * legend_rows), dpi=100, layout="constrained")
    ax = fig.subplots()
    numbers = set()
    for (subject, _cell, group), name, key in zip(series, names, keys):
        own = group[group["measure"] == measure]
        if len(own):
            numbers |= {int(v) for v in own["session"]}
            ax.plot(own["session"].to_numpy(float), own["mean"].to_numpy(float), marker=shapes[subject], markersize=6, linewidth=1.4,
                    color=palette[key], markeredgecolor="black", markeredgewidth=0.6, label=name)
    ticks = sorted(numbers)
    if len(ticks) > 12:
        ticks = ticks[::-(-len(ticks) // 12)]
    ax.set_xticks(ticks)
    shared = np.concatenate([g.loc[g["measure"] == measure, "mean"].to_numpy(float) for _s, _c, g in every])
    if np.isfinite(shared).any():
        ax.set_ylim(*_padded_limits([shared], [shared]))
    label = api.group.metric_labels.get(measure, measure)
    ax.set_title(label if stratum is None else f"{label}, {stratum}")
    ax.set_xlabel("Session")
    ax.set_ylabel(f"{label} ({api.group.measure_units(measure, spec.signal)})")
    _style(ax)
    handles, labels = ax.get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside lower center", ncol=min(len(labels) or 1, 3), frameon=False, fontsize=9)
    fig.suptitle(f"{spec.group_name}: {marker} across sessions")
    return fig


# ---------------------------------------------------------------------------
# Which images there are, and drawing one
# ---------------------------------------------------------------------------

def group_plots(results):
    """The images of a plain group, or of one cell of a design: each marker's mean trace and heatmap, each measure between the markers, and the diagnostics
    of each measure whose model was fitted."""
    traced = _markers_with_traces(results)
    out = [GroupPlot(f"traces_{m}", "traces", marker=m) for m in traced] or [GroupPlot("traces", "traces")]       # (the one that says there are none)
    out += [GroupPlot(f"heatmap_{m}", "heatmap", marker=m) for m in traced]
    out += [GroupPlot(f"measures_{k}", "measures", measure=k) for k in results.spec.metrics]
    out += [GroupPlot(f"diagnostics_{k}", "diagnostics", measure=k) for k in _fitted_measures(results)]
    return out


def design_plots(results):
    """The images a design has as a whole, [] for any other results. For each marker: each measure compared between the levels of the compared factor
    (comparison), each animal's mean traces in those levels (compare_traces), and each measure from session to session where some animal has two (sessions,
    an image for each combination of the other factors)."""
    if not _is_whole_design(results):
        return []
    spec = results.spec
    points = api.group.comparison_points(results) if spec.compare else []
    out = []
    for marker in spec.markers:
        out += [GroupPlot(f"comparison_{marker}_{k}", "comparison", marker, k) for k in spec.metrics if len(_table_of(points, marker=marker, measure=k))]
        if spec.compare:
            out += [GroupPlot(f"compare_traces_{marker}_{name}", "compare_traces", marker, panel=panel, label=name)
                    for panel in _compare_panels(results, marker) for name in [_panel_name(*panel)]]
        series = _sessions_by_series(results, marker)
        for k in spec.metrics:
            for stratum in dict.fromkeys(_stratum_of(spec, g) for _s, _c, g in series if (g["measure"] == k).any()):
                out.append(GroupPlot(f"sessions_{marker}_{k}" + (f"_{stratum}" if stratum else ""), "sessions", marker, k, label=stratum))
    return out


def build_plot(results, plot, options=None, figure=None):
    """The figure of one GroupPlot of group_plots(results) or design_plots(results). `options` (MeasuresDisplayOptions) is how a measure is drawn."""
    if plot.kind == "traces":
        return build_trace_figure(results, plot.marker, figure=figure)
    if plot.kind == "heatmap":
        return build_heatmap_figure(results, plot.marker, figure=figure)
    if plot.kind == "measures":
        return build_measures_figure(results, plot.measure, options, figure=figure)
    if plot.kind == "diagnostics":
        return build_diagnostics_figure(results, plot.measure, figure=figure)
    if plot.kind == "comparison":
        return build_comparison_figure(results, plot.marker, plot.measure, figure=figure)
    if plot.kind == "compare_traces":
        return build_comparison_traces_figure(results, plot.marker, *plot.panel, figure=figure)
    if plot.kind == "sessions":
        return build_sessions_figure(results, plot.marker, plot.measure, plot.label, figure=figure)
    raise ValueError(f"No kind of group figure {plot.kind!r}")


def build_all_figures(results, figure=None):
    """{key: Figure} for every image of this analysis — group_plots, and for a design without factors its images of sessions (design_plots). For a design
    with factors, of one of its cells (figure_sets); the images of the design as a whole are design_plots(results)."""
    if getattr(results, "cells", None):
        raise ValueError("a design with factors has figures for each cell: draw them from figure_sets(results)")
    return {plot.key: build_plot(results, plot, figure=figure) for plot in group_plots(results) + design_plots(results)}


def save_figures(figures, directory, software=None):
    """Saves every figure as PNG (300 DPI) and PDF (vector) into `directory` (created if needed),
    named figure_<key>.<ext>, and the data behind it as figure_<key>_data.csv (and figure_<key>_image_<n>.csv
    for a heatmap). `software` names the program in the files' metadata. Returns the paths written."""
    os.makedirs(directory, exist_ok=True)
    paths = []
    for name, fig in figures.items():
        stem = os.path.join(directory, f"figure_{api.outputs.safe_folder_name(name) or 'group'}")      # (a marker or an animal may be called anything)
        for ext in SAVE_FORMATS:
            path = f"{stem}.{ext}"
            render_figure(fig, path, fmt=ext, dpi=SAVE_DPI, software=software)
            paths.append(path)
        paths += write_figure_data(fig, stem)
    return paths


# ---------------------------------------------------------------------------
# From a result's tables: the figures of a group analysis that was run in another session, or in a script
# ---------------------------------------------------------------------------

def group_figure_names(results):
    """The keys of every image of these results (not of the cells of a design): group_plots and design_plots."""
    return [plot.key for plot in group_plots(results) + design_plots(results)]


def figure_from_tables(tables, parameters=None, figure=None, which=None, cell=None):
    """One figure of a group analysis, drawn from its tables: `which` names it (traces_<marker>, heatmap_<marker>, measures_<measure>,
    diagnostics_<measure>; the first marker's mean trace by default; a design's comparison_<marker>_<measure>, compare_traces_<marker>_<animal> and
    sessions_<marker>_<measure> (with _<region>, say, where the design has other factors) are of the design as a whole), `cell` the cell of a design with factors (the first by default). None if the tables
    are not a group analysis's. ValueError naming the figures, or the cells, there are if that is not one of them."""
    results = api.group.results_from_tables(tables, parameters)
    if results is None:
        return None
    whole = {plot.key: plot for plot in design_plots(results)}
    if which in whole:
        return build_plot(results, whole[which], figure=figure)
    sets = dict(figure_sets(results))
    if cell is None:
        cell = next(iter(sets))
    if cell not in sets:
        raise ValueError(f"No cell {cell!r} in this group analysis" + (f"; its cells are: {'; '.join(sets)}" if list(sets) != [""] else ": it has none"))
    results = sets[cell]
    plots = {plot.key: plot for plot in group_plots(results)}
    name = which if which is not None else next(iter(plots))
    if name in plots:
        return build_plot(results, plots[name], figure=figure)
    if name.startswith("diagnostics") and not _fitted_measures(results):
        raise NothingToPlot("This group analysis has no model diagnostics to draw (no model was fitted)")
    there = list(dict.fromkeys([*plots, *whole]))
    raise ValueError(f"No figure {name!r} for this group analysis; its figures are: {', '.join(there)}")
