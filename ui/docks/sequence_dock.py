"""
sequence_dock.py — Blockly placeholder + JSON preview/editor.

Phase 1: the Blockly block editor is a QWebEngineView STUB (placeholder
page). When PyQt6-WebEngine is missing the dock degrades gracefully to a
plain label, and authoring happens in the JSON editor below, which
validates against ``contracts/schemas/sequence.schema.json`` on Apply.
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

try:  # optional dependency; degrade to a plain placeholder widget
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    _HAVE_WEBENGINE = True
except ImportError:  # pragma: no cover
    _HAVE_WEBENGINE = False

_PLACEHOLDER_HTML = f"""
<html><body style="font-family: sans-serif; color: {theme.TEXT_MUTED};
                   background: {theme.BG_PANEL};
                   display: flex; align-items: center; justify-content: center;">
  <div style="text-align: center;">
    <h2>Blockly block editor</h2>
    <p>Phase 2 — this view will host the Blockly workspace.<br>
       For now, author sequences in the JSON editor below.</p>
  </div>
</body></html>
"""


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

        # ---- Blockly stub (QWebEngineView when available) ----------------
        if _HAVE_WEBENGINE:
            self._blockly = QWebEngineView()
            self._blockly.setHtml(_PLACEHOLDER_HTML)
        else:
            self._blockly = QLabel(
                "Blockly editor (Phase 2) — PyQt6-WebEngine not installed;\n"
                "author sequences in the JSON editor below.")
            self._blockly.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._blockly.setStyleSheet(
                f"color: {theme.TEXT_MUTED}; font-style: italic;")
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
