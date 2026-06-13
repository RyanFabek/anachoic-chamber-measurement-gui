"""
run_config_dialog.py — pre-run configuration: bench profile selection +
operator note (lands in run.json ``operator_note`` / queue item) +
pre-flight overrides (v1.1, C-14: constructor-supplied check_ids for the
DIRECT-run path; mock-bench only; the QueueRunner passes none).
"""

from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                             QFormLayout, QGroupBox, QLabel, QPlainTextEdit,
                             QVBoxLayout, QWidget)

from ui import theme
from ui.schemas import validation_errors

#: The pre-flight check registry (executor_events.md § Pre-flight registry).
#: ``ping.<role>`` is role-parameterized: when checked it expands to one
#: concrete ``ping.<role>`` id per role in the selected profile (unknown
#: check_ids fail pre-flight — typo protection, C-14).
_REGISTRY_CHECK_IDS = (
    "ping.<role>",
    "rf.off_at_start",
    "rf.ambient",
    "positioner.limits",
    "positioner.velocity",
    "sequence.rf_paired",
    "sequence.hw_compatible",
    "trigger.count",
)

_MOCK_ONLY_TOOLTIP = "overrides are mock-bench only (C-14)"


class RunConfigDialog(QDialog):
    def __init__(self, profiles_dir: Path,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Run configuration")
        self._profiles_dir = Path(profiles_dir)
        self._profiles: dict[str, dict] = {}

        form = QFormLayout(self)
        self._profile_combo = QComboBox()
        self._load_profiles()
        form.addRow("Bench profile:", self._profile_combo)

        self._note = QPlainTextEdit()
        self._note.setPlaceholderText("Operator note (AUT serial, pol, …)")
        form.addRow("Operator note:", self._note)

        # --- C-14 pre-flight overrides (direct-run path only) -------------
        self._override_group = QGroupBox(
            "Pre-flight overrides (mock bench only, C-14)")
        box_layout = QVBoxLayout(self._override_group)
        self._override_boxes: dict[str, QCheckBox] = {}
        for check_id in _REGISTRY_CHECK_IDS:
            box = QCheckBox(check_id)
            box.setToolTip(
                "the check still RUNS; its result is recorded as "
                "'overridden' in run_record.preflight (C-14)")
            box_layout.addWidget(box)
            self._override_boxes[check_id] = box
        form.addRow(self._override_group)
        self._profile_combo.currentTextChanged.connect(
            self._update_override_gate)
        self._update_override_gate()

        self._warning = QLabel("")
        self._warning.setStyleSheet(f"color: {theme.DANGER};")
        form.addRow(self._warning)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        if not self._profiles:
            self._warning.setText(
                f"no valid profiles found in {self._profiles_dir}")

    # ------------------------------------------------------------------

    def _load_profiles(self) -> None:
        if not self._profiles_dir.exists():
            return
        for path in sorted(self._profiles_dir.glob("*.json")):
            try:
                profile = json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            if validation_errors(profile, "bench_profile.schema.json"):
                continue  # skip contract-violating profiles
            self._profiles[profile["profile_name"]] = profile
            self._profile_combo.addItem(profile["profile_name"])

    def selected_profile(self) -> dict | None:
        name = self._profile_combo.currentText()
        return self._profiles.get(name)

    def operator_note(self) -> str:
        return self._note.toPlainText().strip()

    # ------------------------------------------------------------------
    # C-14 overrides
    # ------------------------------------------------------------------

    @staticmethod
    def _all_mock(profile: dict | None) -> bool:
        instruments = (profile or {}).get("instruments", {})
        return bool(instruments) and all(
            cfg.get("mock") for cfg in instruments.values())

    def _update_override_gate(self, _text: str = "") -> None:
        """Overrides are permitted ONLY when every instrument in the
        selected profile has mock=true (C-14 — supplying them on a real
        bench fails pre-flight loudly, so the UI gates them up front)."""
        allowed = self._all_mock(self.selected_profile())
        self._override_group.setEnabled(allowed)
        if allowed:
            self._override_group.setToolTip(
                "all-mock bench: overridden checks still run and are "
                "recorded as 'overridden' (C-14)")
        else:
            self._override_group.setToolTip(_MOCK_ONLY_TOOLTIP)
            for box in self._override_boxes.values():
                box.setChecked(False)

    def preflight_overrides(self) -> list[str]:
        """check_ids to pass as ``preflight_overrides`` to RunEngine
        construction on the DIRECT-run path (C-14). Empty unless the
        selected profile is all-mock. ``ping.<role>`` expands to the
        concrete roles of the selected profile."""
        if not self._override_group.isEnabled():
            return []
        profile = self.selected_profile() or {}
        selected: list[str] = []
        for check_id, box in self._override_boxes.items():
            if not box.isChecked():
                continue
            if check_id == "ping.<role>":
                selected.extend(
                    f"ping.{role}" for role in profile.get("instruments", {}))
            else:
                selected.append(check_id)
        return selected
