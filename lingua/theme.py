"""Colours, style sheet and line icons."""
import ctypes
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QFont, QGuiApplication, QPainter, QPalette, QPixmap
from PyQt5.QtSvg import QSvgRenderer

from lingua.paths import asset

THEMES = {
    "dark": {"page": "#101216", "card": "#1C2028", "raised": "#303747", "track": "#353942", "text": "#FFFFFF",
             "muted": "#A9AFBA", "action": "#C7D2FE", "error": "#F87171",
             "accents": ("#818CF8", "#4ADE80", "#FB923C", "#F472B6")},
    "light": {"page": "#F3F4F8", "card": "#FFFFFF", "raised": "#E0E5F5", "track": "#DDE1EA", "text": "#14171C",
              "muted": "#565D6B", "action": "#3730A3", "error": "#B91C1C",
              "accents": ("#4F46E5", "#15803D", "#C2410C", "#BE185D")},
}
ICON = "#8B93A1"  # readable on both themes

STYLE = """
QWidget#window, QDialog {{ background: {page}; }}
QLabel {{ background: transparent; }}
QLabel#title {{ font-size: 21px; font-weight: 600; }}
QLabel#section {{ font-size: 15px; font-weight: 600; }}
QLabel#name {{ font-size: 17px; font-weight: 500; }}
QLabel#value {{ font-size: 23px; font-weight: 600; }}
QLabel#muted {{ color: {muted}; }}
QFrame#card, QPushButton#slot {{ background: {card}; border: 1px solid transparent; border-radius: 10px; text-align: left; }}
QFrame#card[picked="true"] {{ border-color: {accents[0]}; }}
QPushButton#slot:hover, QPushButton#slot:focus {{ border-color: {accents[0]}; }}
QPushButton {{ background: {raised}; color: {action}; border: 1px solid transparent; border-radius: 9px;
               padding: 7px 14px; font-size: 14px; }}
QPushButton:hover, QPushButton:focus {{ border-color: {accents[0]}; }}
QPushButton:disabled {{ color: {muted}; background: {track}; }}
QPushButton#main {{ background: {accents[0]}; color: {page}; font-weight: 600; padding: 10px 20px; }}
QPushButton#main:focus {{ border-color: {text}; }}
QPushButton#main:disabled {{ background: {track}; color: {muted}; }}
QPushButton#nav {{ background: transparent; color: {text}; text-align: left; padding: 9px 10px; }}
QPushButton#nav:checked {{ background: {raised}; }}
QPushButton#word {{ background: transparent; padding: 0; }}
QPushButton#word:checked {{ background: {raised}; }}
QPushButton#word:hover, QPushButton#word:focus {{ border-color: {accents[0]}; }}
QPushButton#gear {{ background: transparent; padding: 4px; }}
QPushButton#gear::menu-indicator {{ image: none; width: 0; }}
QComboBox, QLineEdit {{ background: {card}; color: {text}; border: 1px solid {track}; border-radius: 9px; padding: 9px 12px; }}
QComboBox:focus, QLineEdit:focus {{ border-color: {accents[0]}; }}
QComboBox::drop-down {{ border: none; width: 30px; }}
QComboBox::down-arrow {{ image: url("{chevron}"); width: 16px; height: 16px; }}
QComboBox QAbstractItemView {{ background: {card}; color: {text}; border: 1px solid {track};
                               selection-background-color: {raised}; selection-color: {text}; }}
QMenu {{ background: {card}; color: {text}; border: 1px solid {track}; padding: 5px; }}
QMenu::item {{ padding: 7px 22px; border-radius: 6px; }}
QMenu::item:selected {{ background: {raised}; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border-radius: 9px; border: 2px solid {muted}; }}
QRadioButton::indicator:checked {{ width: 8px; height: 8px; border: 5px solid {accents[0]}; background: #FFFFFF; }}
QRadioButton:focus, QCheckBox:focus {{ color: {action}; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border-radius: 5px; border: 2px solid {muted}; }}
QCheckBox::indicator:checked {{ border-color: {accents[0]}; background: {accents[0]}; image: url("{check}"); }}
QSlider::groove:horizontal {{ height: 4px; border-radius: 2px; background: {track}; }}
QSlider::sub-page:horizontal {{ border-radius: 2px; background: {accents[0]}; }}
QSlider::handle:horizontal {{ width: 16px; margin: -6px 0; border-radius: 8px; background: {accents[0]}; }}
QSlider::handle:horizontal:focus {{ background: {text}; }}
QScrollArea, QWidget#page {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: {track}; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
QProgressBar {{ background: {track}; border: none; border-radius: 2px; }}
QProgressBar::chunk {{ background: {accents[0]}; border-radius: 2px; }}
"""


def apply(app, name):
    colors = THEMES.get(name, THEMES["dark"])
    app.setStyle("Fusion")
    font = QFont("Segoe UI")
    font.setPixelSize(14)
    app.setFont(font)
    palette = QPalette()
    for role, key in ((QPalette.Window, "page"), (QPalette.Base, "card"), (QPalette.AlternateBase, "card"),
                      (QPalette.Button, "raised"), (QPalette.Text, "text"), (QPalette.WindowText, "text"),
                      (QPalette.ButtonText, "text"), (QPalette.ToolTipBase, "card"), (QPalette.ToolTipText, "text"),
                      (QPalette.HighlightedText, "page")):
        palette.setColor(role, QColor(colors[key]))
    for role in (QPalette.Highlight, QPalette.Link):
        palette.setColor(role, QColor(colors["accents"][0]))
    app.setPalette(palette)
    app.setStyleSheet(STYLE.format(chevron=asset("icons/chevron-down.svg").as_posix(),
                                   check=asset("icons/check.svg").as_posix(), **colors))
    return colors


def line_icon(name, color=ICON, size=20):
    scale = QGuiApplication.instance().devicePixelRatio()
    pixmap = QPixmap(round(size * scale), round(size * scale))
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(asset(f"icons/{name}.svg").read_bytes().replace(b"currentColor", color.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def match_title_bar(window, name):
    """Windows draws the title bar itself, so ask it for the dark one."""
    if sys.platform == "win32":
        dark = ctypes.c_int(name != "light")
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(int(window.winId())), 20, ctypes.byref(dark), 4)
