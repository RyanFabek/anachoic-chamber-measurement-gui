"""
run_config_dialog.py — pre-run configuration: bench profile selection +
operator note (lands in run.json ``operator_note`` / queue item).
"""

from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox,
                             QFormLayout, QLabel, QPlainTextEdit, QWidget)

from ui.schemas import validation_errors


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

        self._warning = QLabel("")
        self._warning.setStyleSheet("color: #ed4014;")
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
