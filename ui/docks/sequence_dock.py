"""
sequence_dock.py — Blockly placeholder + JSON preview/editor.

The Blockly block editor is still a PLACEHOLDER (a styled QLabel).
Authoring happens in the JSON editor below, which validates against
``contracts/schemas/sequence.schema.json`` on Apply.

NOTE: the placeholder was originally a QWebEngineView stub. An embedded
Chromium composites into its own NATIVE child window; on hosts with a
shaky GPU/Wayland stack (GBM/EGL fallback, "Compositor returned null
texture") that native window lags Qt reparenting/resizes and ghosts —
observed as cascading/flashing windows. A static note needs no browser;
when the real Blockly view lands, bring QWebEngineView back behind a
feature flag and consider QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu as
the fallback for such hosts.
"""

from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (QDockWidget, QFileDialog, QHBoxLayout, QLabel,
                             QPlainTextEdit, QPushButton, QSplitter,
                             QVBoxLayout, QWidget)
from PyQt6.QtCore import Qt

from ui import theme
from ui.schemas import validation_errors

_PLACEHOLDER_RICH_TEXT = (
    "<div style='text-align: center;'>"
    "<h2 style='margin-bottom: 6px;'>Blockly block editor</h2>"
    "<p>Phase 2 — this view will host the Blockly workspace.<br>"
    "For now, author sequences in the JSON editor below.</p></div>"
)


class SequenceDock(QDockWidget):
    sequence_changed = pyqtSignal(dict)  # valid sequence applied/loaded

    def __init__(self, sequences_dir: Path,
                 parent: QWidget | None = None) -> None:
        super().__init__("Sequence", parent)
        self.setObjectName("sequence_dock")
        self._sequences_dir = Path(sequences_dir)
        self._sequence: dict | None = None

        body = QWidget()
        outer = QVBoxLayout(body)
        splitter = QSplitter(Qt.Orientation.Vertical)

        # ---- Blockly placeholder (plain widget — see module docstring) ----
        self._blockly = QLabel(_PLACEHOLDER_RICH_TEXT)
        self._blockly.setTextFormat(Qt.TextFormat.RichText)
        self._blockly.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._blockly.setWordWrap(True)
        self._blockly.setStyleSheet(
            f"color: {theme.TEXT_MUTED}; background: {theme.BG_PANEL};"
            f" border: 1px dashed {theme.BORDER}; border-radius: 8px;")
        splitter.addWidget(self._blockly)

        # ---- JSON preview / editor ---------------------------------------
        editor_holder = QWidget()
        editor_layout = QVBoxLayout(editor_holder)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        self._editor = QPlainTextEdit()
        self._editor.setPlaceholderText(
            "Sequence JSON (sequence.schema.json) …")
        font = self._editor.font()
        font.setFamily("monospace")
        self._editor.setFont(font)
        editor_layout.addWidget(self._editor)
        self._status = QLabel("no sequence loaded")
        self._status.setWordWrap(True)
        editor_layout.addWidget(self._status)
        splitter.addWidget(editor_holder)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        outer.addWidget(splitter)

        buttons = QHBoxLayout()
        load_btn = QPushButton("Load…")
        load_btn.clicked.connect(self._on_load)
        apply_btn = QPushButton("Validate && Apply")
        apply_btn.clicked.connect(self._on_apply)
        save_btn = QPushButton("Save")
        save_btn.clicked.connect(self._on_save)
        for b in (load_btn, apply_btn, save_btn):
            buttons.addWidget(b)
        outer.addLayout(buttons)

        self.setWidget(body)

    # ------------------------------------------------------------------

    def current_sequence(self) -> dict | None:
        return json.loads(json.dumps(self._sequence)) if self._sequence else None

    def load_sequence(self, sequence: dict) -> None:
        """Programmatic load of an already-validated sequence dict."""
        self._sequence = sequence
        self._editor.setPlainText(json.dumps(sequence, indent=2))
        self._set_status_ok()
        self.sequence_changed.emit(self.current_sequence())

    # ------------------------------------------------------------------

    def _set_status_ok(self) -> None:
        name = self._sequence.get("name", "?") if self._sequence else "?"
        rev = self._sequence.get("revision", "?") if self._sequence else "?"
        self._status.setText(f"valid: {name!r} rev {rev}")
        self._status.setStyleSheet(f"color: {theme.OK};")

    def _set_status_error(self, message: str) -> None:
        self._status.setText(message)
        self._status.setStyleSheet(f"color: {theme.DANGER};")

    def _on_load(self) -> None:
        self._sequences_dir.mkdir(parents=True, exist_ok=True)
        path, _ = QFileDialog.getOpenFileName(
            self, "Load sequence", str(self._sequences_dir), "JSON (*.json)")
        if not path:
            return
        try:
            sequence = json.loads(Path(path).read_text())
        except (OSError, json.JSONDecodeError) as exc:
            self._set_status_error(f"cannot read: {exc}")
            return
        errors = validation_errors(sequence, "sequence.schema.json")
        if errors:
            self._editor.setPlainText(json.dumps(sequence, indent=2))
            self._set_status_error(f"schema violation: {errors[0]}")
            return
        self.load_sequence(sequence)

    def _on_apply(self) -> None:
        try:
            sequence = json.loads(self._editor.toPlainText())
        except json.JSONDecodeError as exc:
            self._set_status_error(f"not JSON: {exc}")
            return
        errors = validation_errors(sequence, "sequence.schema.json")
        if errors:
            self._set_status_error(f"schema violation: {errors[0]}")
            return
        self._sequence = sequence
        self._set_status_ok()
        self.sequence_changed.emit(self.current_sequence())

    def _on_save(self) -> None:
        if self._sequence is None:
            self._set_status_error("nothing valid to save — Apply first")
            return
        self._sequences_dir.mkdir(parents=True, exist_ok=True)
        path = self._sequences_dir / f"{self._sequence['sequence_id']}.json"
        path.write_text(json.dumps(self._sequence, indent=2))
        self._status.setText(f"saved {path.name}")
