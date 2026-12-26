"""Dark navy / charcoal theme with a restrained orange accent."""

from __future__ import annotations

NAVY = "#0f1724"
NAVY_2 = "#141e2e"
CHARCOAL = "#1b2331"
CHARCOAL_2 = "#232d3d"
BORDER = "#2c3748"
TEXT = "#e6e9ef"
MUTED = "#8b96a8"
ACCENT = "#e07b39"
ACCENT_HOVER = "#ec8b4b"

STATUS_COLORS = {
    "validated": "#4caf7d",
    "partially_valid": "#d9b44a",
    "corrupted": "#e05d5d",
    "incomplete": "#c98a4b",
    "not_validated": "#8b96a8",
    "unsupported": "#8b96a8",
    "found": "#6aa6e0",
    "duplicate": "#8b96a8",
    "authorized": "#4caf7d",
    "unauthorized": "#d9b44a",
    "offline": "#8b96a8",
    "completed": "#4caf7d",
    "cancelled": "#d9b44a",
    "failed": "#e05d5d",
    "running": "#6aa6e0",
}

FEASIBILITY_COLORS = {
    "favorable": "#4caf7d",
    "possible_with_limitations": "#d9b44a",
    "low_feasibility": "#e0874b",
    "not_technically_accessible": "#e05d5d",
    "insufficient_evidence": "#8b96a8",
}

