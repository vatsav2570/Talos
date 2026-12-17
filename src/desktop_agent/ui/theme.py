"""Dark theme for the whole application."""

ACCENT = "#4f8cff"
BG = "#14171f"
PANEL = "#1b1f2a"
PANEL_ALT = "#222736"
BORDER = "#2d3345"
TEXT = "#e6e9f2"
MUTED = "#8b93a7"
OK = "#3ecf8e"
WARN = "#f5a524"
ERR = "#f0506e"

STYLESHEET = f"""
* {{ font-family: "Segoe UI", sans-serif; font-size: 13px; color: {TEXT}; }}
QMainWindow, QDialog, QWidget#root {{ background: {BG}; }}
QWidget {{ background: transparent; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 8px; background: {PANEL}; top: -1px; }}
QTabBar::tab {{ background: {BG}; color: {MUTED}; padding: 9px 20px; border: none; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 8px; margin-top: 14px; padding: 12px 10px 8px 10px; background: {PANEL}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {MUTED}; }}
QPlainTextEdit, QTextEdit, QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QListWidget, QTableWidget, QTableView {{
  background: {PANEL_ALT}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px; selection-background-color: {ACCENT};
}}
QHeaderView::section {{ background: {PANEL}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER}; padding: 6px; }}
QTableWidget {{ gridline-color: {BORDER}; alternate-background-color: {PANEL}; }}
QPushButton {{ background: {PANEL_ALT}; border: 1px solid {BORDER}; border-radius: 6px; padding: 8px 16px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #5a6174; background: {PANEL}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
QPushButton#primary:disabled {{ background: #2a3a5c; color: #7f8aa6; }}
QPushButton#danger {{ background: {ERR}; border-color: {ERR}; color: white; font-weight: 600; }}
QPushButton#danger:disabled {{ background: #4a2a35; color: #8b6a73; }}
QPushButton#modeToggle {{ background: {PANEL_ALT}; border: 1px solid {BORDER}; border-radius: 6px; padding: 7px 18px; color: {MUTED}; font-weight: 600; }}
QPushButton#modeToggle:checked {{ background: {ACCENT}; border-color: {ACCENT}; color: white; }}
QLabel#status {{ font-size: 15px; font-weight: 600; padding: 4px 12px; border-radius: 12px; background: {PANEL_ALT}; }}
QLabel#banner {{ background: {WARN}; color: #1a1300; font-weight: 700; padding: 6px; border-radius: 6px; }}
QLabel#muted {{ color: {MUTED}; }}
QScrollBar:vertical {{ background: {PANEL}; width: 10px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 5px; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QToolTip {{ background: {PANEL_ALT}; color: {TEXT}; border: 1px solid {BORDER}; }}
"""

STATUS_COLORS = {
    "Idle": MUTED,
    "Observing": ACCENT,
    "Planning": ACCENT,
    "Grounding": ACCENT,
    "Moving cursor": ACCENT,
    "Executing": ACCENT,
    "Verifying": ACCENT,
    "Waiting for approval": WARN,
    "Paused": WARN,
    "Completed": OK,
    "Failed": ERR,
}
