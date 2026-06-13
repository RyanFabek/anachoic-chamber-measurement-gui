"""
instruments_dock.py — one card per bench-profile role.

Each card shows: role + driver, connection status, mock/hardware toggle
(writes the profile, does NOT reconnect — the operator reconnects
explicitly), identity readout when connected, a driver-specific quirks
footer, and Connect/Disconnect buttons.

Concrete drivers are NEVER imported here. Instances come from
``instruments.factory.create_instrument(role, config)`` and are used
through the ``contracts/interfaces.py`` ABC surface only.

NOTE (contract friction, reported to lead): the Instrument ABC exposes no
``*IDN?`` accessor — only ``name`` and ``ping()``. The identity line shows
``instrument.name`` (or a duck-typed ``idn`` attribute when an adapter
happens to provide one).

Quirk footers (encode the landmines so operators see them):
  * fieldfox — POST_SAVE_SLEEP_S (driver-internal post-save delay, C-10)
  * ele_ipc  — 3 s keep-alive required (serviced inside the driver, C-06)
  * srm3006  — semicolon terminator
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDockWidget, QFrame,
                             QHBoxLayout, QLabel, QPushButton, QScrollArea,
                             QVBoxLayout, QWidget)

from ui import theme
from ui.schemas import validation_errors

#: driver key -> quirks footer text builder(options dict)
_QUIRKS = {
    "fieldfox": lambda opts: (
        f"POST_SAVE_SLEEP_S = {opts.get('post_save_sleep_s', '(driver default)')}"
        " — no *OPC on datalog save; delay lives in the driver (C-10)"),
    "ele_ipc": lambda opts: "3 s keep-alive required (serviced in driver, C-06)",
    "srm3006": lambda opts: "semicolon terminator; overdriven flag propagates",
    "smu200a": lambda opts: "reset = *RST + *OPC?; RF on/off verified (C-04/05)",
}

_STATUS_STYLE = {
    "disconnected": f"color: {theme.TEXT_MUTED};",
    "connected": f"color: {theme.OK}; font-weight: bold;",
    "error": f"color: {theme.DANGER}; font-weight: bold;",
}


class _InstrumentCard(QFrame):
    status_changed = pyqtSignal(str, str)   # role, status
    mock_toggled = pyqtSignal(str, bool)    # role, mock
    #: emitted BEFORE the session is torn down so borrowers (positioner
    #: dock) can quiesce their I/O worker while the session is still valid
    about_to_disconnect = pyqtSignal(str)   # role

    def __init__(self, role: str, config: dict, factory,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._role = role
        self._config = config          # shared with the dock's profile dict
        self._factory = factory
        self._instrument = None
        self._status = "disconnected"

        layout = QVBoxLayout(self)
        title = QLabel(f"<b>{role}</b> — {config.get('driver', '?')}")
        layout.addWidget(title)

        self._status_label = QLabel("disconnected")
        layout.addWidget(self._status_label)

        self._idn_label = QLabel("identity: —")
        self._idn_label.setWordWrap(True)
        layout.addWidget(self._idn_label)

        self._mock_box = QCheckBox("Use mock (takes effect on next connect)")
        self._mock_box.setChecked(bool(config.get("mock", False)))
        self._mock_box.toggled.connect(self._on_mock_toggled)
        layout.addWidget(self._mock_box)

        quirk = _QUIRKS.get(config.get("driver", ""))
        if quirk:
            footer = QLabel(quirk(dict(config.get("options") or {})))
            footer.setWordWrap(True)
            footer.setStyleSheet(
                f"color: {theme.WARN}; font-size: 11px; font-style: italic;")
            layout.addWidget(footer)

        buttons = QHBoxLayout()
        self._connect_btn = QPushButton("Connect")
        self._connect_btn.clicked.connect(self._on_connect)
        self._disconnect_btn = QPushButton("Disconnect")
        self._disconnect_btn.clicked.connect(self._on_disconnect)
        self._disconnect_btn.setEnabled(False)
        buttons.addWidget(self._connect_btn)
        buttons.addWidget(self._disconnect_btn)
        layout.addLayout(buttons)
        self._apply_status("disconnected")

    # ------------------------------------------------------------------

    @property
    def role(self) -> str:
        return self._role

    @property
    def instrument(self):
        return self._instrument

    def _apply_status(self, status: str, detail: str = "") -> None:
        self._status = status
        text = status if not detail else f"{status} — {detail}"
        self._status_label.setText(text)
        self._status_label.setStyleSheet(_STATUS_STYLE.get(status, ""))
        self._connect_btn.setEnabled(status != "connected")
        self._disconnect_btn.setEnabled(status == "connected")
        self.status_changed.emit(self._role, status)

    def _on_mock_toggled(self, checked: bool) -> None:
        # Writes the profile; deliberately does NOT reconnect.
        self._config["mock"] = bool(checked)
        self.mock_toggled.emit(self._role, bool(checked))

    def _on_connect(self) -> None:
        self._on_disconnect()
        try:
            self._instrument = self._factory(self._role, dict(self._config))
            self._instrument.connect()
            alive = self._instrument.ping()
            if not alive:
                raise ConnectionError("ping() returned False after connect")
            # ABC has no *IDN? accessor (see module docstring); duck-type
            # an `idn` attribute, else fall back to the stable name.
            idn = getattr(self._instrument, "idn", None) or \
                getattr(self._instrument, "name", "?")
            self._idn_label.setText(f"identity: {idn}")
            self._apply_status("connected")
        except Exception as exc:  # noqa: BLE001 — show, never crash the dock
            self._instrument = None
            self._idn_label.setText("identity: —")
            self._apply_status("error", f"{type(exc).__name__}: {exc}")

    def _on_disconnect(self) -> None:
        if self._instrument is not None:
            # Quiesce borrowers FIRST: a borrower's worker thread may be
            # mid blocking I/O on this very session; closing it under
            # that I/O is the forbidden concurrent-session pattern. The
            # pre-teardown signal lets them abort + drain + join while
            # the session is still valid.
            self.about_to_disconnect.emit(self._role)
            self._instrument.disconnect()  # contract: must not raise
            self._instrument = None
        self._idn_label.setText("identity: —")
        self._apply_status("disconnected")


class InstrumentsDock(QDockWidget):
    """Bench profile editor + per-role connection cards."""

    profile_changed = pyqtSignal(dict)            # full profile snapshot
    role_status_changed = pyqtSignal(str, str)    # role, status (for pills)
    #: pre-teardown notification: the role's session is ABOUT to be
    #: closed (still valid when this fires) — borrowers must stop their
    #: I/O workers synchronously in this signal before returning
    role_disconnecting = pyqtSignal(str)          # role

    def __init__(self, profiles_dir: Path,
                 instrument_factory=None,
                 parent: QWidget | None = None) -> None:
        super().__init__("Instruments", parent)
        self.setObjectName("instruments_dock")
        self._profiles_dir = Path(profiles_dir)
        if instrument_factory is None:
            from instruments.factory import create_instrument
            instrument_factory = create_instrument
        self._factory = instrument_factory
        self._profile: dict | None = None
        self._cards: dict[str, _InstrumentCard] = {}

        body = QWidget()
        # Floor below which the profile chooser + cards become unreadable;
        # the stock layout widths live in MainWindow._apply_default_dock_sizes.
        body.setMinimumWidth(340)
        outer = QVBoxLayout(body)

        chooser = QHBoxLayout()
        chooser.addWidget(QLabel("Profile:"))
        self._profile_combo = QComboBox()
        self._profile_combo.currentTextChanged.connect(self._on_profile_pick)
        chooser.addWidget(self._profile_combo, stretch=1)
        reload_btn = QPushButton("Reload")
        reload_btn.clicked.connect(self.refresh_profiles)
        chooser.addWidget(reload_btn)
        save_btn = QPushButton("Save")
        save_btn.clicked.connect(self.save_profile)
        chooser.addWidget(save_btn)
        outer.addLayout(chooser)

        self._cards_holder = QWidget()
        self._cards_layout = QVBoxLayout(self._cards_holder)
        self._cards_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self._cards_holder)
        outer.addWidget(scroll)

        self.setWidget(body)
        self.refresh_profiles()

    # ------------------------------------------------------------------
    # Profile management (bench_profile.schema.json)
    # ------------------------------------------------------------------

    def refresh_profiles(self) -> None:
        current = self._profile_combo.currentText()
        self._profile_combo.blockSignals(True)
        self._profile_combo.clear()
        names = sorted(p.stem for p in self._profiles_dir.glob("*.json"))
        self._profile_combo.addItems(names)
        self._profile_combo.blockSignals(False)
        if current in names:
            self._profile_combo.setCurrentText(current)
        elif names:
            self._profile_combo.setCurrentText(names[0])
            self._on_profile_pick(names[0])

    def _on_profile_pick(self, name: str) -> None:
        if not name:
            return
        path = self._profiles_dir / f"{name}.json"
        try:
            profile = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            return
        errors = validation_errors(profile, "bench_profile.schema.json")
        if errors:
            # Refuse to load a profile that violates the contract.
            self._set_profile(None)
            return
        self._set_profile(profile)

    def load_profile(self, profile: dict) -> None:
        """Programmatic load (e.g. from the queue dock / run config)."""
        self._set_profile(copy.deepcopy(profile))

    def _set_profile(self, profile: dict | None) -> None:
        self.disconnect_all()
        for card in self._cards.values():
            card.setParent(None)
            card.deleteLater()
        self._cards.clear()
        self._profile = profile
        if profile is None:
            # Tell dependents (positioner dock axis rows) that there is no
            # profile any more — otherwise they keep showing stale state.
            self.profile_changed.emit({})
            return
        for role, config in profile.get("instruments", {}).items():
            card = _InstrumentCard(role, config, self._factory)
            card.status_changed.connect(self.role_status_changed)
            card.about_to_disconnect.connect(self.role_disconnecting)
            card.mock_toggled.connect(self._on_card_mock_toggled)
            self._cards_layout.insertWidget(
                self._cards_layout.count() - 1, card)
            self._cards[role] = card
            self.role_status_changed.emit(role, "disconnected")
        self.profile_changed.emit(copy.deepcopy(profile))

    def _on_card_mock_toggled(self, _role: str, _mock: bool) -> None:
        if self._profile is not None:
            self.profile_changed.emit(copy.deepcopy(self._profile))

    def save_profile(self) -> None:
        if self._profile is None:
            return
        errors = validation_errors(self._profile,
                                   "bench_profile.schema.json")
        if errors:
            raise ValueError(
                f"profile violates bench_profile.schema.json: {errors[0]}")
        self._profiles_dir.mkdir(parents=True, exist_ok=True)
        path = self._profiles_dir / f"{self._profile['profile_name']}.json"
        path.write_text(json.dumps(self._profile, indent=2))

    # ------------------------------------------------------------------

    def current_profile(self) -> dict | None:
        return copy.deepcopy(self._profile) if self._profile else None

    def instrument(self, role: str):
        """The live CONNECTED instance the role's card owns, or None.

        The instance is shared, not transferred: the card keeps ownership
        of the session lifecycle (Connect/Disconnect buttons). Borrowers
        (e.g. the Positioner dock) must quiesce any I/O worker on
        ``role_disconnecting`` (fired BEFORE the session is closed) and
        drop their reference on ``role_status_changed`` disconnect/error.
        """
        card = self._cards.get(role)
        return card.instrument if card is not None else None

    def all_mock(self) -> bool:
        """True when every instrument in the profile is mocked (pre-flight
        Override is only permitted then)."""
        if not self._profile:
            return False
        instruments = self._profile.get("instruments", {})
        return bool(instruments) and all(
            cfg.get("mock", False) for cfg in instruments.values())

    def disconnect_all(self) -> None:
        for card in self._cards.values():
            card._on_disconnect()
