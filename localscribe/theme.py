"""Light and dark Qt stylesheets."""

LIGHT = {
    "BG": "#F4F7FB", "SURFACE": "#FFFFFF", "ALT": "#F7F9FC", "TEXT": "#182230",
    "MUTED": "#667085", "BORDER": "#E1E7EF", "PRIMARY": "#1478F2", "HOVER": "#0D63D8",
    "TOPBAR": "#1478F2", "TOPTEXT": "#FFFFFF", "SELECTED": "#EAF2FF", "SUCCESS": "#16855B",
    "SUCCESS_BG": "#E8F7F0", "DANGER": "#C43D4B", "SHADOW": "#D8E0EA", "INPUT": "#FFFFFF",
    "WARNING": "#8A4B00", "WARNING_BG": "#FFF3DC",
}
DARK = {
    "BG": "#10151C", "SURFACE": "#19212B", "ALT": "#202A36", "TEXT": "#EDF2F7",
    "MUTED": "#9BA8B8", "BORDER": "#2C3745", "PRIMARY": "#4C9AFF", "HOVER": "#78B4FF",
    "TOPBAR": "#141D28", "TOPTEXT": "#F4F7FB", "SELECTED": "#203B58", "SUCCESS": "#64D7A5",
    "SUCCESS_BG": "#193B32", "DANGER": "#FF8994", "SHADOW": "#0C1117", "INPUT": "#151D26",
    "WARNING": "#FFC978", "WARNING_BG": "#3A2C12",
}

