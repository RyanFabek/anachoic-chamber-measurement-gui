"""
theme.py — the single source of truth for the application's look.

Every color in ``ui/`` lives HERE as a semantic constant; no other module
under ``ui/`` may contain a hex literal. Widgets either pick up the global
QSS applied by :func:`apply_theme` (preferred — use dynamic properties like
``setProperty("variant", "danger")``), or compose small inline styles from
these constants when the rule is genuinely per-widget.

Pure display layer: nothing here touches contracts, units or behavior.
"""

from __future__ import annotations

from string import Template

# ---------------------------------------------------------------------------
# Semantic palette (WCAG-minded: TEXT_MUTED is >= 4.5:1 on BG_PANEL)
# ---------------------------------------------------------------------------

BG_WINDOW = "#15181d"      # window / app canvas (darkest)
BG_PANEL = "#1d2127"       # cards, menubar, item views
BG_RAISED = "#262b33"      # buttons, headers, dock titles, menus
BG_INPUT = "#20242b"       # line edits, spin boxes, text areas, troughs
BORDER = "#343a45"         # 1px hairlines, scrollbar handles
TEXT = "#e6e9ef"           # primary text
TEXT_MUTED = "#97a1b3"     # secondary text, hints, disabled-ish chrome
ACCENT = "#4da3ff"         # selection, focus, primary actions, running
ACCENT_HOVER = "#6db5ff"
OK = "#22c55e"             # connected / verified / completed
WARN = "#d4a72c"           # quirks, paused, overridden
DANGER = "#ef4444"         # errors, RF ON, abort / stop controls
DANGER_HOVER = "#dc2626"   # darken on hover: white text stays >=4.5:1 (AA)

# Derived interaction shades (exported so widgets never invent colors)
BG_HOVER = "#2e3440"          # raised surface under the pointer
BG_PRESSED = "#1a1e24"        # raised surface while pressed
BORDER_HOVER = "#46505f"      # border emphasis on hover
BORDER_DIM = "#2a2f38"        # border of disabled controls
TEXT_DISABLED = "#667084"     # disabled-group text
TEXT_BRIGHT = "#ffffff"       # text on saturated accent/danger fills
ACCENT_PRESSED = "#3b8fe8"
DANGER_PRESSED = "#b91c1c"


def rgba(hex_color: str, alpha: float) -> str:
    """``"#rrggbb"`` + alpha (0..1) -> a Qt-stylesheet ``rgba()`` string.

    Used for translucent tints (selection washes, warning banners) so the
    tint always derives from a semantic constant above.
    """
    value = hex_color.lstrip("#")
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r}, {g}, {b}, {round(alpha * 255)})"


# Common tints (translucent washes over dark surfaces)
ACCENT_TINT = rgba(ACCENT, 0.22)
DANGER_TINT = rgba(DANGER, 0.18)
WARN_TINT = rgba(WARN, 0.20)
OK_TINT = rgba(OK, 0.18)

# ---------------------------------------------------------------------------
# Application stylesheet
# ---------------------------------------------------------------------------

