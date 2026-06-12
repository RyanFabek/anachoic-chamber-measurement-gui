"""
results_dock.py — browse completed runs, view rows, re-render plots,
export data.

Reads ``runs/<run_id>/run.json`` (run_record.schema.json) AT REST — the
only file-level coupling to the executor permitted by the contract — and
``data.csv`` selecting columns BY NAME via the run record's
``data_manifest.columns`` (readers never use positional access).
"""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QDockWidget, QFileDialog, QHBoxLayout, QLabel,
                             QListWidget, QListWidgetItem, QPushButton,
                             QSplitter, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)

_NUMERIC_FIELDS = {"az_deg", "el_deg", "freq_hz", "source_power_dbm",
                   "value", "step_index"}


def _coerce(field: str, raw: str):
    """CSV cell -> canonical row value (empty = null per the contract)."""
    if raw == "":
        return None
    if field == "overdriven":
        return raw.strip().lower() in ("true", "1", "yes")
    if field in _NUMERIC_FIELDS:
        try:
            return int(raw) if field == "step_index" else float(raw)
        except ValueError:
            return None
    return raw


class ResultsDock(QDockWidget):
    #: rows of a selected run, as canonical row dicts, for plot re-render
    replay_rows = pyqtSignal(list)

    def __init__(self, runs_dir: Path, parent: QWidget | None = None) -> None:
        super().__init__("Results", parent)
        self.setObjectName("results_dock")
        self._runs_dir = Path(runs_dir)
        self._current_run: dict | None = None
        self._current_dir: Path | None = None
        self._rows: list[dict] = []

        body = QWidget()
        outer = QVBoxLayout(body)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self._run_list = QListWidget()
        self._run_list.currentItemChanged.connect(self._on_run_picked)
        left_layout.addWidget(self._run_list)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh_runs)
        left_layout.addWidget(refresh_btn)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self._summary = QLabel("select a run")
        self._summary.setWordWrap(True)
        right_layout.addWidget(self._summary)
        self._table = QTableWidget()
        self._table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers)
        right_layout.addWidget(self._table)
        buttons = QHBoxLayout()
        self._replot_btn = QPushButton("Re-render plots")
        self._replot_btn.clicked.connect(self._on_replot)
        self._replot_btn.setEnabled(False)
        self._export_btn = QPushButton("Export CSV…")
        self._export_btn.clicked.connect(self._on_export)
        self._export_btn.setEnabled(False)
        buttons.addWidget(self._replot_btn)
        buttons.addWidget(self._export_btn)
        right_layout.addLayout(buttons)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 2)

        outer.addWidget(splitter)
        self.setWidget(body)
        self.refresh_runs()

    # ------------------------------------------------------------------

    def attach_router(self, router) -> None:
        # A run_summary event means a run just finished — refresh the list.
        router.run_summary.connect(lambda _e: self.refresh_runs())

    def refresh_runs(self) -> None:
        self._run_list.clear()
        if not self._runs_dir.exists():
            return
        run_dirs = sorted((d for d in self._runs_dir.iterdir()
                           if (d / "run.json").exists()), reverse=True)
        for run_dir in run_dirs:
            try:
                record = json.loads((run_dir / "run.json").read_text())
            except (OSError, json.JSONDecodeError):
                continue
            label = (f"{record.get('run_id', run_dir.name)}  "
                     f"[{record.get('status', '?')}]  "
                     f"{record.get('sequence', {}).get('name', '')}")
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, str(run_dir))
            self._run_list.addItem(item)

    # ------------------------------------------------------------------

    def _on_run_picked(self, item: QListWidgetItem | None,
                       _prev=None) -> None:
        if item is None:
            return
        run_dir = Path(item.data(Qt.ItemDataRole.UserRole))
        try:
            record = json.loads((run_dir / "run.json").read_text())
        except (OSError, json.JSONDecodeError) as exc:
            self._summary.setText(f"cannot read run.json: {exc}")
            return
        self._current_run = record
        self._current_dir = run_dir
        manifest = record.get("data_manifest", {})
        timing = record.get("timing", {})
        self._summary.setText(
            f"<b>{record.get('run_id')}</b> — {record.get('status')}<br>"
            f"sequence: {record.get('sequence', {}).get('name', '?')} "
            f"rev {record.get('sequence', {}).get('revision', '?')}<br>"
            f"rows: {manifest.get('row_count', '?')} · "
            f"started: {timing.get('started_at') or '—'} · "
            f"ended: {timing.get('ended_at') or '—'}<br>"
            f"note: {record.get('operator_note', '')}")
        self._load_rows(run_dir, manifest)

    def _load_rows(self, run_dir: Path, manifest: dict) -> None:
        self._rows = []
        columns = list(manifest.get("columns", []))
        rows_file = run_dir / manifest.get("rows_file", "data.csv")
        if rows_file.exists():
            with rows_file.open(newline="") as fh:
                # DictReader = select-by-name (the frozen rule for readers)
                for raw in csv.DictReader(fh):
                    self._rows.append(
                        {col: _coerce(col, raw.get(col, ""))
                         for col in (columns or raw.keys())})
        self._fill_table(columns or
                         (list(self._rows[0].keys()) if self._rows else []))
        has_rows = bool(self._rows)
        self._replot_btn.setEnabled(has_rows)
        self._export_btn.setEnabled(rows_file.exists())

    def _fill_table(self, columns: list[str]) -> None:
        self._table.clear()
        self._table.setColumnCount(len(columns))
        self._table.setHorizontalHeaderLabels(columns)
        self._table.setRowCount(len(self._rows))
        for r, row in enumerate(self._rows):
            for c, col in enumerate(columns):
                value = row.get(col)
                self._table.setItem(
                    r, c, QTableWidgetItem("" if value is None else str(value)))

    # ------------------------------------------------------------------

    def _on_replot(self) -> None:
        if self._rows:
            self.replay_rows.emit([dict(r) for r in self._rows])

    def _on_export(self) -> None:
        if self._current_dir is None or self._current_run is None:
            return
        manifest = self._current_run.get("data_manifest", {})
        src = self._current_dir / manifest.get("rows_file", "data.csv")
        target, _ = QFileDialog.getSaveFileName(
            self, "Export data.csv",
            f"{self._current_run.get('run_id', 'run')}.csv", "CSV (*.csv)")
        if target:
            shutil.copyfile(src, target)