STYLESHEET = f"""
* {{ font-family: "Segoe UI", "Inter", sans-serif; font-size: 10pt; color: {TEXT}; }}
QMainWindow, QWidget#Page, QStackedWidget {{ background: {NAVY}; }}
QWidget#Sidebar {{ background: {NAVY_2}; border-right: 1px solid {BORDER}; }}
QLabel#Brand {{ font-size: 17pt; font-weight: 700; color: {ACCENT}; padding: 18px 18px 2px 18px; }}
QLabel#BrandSub {{ color: {MUTED}; font-size: 8.5pt; padding: 0 18px 14px 18px; }}
QListWidget#Nav {{ background: transparent; border: none; outline: 0; padding: 4px 8px; }}
QListWidget#Nav::item {{ padding: 9px 12px; border-radius: 6px; margin: 1px 0; color: {MUTED}; }}
QListWidget#Nav::item:hover {{ background: {CHARCOAL}; color: {TEXT}; }}
QListWidget#Nav::item:selected {{ background: {CHARCOAL_2}; color: {TEXT}; border-left: 3px solid {ACCENT}; }}
QPushButton#More {{ background: transparent; border: none; color: {MUTED}; text-align: left; padding: 9px 20px; }}
QPushButton#More:hover, QPushButton#More:focus {{ color: {TEXT}; }}
QListWidget#Nav::item:disabled {{ color: #4f5a6b; }}
QWidget#TopBar {{ background: {NAVY_2}; border-bottom: 1px solid {BORDER}; }}
QLabel#PageTitle {{ font-size: 17pt; font-weight: 600; }}
QLabel#PageSubtitle {{ color: {MUTED}; }}
QLabel#Muted {{ color: {MUTED}; }}
QLabel#SectionTitle {{ font-size: 11pt; font-weight: 600; padding-top: 4px; }}
QFrame#Card {{ background: {CHARCOAL}; border: 1px solid {BORDER}; border-radius: 8px; }}
QLabel#StatValue {{ font-size: 20pt; font-weight: 600; }}
QLabel#StatLabel {{ color: {MUTED}; font-size: 9pt; }}
QFrame#Banner {{ background: #2a2219; border: 1px solid #5a3d24; border-radius: 8px; }}
QFrame#InfoBanner {{ background: #172338; border: 1px solid #2b4466; border-radius: 8px; }}
QPushButton {{ background: {CHARCOAL_2}; border: 1px solid {BORDER}; border-radius: 6px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #5d687a; border-color: {BORDER}; }}
QPushButton#Primary {{ background: {ACCENT}; border: 1px solid {ACCENT}; color: #1a1208; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#Primary:disabled {{ background: #5a4434; border-color: #5a4434; color: #a8968a; }}
QPushButton#Danger {{ border-color: #7a3434; }}
QPushButton#Link {{ background: transparent; border: none; color: {MUTED}; padding: 4px 2px; text-align: left; }}
QPushButton#Link:hover, QPushButton#Link:focus {{ color: {ACCENT}; }}
QFrame#Choice {{ background: {CHARCOAL}; border: 1px solid {BORDER}; border-radius: 14px; }}
QFrame#Choice:hover {{ background: {CHARCOAL_2}; border-color: {ACCENT}; }}
QFrame#Choice:focus {{ border: 2px solid {ACCENT}; }}
QLabel#ChoiceTitle {{ font-size: 13pt; font-weight: 600; }}
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox {{
    background: {NAVY_2}; border: 1px solid {BORDER}; border-radius: 6px; padding: 6px; selection-background-color: {ACCENT};
}}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {CHARCOAL}; border: 1px solid {BORDER}; }}
QCheckBox::indicator, QListWidget::indicator, QTableWidget::indicator {{ width: 15px; height: 15px; }}
QTableWidget::indicator:unchecked, QListWidget::indicator:unchecked {{
    border: 1px solid {MUTED}; border-radius: 3px; background: {NAVY_2}; }}
QRadioButton {{ spacing: 8px; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {MUTED}; border-radius: 8px; background: {NAVY_2}; }}
QRadioButton::indicator:checked {{ background: {ACCENT}; border-color: {TEXT}; }}
QTableWidget, QTreeWidget, QListWidget {{
    background: {CHARCOAL}; alternate-background-color: #1f2837; border: 1px solid {BORDER}; border-radius: 6px;
    gridline-color: {BORDER}; selection-background-color: #3a2c22; selection-color: {TEXT};
}}
QHeaderView {{ background: {CHARCOAL_2}; border: none; }}
QHeaderView::section {{ background: {CHARCOAL_2}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER}; padding: 6px; }}
QProgressBar {{ background: {NAVY_2}; border: 1px solid {BORDER}; border-radius: 6px; height: 16px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: {NAVY}; width: 10px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 5px; min-height: 24px; }}
QScrollBar:horizontal {{ background: {NAVY}; height: 10px; }}
QScrollBar::handle:horizontal {{ background: {BORDER}; border-radius: 5px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
/* without this, dialogs keep the light background of a light Windows theme behind light text */
QDialog {{ background: {CHARCOAL}; }}
QToolTip {{ background: {CHARCOAL_2}; border: 1px solid {BORDER}; padding: 4px; }}
QSplitter::handle {{ background: {BORDER}; }}
QPushButton#Segment {{ background: {NAVY_2}; border: 1px solid {BORDER}; border-radius: 14px; padding: 5px 14px;
    color: {MUTED}; }}
QPushButton#Segment:checked {{ background: #3a2c22; border-color: {ACCENT}; color: {TEXT}; font-weight: 600; }}
QPushButton#Segment:hover {{ color: {TEXT}; }}
QListWidget#Gallery {{ background: {NAVY_2}; padding: 6px; }}
QListWidget#Gallery::item {{ border-radius: 6px; padding: 4px; color: {MUTED}; }}
QListWidget#Gallery::item:selected {{ background: #3a2c22; color: {TEXT}; }}
QListWidget#Gallery::item:hover {{ background: {CHARCOAL_2}; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 6px; top: -1px; background: {CHARCOAL}; }}
QTabBar::tab {{ background: {CHARCOAL_2}; color: {MUTED}; border: 1px solid {BORDER}; border-bottom: none;
    padding: 6px 14px; margin-right: 2px; border-top-left-radius: 6px; border-top-right-radius: 6px; }}
QTabBar::tab:selected {{ background: {CHARCOAL}; color: {TEXT}; border-top: 2px solid {ACCENT}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
"""
