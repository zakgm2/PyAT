"""
analysis/time_tests_dialog.py
-----------------------------
The modal the time-resolved tests are chosen in, for Event PETH and for a group analysis: cluster-based permutation tests, bootstrap intervals, and their
settings. Apply closes it once the library accepts what is there. What the tests do is the library's (backend `stats.time_test_defaults`,
`time_test_problems`, `event_time_tests`, and the group analysis's own); this only asks.
"""

from PyQt6.QtWidgets import QCheckBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox

from ..app.window_fit import fit_dialog_to_content, scroll_body
from ..backend import api

DEFAULT_ALPHA = 0.05


def is_on(settings):
    """Whether {setting: value} asks for a test."""
    return bool((settings or {}).get("cluster") or (settings or {}).get("bootstrap"))


def short_text(settings):
    """"cluster permutation, bootstrap", or "none": what is chosen, for a button's tooltip or a summary line."""
    chosen = [name for key, name in (("cluster", "cluster permutation"), ("bootstrap", "bootstrap intervals")) if (settings or {}).get(key)]
    return ", ".join(chosen) or "none"


def saved_in(settings, key):
    """({setting: value}, significance level) as last chosen, from the app's settings under `key`; no tests if there is nothing usable there."""
    kept = settings.get(key)
    if isinstance(kept, dict):
        tests, alpha = kept.get("tests"), kept.get("alpha", DEFAULT_ALPHA)
        if isinstance(tests, dict) and isinstance(alpha, (int, float)) and is_on(tests) and not api.stats.time_test_problems(tests, alpha):
            return dict(tests), float(alpha)
    return {}, DEFAULT_ALPHA


def keep_in(settings, key, tests, alpha):
    """Puts the choice into the app's settings (None for no tests); saving them is the caller's."""
    settings[key] = {"tests": dict(tests), "alpha": float(alpha)} if is_on(tests) else None


def parameters_of(tests, alpha):
    """The analysis parameters that ask for these tests (the analyses' time_*), or {} if none is chosen."""
    if not is_on(tests):
        return {}
    values = {**api.stats.time_test_defaults(), **tests}
    return {"time_alpha": float(alpha), **{f"time_{name}": value for name, value in values.items() if value is not None}}


def _note(text):
    label = QLabel(text)
    label.setStyleSheet("color: gray;")
    label.setWordWrap(True)
    return label


def _double(low, high, decimals, step, suffix=""):
    spin = QDoubleSpinBox()
    spin.setDecimals(decimals)
    spin.setRange(low, high)
    spin.setSingleStep(step)
    spin.setSuffix(suffix)
    return spin


def _whole(low, high, step):
    spin = QSpinBox()
    spin.setRange(low, high)
    spin.setSingleStep(step)
    spin.setGroupSeparatorShown(True)
    return spin


