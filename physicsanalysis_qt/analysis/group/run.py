"""
analysis/group/run.py
-----------------------
The app's side of running a group analysis: ask the analysis engine to run it (with a progress toast),
and open the results when it finishes. The analysis itself — loading each recording, cutting and
measuring its trials, fitting the models, writing the tables, the report and the record — is
PyATCLI's group.run operation, which is headless and never draws, so a script can repeat any run from the
analysis_settings.json saved next to its results (`python -m PyATCLI group run`). The figures are the app's:
it draws them from the tables and saves them beside them (PNG and PDF, each with the data behind it).

The engine writes everything to the group's folder and hands the tables back as CSV files; the results
dialog needs them as a GroupResults to draw its figures from and to let the person restyle them, so they
are read and put back together here (the library's group.results_from_tables, through the backend).
Every plot is a figure of its own, so there are many: they are drawn and saved one at a time, with a
progress toast. A design with factors has figures for each of its cells; they are saved in a folder per
cell inside the group's.

Nothing here touches a widget except start_group_run's callbacks.
"""

import os

from ... import __version__
from ...backend import api
from ... import figures
from ...backend.tables import read_tables
from ...export.outputs import safe_folder_name
from ...app import errorlog
from ...app.background import run_engine
from ...app.toasts import ProgressToast, show_error, show_window_toast
from ...ui.workspace import present


def results_from_tables(frames, spec, notes, software, files):
    """The GroupResults for a group's tables ({name: DataFrame}) and the settings they were made with, with the notes and the software the
    analysis reported (which no table holds) and the files it wrote."""
    results = api.group.results_from_tables(frames, spec, notes=notes, software=software)
    if results is None:
        raise ValueError("these are not the tables of a group analysis: there are no mean traces or subject means to show")
    results.files = list(files)
    return results


def results_from_answer(answer):
    """The GroupResults a group.run answer describes: its tables read from the files the engine wrote."""
    return results_from_tables(read_tables(answer["table_data"]), answer["spec"], answer["note_records"], answer["software"], answer["files"])


def cell_folders(cells):
    """{cell: the folder inside the group's that its figures go in} for the cells of a design ("" for a group without factors: the group's folder)."""
    out, used = {}, set()
    for cell in cells:
        name = (safe_folder_name(cell) or "cell") if cell else ""
        candidate, number = name, 2
        while candidate.lower() in used:
            candidate, number = f"{name} ({number})", number + 1
        used.add(candidate.lower())
        out[cell] = candidate
    return out


def save_group_figures(figure_sets, group_dir, progress=None):
    """Draws and saves every figure of a run ([(folder inside the group's, results, [figures.GroupPlot])], as the results window lists them), each as the
    window first draws it, beside the tables the engine wrote. `progress(done, total)` is told before each one and after the last. Returns the files written
    (without the ones that could not be: the analysis itself has finished, and the window still shows them)."""
    jobs = [(folder, results, plot) for folder, results, plots in figure_sets for plot in plots]
    files = []
    for done, (folder, results, plot) in enumerate(jobs):
        if progress:
            progress(done, len(jobs))
        try:
            drawn = {plot.key: figures.build_plot(results, plot)}
            files += figures.save_figures(drawn, os.path.join(group_dir, folder) if folder else group_dir, software=f"PyAT {__version__}")
        except Exception:                                              # noqa: BLE001 — a full disk or a locked file must not lose the results
            errorlog.error("Could not save a figure of the group analysis", exc_info=True)
    if progress:
        progress(len(jobs), len(jobs))
    return files


def _save_with_progress(ctx, figure_sets, group_dir):
    toast = ProgressToast(ctx, "Saving the figures", pump=True)
    toast.start()
    try:
        return save_group_figures(figure_sets, group_dir, lambda done, total: toast.update(done / max(total, 1), f"{done} of {total}"))
    finally:
        toast.finish()


def start_group_run(ctx, spec, group_dir, scans=()):
    """Run the analysis in the engine (with a progress toast) and open the results when it finishes. The engine saves the settings first
    (analysis_settings.json in `group_dir`, with the digests of the `scans` the wizard was set up from), so a run that fails still leaves
    them."""
    errorlog.action("group_analysis_started", n_subjects=len({s["subject"] for s in spec.subjects}), n_recordings=len(spec.subjects), n_markers=len(spec.markers),
                    n_measures=len(spec.metrics), regression_method=spec.regression_method, signal=spec.signal, time_tests=sorted(spec.time_tests))

    def _on_success(answer):
        from .results_dialog import GroupResultsDialog
        try:
            results = results_from_answer(answer)
        except Exception as e:                                          # noqa: BLE001 — a table that cannot be read back is the run's failure
            _on_error(str(e))
            return
        dialog = GroupResultsDialog(ctx.win, ctx, results, group_dir)
        results.files += _save_with_progress(ctx, dialog.figure_sets(), group_dir)
        n_notes = sum(1 for n in results.notes if n["level"] == "warning")
        errorlog.action("group_analysis_finished", n_files=len(results.files), n_warnings=n_notes)
        show_window_toast(ctx, f"Group analysis finished: results saved in {group_dir}"
                               + (f" ({n_notes} warning{'s' if n_notes != 1 else ''}, see the report)" if n_notes else ""),
                          duration=6000)
        present(ctx, dialog, "Group results", recording=False)

    def _on_error(msg):
        show_error(ctx, f"The group analysis could not be completed:\n{msg}\n\nYour settings are saved in "
                        f"{os.path.join(group_dir, 'analysis_settings.json')}.")

    run_engine(ctx, "group.run", {"settings": spec.to_dict(), "out": group_dir, "tables": "files",
                                  "write_settings": True, "scans": list(scans)},
               _on_success, _on_error, label="Group analysis")