QSS = Template("""
/* ===================== base ===================== */
QWidget {
    color: $TEXT;
}
QMainWindow, QDialog {
    background-color: $BG_WINDOW;
}
QMainWindow::separator {
    background: $BG_WINDOW;
    width: 3px;
    height: 3px;
}
QMainWindow::separator:hover {
    background: $ACCENT;
}
QStatusBar {
    background-color: $BG_RAISED;
    color: $TEXT_MUTED;
    border-top: 1px solid $BORDER;
}
QLabel {
    background: transparent;
}
QLabel[variant="readout"] {
    font-size: 17px;
    font-weight: 600;
}
QSplitter::handle {
    background-color: transparent;
}
QSplitter::handle:hover {
    background-color: $ACCENT_TINT;
}

/* ===================== dock widgets ===================== */
QDockWidget {
    color: $TEXT;
}
QDockWidget::title {
    background-color: $BG_RAISED;
    padding: 6px 10px;
    border-bottom: 1px solid $BORDER;
    text-align: left;
}
QDockWidget::close-button, QDockWidget::float-button {
    background: $BORDER;
    border: none;
    border-radius: 4px;
    padding: 1px;
}
QDockWidget::close-button:hover, QDockWidget::float-button:hover {
    background: $BORDER_HOVER;
}

/* tabbed docks */
QTabBar::tab {
    background-color: $BG_RAISED;
    color: $TEXT_MUTED;
    border: 1px solid $BORDER;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 5px 14px;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background-color: $BG_PANEL;
    color: $TEXT;
    border-bottom: 2px solid $ACCENT;
}
QTabBar::tab:hover:!selected {
    background-color: $BG_HOVER;
    color: $TEXT;
}

/* ===================== toolbars ===================== */
QToolBar {
    background-color: $BG_RAISED;
    border: none;
    padding: 3px 6px;
    spacing: 4px;
}
QToolBar#status_toolbar {
    border-bottom: 1px solid $BORDER;
}
QToolBar#transport_bar {
    border-top: 1px solid $BORDER;
}
QToolBar::separator {
    background: $BORDER;
    width: 1px;
    margin: 4px 4px;
}

/* ===================== buttons ===================== */
QPushButton, QToolButton {
    background-color: $BG_RAISED;
    color: $TEXT;
    border: 1px solid $BORDER;
    border-radius: 6px;
    padding: 5px 14px;
}
QPushButton:hover, QToolButton:hover {
    background-color: $BG_HOVER;
    border-color: $BORDER_HOVER;
}
QPushButton:pressed, QToolButton:pressed {
    background-color: $BG_PRESSED;
}
QPushButton:checked, QToolButton:checked {
    border-color: $ACCENT;
    color: $ACCENT;
}
QPushButton:disabled, QToolButton:disabled {
    color: $TEXT_DISABLED;
    background-color: $BG_PANEL;
    border-color: $BORDER_DIM;
}

QPushButton[variant="primary"], QToolButton[variant="primary"] {
    background-color: $ACCENT;
    border-color: $ACCENT;
    color: $TEXT_BRIGHT;
    font-weight: 600;
}
QPushButton[variant="primary"]:hover, QToolButton[variant="primary"]:hover {
    background-color: $ACCENT_HOVER;
    border-color: $ACCENT_HOVER;
}
QPushButton[variant="primary"]:pressed,
QToolButton[variant="primary"]:pressed {
    background-color: $ACCENT_PRESSED;
}
QPushButton[variant="danger"], QToolButton[variant="danger"] {
    background-color: $DANGER;
    border-color: $DANGER;
    color: $TEXT_BRIGHT;
    font-weight: 600;
}
QPushButton[variant="danger"]:hover, QToolButton[variant="danger"]:hover {
    background-color: $DANGER_HOVER;
    border-color: $DANGER_HOVER;
}
QPushButton[variant="danger"]:pressed,
QToolButton[variant="danger"]:pressed {
    background-color: $DANGER_PRESSED;
}
QPushButton[variant="primary"]:disabled,
QToolButton[variant="primary"]:disabled,
QPushButton[variant="danger"]:disabled,
QToolButton[variant="danger"]:disabled {
    background-color: $BG_PANEL;
    border-color: $BORDER_DIM;
    color: $TEXT_DISABLED;
}

/* ===================== inputs ===================== */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: $BG_INPUT;
    color: $TEXT;
    border: 1px solid $BORDER;
    border-radius: 6px;
    padding: 4px 8px;
    selection-background-color: $ACCENT;
    selection-color: $BG_WINDOW;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: $ACCENT;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled,
QDoubleSpinBox:disabled {
    color: $TEXT_DISABLED;
    background-color: $BG_PANEL;
    border-color: $BORDER_DIM;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background-color: $BG_RAISED;
    color: $TEXT;
    border: 1px solid $BORDER;
    border-radius: 6px;
    selection-background-color: $ACCENT_TINT;
    selection-color: $TEXT;
    outline: none;
}

/* ===================== checkboxes ===================== */
QCheckBox {
    spacing: 6px;
}
QCheckBox:disabled {
    color: $TEXT_DISABLED;
}
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border: 1px solid $BORDER;
    border-radius: 4px;
    background-color: $BG_INPUT;
}
QCheckBox::indicator:hover {
    border-color: $ACCENT;
}
QCheckBox::indicator:checked {
    background-color: $ACCENT;
    border-color: $ACCENT;
}
QCheckBox::indicator:disabled {
    background-color: $BG_PANEL;
    border-color: $BORDER_DIM;
}

/* ===================== progress ===================== */
QProgressBar {
    background-color: $BG_INPUT;
    border: 1px solid $BORDER;
    border-radius: 7px;
    text-align: center;
    color: $TEXT;
    min-height: 16px;
}
QProgressBar::chunk {
    background-color: $ACCENT;
    border-radius: 6px;
    margin: 1px;
}

/* ===================== scrollbars ===================== */
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 0;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: $BORDER;
    border-radius: 5px;
    min-height: 24px;
}
QScrollBar::handle:horizontal {
    background: $BORDER;
    border-radius: 5px;
    min-width: 24px;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background: $BORDER_HOVER;
}
QScrollBar::add-line, QScrollBar::sub-line {
    width: 0;
    height: 0;
    background: none;
    border: none;
}
QScrollBar::add-page, QScrollBar::sub-page {
    background: transparent;
}

/* ===================== scroll areas ===================== */
QScrollArea {
    background: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}

/* ===================== menus ===================== */
QMenuBar {
    background-color: $BG_PANEL;
    color: $TEXT;
    border-bottom: 1px solid $BORDER;
}
QMenuBar::item {
    background: transparent;
    padding: 5px 10px;
    border-radius: 4px;
}
QMenuBar::item:selected {
    background-color: $ACCENT_TINT;
}
QMenu {
    background-color: $BG_RAISED;
    color: $TEXT;
    border: 1px solid $BORDER;
    border-radius: 6px;
    padding: 4px;
}
QMenu::item {
    padding: 5px 24px 5px 12px;
    border-radius: 4px;
}
QMenu::item:selected {
    background-color: $ACCENT_TINT;
}
QMenu::item:disabled {
    color: $TEXT_DISABLED;
}
QMenu::separator {
    height: 1px;
    background: $BORDER;
    margin: 4px 8px;
}

/* ===================== tooltips ===================== */
QToolTip {
    background-color: $BG_RAISED;
    color: $TEXT;
    border: 1px solid $BORDER;
    padding: 4px 8px;
}

/* ===================== text areas ===================== */
QPlainTextEdit, QTextEdit {
    background-color: $BG_INPUT;
    color: $TEXT;
    border: 1px solid $BORDER;
    border-radius: 6px;
    selection-background-color: $ACCENT;
    selection-color: $BG_WINDOW;
}
QPlainTextEdit#log_view {
    background-color: $BG_WINDOW;
    font-family: "JetBrains Mono", "DejaVu Sans Mono", "Consolas", monospace;
    font-size: 12px;
}

/* ===================== item views ===================== */
QTableWidget, QTableView, QTreeWidget, QTreeView, QListWidget, QListView {
    background-color: $BG_PANEL;
    alternate-background-color: $BG_INPUT;
    color: $TEXT;
    border: 1px solid $BORDER;
    border-radius: 6px;
    gridline-color: $BG_PANEL;   /* gridless modern look */
    outline: none;
}
QTableWidget::item, QTreeWidget::item, QListWidget::item {
    padding: 3px 6px;
    border: none;
}
QTableWidget::item:selected, QTreeWidget::item:selected,
QListWidget::item:selected {
    background-color: $ACCENT_TINT;
    color: $TEXT;
}
QHeaderView::section {
    background-color: $BG_RAISED;
    color: $TEXT_MUTED;
    border: none;
    border-bottom: 1px solid $BORDER;
    border-right: 1px solid $BG_PANEL;
    padding: 5px 8px;
    font-weight: 600;
}
QTableCornerButton::section {
    background-color: $BG_RAISED;
    border: none;
    border-bottom: 1px solid $BORDER;
}

/* ===================== group boxes ===================== */
QGroupBox {
    border: 1px solid $BORDER;
    border-radius: 8px;
    margin-top: 12px;
    padding-top: 6px;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 6px;
    color: $TEXT_MUTED;
}
QGroupBox:disabled {
    border-color: $BORDER_DIM;
}

/* ===================== frames / cards ===================== */
/* StyledPanel (frameShape == 6): instrument cards, axis rows */
QFrame[frameShape="6"] {
    background-color: $BG_PANEL;
    border: 1px solid $BORDER;
    border-radius: 8px;
}
""").substitute(
    BG_WINDOW=BG_WINDOW, BG_PANEL=BG_PANEL, BG_RAISED=BG_RAISED,
    BG_INPUT=BG_INPUT, BORDER=BORDER, TEXT=TEXT, TEXT_MUTED=TEXT_MUTED,
    ACCENT=ACCENT, ACCENT_HOVER=ACCENT_HOVER, OK=OK, WARN=WARN,
    DANGER=DANGER, DANGER_HOVER=DANGER_HOVER, BG_HOVER=BG_HOVER,
    BG_PRESSED=BG_PRESSED, BORDER_HOVER=BORDER_HOVER, BORDER_DIM=BORDER_DIM,
    TEXT_DISABLED=TEXT_DISABLED, TEXT_BRIGHT=TEXT_BRIGHT,
    ACCENT_PRESSED=ACCENT_PRESSED, DANGER_PRESSED=DANGER_PRESSED,
    ACCENT_TINT=ACCENT_TINT, DANGER_TINT=DANGER_TINT, WARN_TINT=WARN_TINT,
    OK_TINT=OK_TINT)