class TimeTestsDialog(QDialog):
    """`settings` is {setting: value} (the ones not given are their defaults); `alpha` the significance level, or None where the analysis has its own;
    `about` says what will be tested."""

    def __init__(self, parent, settings, alpha=None, about=""):
        super().__init__(parent)
        self.setWindowTitle("Time-resolved tests")
        self.defaults = api.stats.time_test_defaults()
        self.with_alpha = alpha is not None
        outer, layout, body = scroll_body(self)                     # see app/window_fit.py
        if about:
            layout.addWidget(_note(about))

        self.chk_cluster = QCheckBox("Cluster-based permutation test")
        layout.addWidget(self.chk_cluster)
        layout.addWidget(_note("Neighbouring time points beyond the point-wise threshold are joined into clusters, and each cluster is compared with the "
                               "largest one that rearranging the data gives. With few units it cannot reach significance, however large the difference."))
        self.chk_bootstrap = QCheckBox("Bootstrap interval of the mean")
        layout.addWidget(self.chk_bootstrap)
        layout.addWidget(_note("Where the interval of the mean response stays on one side of zero for long enough. Needs at least 6 units at a level of 0.05."))

        form = QFormLayout()
        self.spin_alpha = _double(0.001, 0.5, 3, 0.01)
        self.spin_cluster_p = _double(0.001, 0.5, 3, 0.01)
        self.spin_permutations = _whole(100, 1_000_000, 1000)
        self.spin_resamples = _whole(1000, 1_000_000, 1000)
        self.spin_consecutive = _double(0.0, 60.0, 2, 0.1, " s")
        self.chk_automatic = QCheckBox("Automatic")
        self.chk_automatic.setToolTip("The longer of the smoothing window and one period of the low-pass filter.")
        consecutive = QHBoxLayout()
        consecutive.addWidget(self.spin_consecutive)
        consecutive.addWidget(self.chk_automatic)
        consecutive.addStretch(1)
        self.spin_seed = _whole(0, 2_000_000_000, 1)
        if self.with_alpha:
            form.addRow("Significance level:", self.spin_alpha)
        else:
            self.spin_alpha.setParent(self)                                     # (kept, so that the rest need not ask; not shown)
            self.spin_alpha.hide()
        form.addRow("Cluster-forming p:", self.spin_cluster_p)
        form.addRow("Permutations, at most:", self.spin_permutations)
        form.addRow("Bootstrap resamples:", self.spin_resamples)
        form.addRow("Off zero for at least:", consecutive)
        form.addRow("Random seed:", self.spin_seed)
        layout.addLayout(form)

        self.problem = QLabel()
        self.problem.setStyleSheet("color: #c62828;")
        self.problem.setWordWrap(True)
        self.problem.hide()
        outer.addWidget(self.problem)
        buttons = QHBoxLayout()
        self.btn_apply = QPushButton("Apply")
        self.btn_apply.setDefault(True)
        self.btn_apply.clicked.connect(self._apply)
        self.btn_defaults = QPushButton("Reset to Defaults")
        self.btn_defaults.setToolTip("No tests, with every setting as it comes.")
        self.btn_defaults.clicked.connect(self._reset)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        for button in (self.btn_apply, self.btn_defaults, btn_cancel):
            buttons.addWidget(button)
        outer.addLayout(buttons)

        self.chk_cluster.toggled.connect(self._enable)
        self.chk_bootstrap.toggled.connect(self._enable)
        self.chk_automatic.toggled.connect(self._enable)
        self._show(settings or {}, alpha if alpha is not None else DEFAULT_ALPHA)
        fit_dialog_to_content(self, body, 520)

    def _show(self, settings, alpha):
        values = {**self.defaults, **settings}
        self.chk_cluster.setChecked(bool(values["cluster"]))
        self.chk_bootstrap.setChecked(bool(values["bootstrap"]))
        self.spin_alpha.setValue(alpha)
        self.spin_cluster_p.setValue(values["cluster_p"])
        self.spin_permutations.setValue(values["permutations"])
        self.spin_resamples.setValue(values["resamples"])
        self.chk_automatic.setChecked(values["consecutive_s"] is None)
        self.spin_consecutive.setValue(0.5 if values["consecutive_s"] is None else values["consecutive_s"])
        self.spin_seed.setValue(values["seed"])
        self._enable()

    def _enable(self, *_):
        cluster, bootstrap = self.chk_cluster.isChecked(), self.chk_bootstrap.isChecked()
        for widget in (self.spin_cluster_p, self.spin_permutations):
            widget.setEnabled(cluster)
        for widget in (self.spin_resamples, self.chk_automatic):
            widget.setEnabled(bootstrap)
        self.spin_consecutive.setEnabled(bootstrap and not self.chk_automatic.isChecked())
        for widget in (self.spin_alpha, self.spin_seed):
            widget.setEnabled(cluster or bootstrap)
        if hasattr(self, "problem"):
            self.problem.hide()

    def _reset(self):
        self._show({}, DEFAULT_ALPHA)

    def values(self):
        """({setting: value} of what differs from the defaults, the significance level or None where it is not asked for)."""
        chosen = {"cluster": self.chk_cluster.isChecked(), "bootstrap": self.chk_bootstrap.isChecked(),
                  "cluster_p": round(self.spin_cluster_p.value(), 3), "permutations": self.spin_permutations.value(),
                  "resamples": self.spin_resamples.value(),
                  "consecutive_s": None if self.chk_automatic.isChecked() else round(self.spin_consecutive.value(), 2), "seed": self.spin_seed.value()}
        settings = {name: value for name, value in chosen.items() if value != self.defaults[name]}
        if not is_on(settings):
            settings = {}                                                       # (settings of a test that is not made are not kept)
        return settings, round(self.spin_alpha.value(), 3) if self.with_alpha else None

    def _apply(self):
        settings, alpha = self.values()
        wrong = api.stats.time_test_problems(settings, DEFAULT_ALPHA if alpha is None else alpha)
        if wrong:
            self.problem.setText(" ".join(wrong))
            self.problem.show()
            return
        self.accept()