TEMPLATE = r"""
* { font-family: "Segoe UI"; font-size: 13px; color: @TEXT@; }
QWidget#AppRoot, QWidget#Page, QWidget#ScrollContents { background: @BG@; }
QFrame#TopBar { background: @TOPBAR@; border: none; }
QFrame#SideBar { background: @SURFACE@; border-right: 1px solid @BORDER@; }
QFrame#Card { background: @SURFACE@; border: 1px solid @BORDER@; border-radius: 12px; }
QFrame#SoftCard { background: @ALT@; border: 1px solid @BORDER@; border-radius: 10px; }
QFrame#DropZone { background: @ALT@; border: 1.5px dashed @BORDER@; border-radius: 10px; }
QFrame#DropZone[selected="true"] { background: @SELECTED@; border: 1.5px solid @PRIMARY@; }
QLabel { background: transparent; border: none; }
QLabel#Brand { color: @TOPTEXT@; font-size: 22px; font-weight: 700; }
QLabel#BrandMark { color: @TOPTEXT@; font-size: 32px; font-weight: 700; }
QLabel#TopLink { color: @TOPTEXT@; font-size: 12px; font-weight: 600; }
QLabel#Title { font-size: 27px; font-weight: 700; }
QLabel#Subtitle, QLabel#Muted { color: @MUTED@; }
QLabel#SectionTitle { font-size: 16px; font-weight: 650; }
QLabel#CardTitle { font-size: 15px; font-weight: 650; }
QLabel#Metric { font-size: 25px; font-weight: 700; color: @PRIMARY@; }
QLabel#Pill { background: @SUCCESS_BG@; color: @SUCCESS@; border-radius: 9px; padding: 4px 9px; font-size: 11px; font-weight: 600; }
QLabel#WarningPill { background: @WARNING_BG@; color: @WARNING@; border-radius: 9px; padding: 8px 12px; font-weight: 600; }
QLabel#BluePill { background: @SELECTED@; color: @PRIMARY@; border-radius: 9px; padding: 4px 9px; font-size: 11px; font-weight: 600; }
QLabel#DropIcon { color: @PRIMARY@; font-size: 25px; font-weight: 700; }
QPushButton { background: @SURFACE@; border: 1px solid @BORDER@; border-radius: 7px; padding: 8px 13px; font-weight: 550; }
QPushButton:hover { border-color: @PRIMARY@; color: @PRIMARY@; background: @SELECTED@; }
QPushButton:pressed { background: @SELECTED@; }
QPushButton:disabled { color: @MUTED@; background: @ALT@; border-color: @BORDER@; }
QPushButton#PrimaryButton { color: white; background: @PRIMARY@; border: 1px solid @PRIMARY@; font-weight: 650; padding: 11px 18px; }
QPushButton#PrimaryButton:hover { background: @HOVER@; border-color: @HOVER@; color: white; }
QPushButton#TopButton { color: @TOPTEXT@; background: transparent; border: none; padding: 8px 12px; font-size: 12px; font-weight: 600; }
QPushButton#TopButton:hover, QPushButton#TopButton[active="true"] { background: rgba(255,255,255,0.14); color: @TOPTEXT@; }
QPushButton#SideButton { text-align: left; background: transparent; border: none; padding: 10px 12px; color: @MUTED@; }
QPushButton#SideButton:hover { background: @ALT@; color: @TEXT@; }
QPushButton#SideButton[active="true"] { background: @SELECTED@; color: @PRIMARY@; font-weight: 650; }
QPushButton#LinkButton { border: none; background: transparent; color: @PRIMARY@; padding: 5px; text-align: left; }
QPushButton#LinkButton:hover { background: @SELECTED@; }
QPushButton#DangerButton { color: @DANGER@; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit { background: @INPUT@; border: 1px solid @BORDER@; border-radius: 7px; padding: 8px 10px; selection-background-color: @PRIMARY@; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus { border: 1px solid @PRIMARY@; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled { background: @ALT@; color: @MUTED@; }
QComboBox::drop-down { border: none; width: 25px; }
QComboBox QAbstractItemView { background: @SURFACE@; border: 1px solid @BORDER@; selection-background-color: @SELECTED@; selection-color: @TEXT@; padding: 4px; }
QTableWidget { background: @SURFACE@; alternate-background-color: @ALT@; border: none; gridline-color: @BORDER@; selection-background-color: @SELECTED@; selection-color: @TEXT@; }
QTableWidget::item { padding: 8px; border-bottom: 1px solid @BORDER@; }
QTableWidget::item:focus { border: 1px solid @PRIMARY@; }
QHeaderView::section { background: @ALT@; color: @MUTED@; border: none; border-bottom: 1px solid @BORDER@; padding: 9px 8px; font-size: 11px; font-weight: 650; }
QHeaderView::section:first { border-top-left-radius: 8px; }
QHeaderView::section:last { border-top-right-radius: 8px; }
QTableCornerButton::section { background: @ALT@; border: none; }
QProgressBar { background: @ALT@; border: none; border-radius: 5px; height: 10px; text-align: center; color: transparent; }
QProgressBar::chunk { background: @PRIMARY@; border-radius: 5px; }
QCheckBox, QRadioButton { spacing: 8px; background: transparent; }
QCheckBox::indicator, QRadioButton::indicator { width: 16px; height: 16px; }
QCheckBox::indicator:unchecked, QRadioButton::indicator:unchecked { border: 1px solid @MUTED@; background: @INPUT@; border-radius: 4px; }
QRadioButton::indicator:unchecked { border-radius: 8px; }
QCheckBox::indicator:checked, QRadioButton::indicator:checked { border: 1px solid @PRIMARY@; background: @PRIMARY@; border-radius: 4px; }
QRadioButton::indicator:checked { border-radius: 8px; }
QSlider::groove:horizontal { height: 5px; background: @BORDER@; border-radius: 2px; }
QSlider::handle:horizontal { background: @PRIMARY@; width: 16px; margin: -6px 0; border-radius: 8px; }
QSlider::sub-page:horizontal { background: @PRIMARY@; border-radius: 2px; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: @BORDER@; min-height: 30px; border-radius: 4px; }
QScrollBar::handle:vertical:hover { background: @MUTED@; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QToolTip { background: @TEXT@; color: @SURFACE@; border: none; padding: 6px; }
QMessageBox, QFileDialog { background: @SURFACE@; }
"""


def stylesheet(theme: str) -> str:
    colors = DARK if theme == "dark" else LIGHT
    result = TEMPLATE
    for key, value in colors.items():
        result = result.replace(f"@{key}@", value)
    return result