def apply_theme(app) -> None:
    """Install the dark theme on the QApplication: Fusion style + dark
    QPalette + the global QSS. Call BEFORE constructing any window."""
    from PyQt6.QtGui import QColor, QPalette

    app.setStyle("Fusion")

    # Fusion's default base font is 9pt on most Linux setups — visibly
    # small at modern DPIs. Floor it at 10pt; respect anything larger
    # the platform/user already configured.
    font = app.font()
    if font.pointSize() != -1 and font.pointSize() < 10:
        font.setPointSize(10)
        app.setFont(font)

    palette = QPalette()
    role = QPalette.ColorRole
    group = QPalette.ColorGroup
    palette.setColor(role.Window, QColor(BG_WINDOW))
    palette.setColor(role.WindowText, QColor(TEXT))
    palette.setColor(role.Base, QColor(BG_INPUT))
    palette.setColor(role.AlternateBase, QColor(BG_PANEL))
    palette.setColor(role.Text, QColor(TEXT))
    palette.setColor(role.Button, QColor(BG_RAISED))
    palette.setColor(role.ButtonText, QColor(TEXT))
    palette.setColor(role.BrightText, QColor(TEXT_BRIGHT))
    palette.setColor(role.Highlight, QColor(ACCENT))
    palette.setColor(role.HighlightedText, QColor(BG_WINDOW))
    palette.setColor(role.ToolTipBase, QColor(BG_RAISED))
    palette.setColor(role.ToolTipText, QColor(TEXT))
    palette.setColor(role.Link, QColor(ACCENT))
    palette.setColor(role.LinkVisited, QColor(ACCENT_HOVER))
    palette.setColor(role.PlaceholderText, QColor(TEXT_MUTED))
    palette.setColor(role.Light, QColor(BG_HOVER))
    palette.setColor(role.Midlight, QColor(BORDER))
    palette.setColor(role.Mid, QColor(BORDER))
    palette.setColor(role.Dark, QColor(BG_WINDOW))
    palette.setColor(role.Shadow, QColor(BG_PRESSED))
    for muted_role in (role.WindowText, role.Text, role.ButtonText):
        palette.setColor(group.Disabled, muted_role, QColor(TEXT_DISABLED))
    palette.setColor(group.Disabled, role.Highlight, QColor(BORDER))
    palette.setColor(group.Disabled, role.HighlightedText,
                     QColor(TEXT_MUTED))
    palette.setColor(group.Disabled, role.Base, QColor(BG_PANEL))
    palette.setColor(group.Disabled, role.Button, QColor(BG_PANEL))
    app.setPalette(palette)

    app.setStyleSheet(QSS)
