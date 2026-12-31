"""Colours, fonts, style sheet and line icons."""
import ctypes
import sys

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QGuiApplication, QPainter, QPalette, QPixmap
from PyQt5.QtSvg import QSvgRenderer

from lingua.paths import asset

THEMES = {
    "dark": {"side": "#111214", "page": "#16171A", "card": "#1D1E22", "raised": "#2A2C31", "hover": "#34363C",
             "line": "rgba(236, 238, 242, 8%)", "text": "#ECEEF2", "second": "#A6A9B1", "muted": "#8A8E97",
             "error": "#F87171"},
    "light": {"side": "#F1F2F4", "page": "#F8F9FA", "card": "#FFFFFF", "raised": "#ECEEF1", "hover": "#E0E3E8",
              "line": "rgba(22, 24, 29, 10%)", "text": "#16181D", "second": "#50545D", "muted": "#6A6F79",
              "error": "#B91C1C"},
}
ACCENTS = {"Yellow": "#F2CF63", "White": "#FFFFFF", "Green": "#7FD6A0", "Blue": "#7DB8F0", "Orange": "#F2A065",
           "Pink": "#EE9BC0"}
ICON = "#8A8E97"  # readable on both themes
TILE = "#4A4D53"  # behind a line icon or a letter that stands in for a picture
# Chinese and Japanese share characters that each language draws differently.
GLYPHS = {"ja": "Yu Gothic UI", "zh": "Microsoft YaHei UI", "ko": "Malgun Gothic"}

# Every control has a border of 2 px that only shows with the keyboard focus, so nothing moves when it appears.
STYLE = """
QWidget#window, QDialog {{ background: {page}; }}
QWidget#side {{ background: {side}; }}
QScrollArea, QWidget#page {{ background: transparent; border: none; }}
QLabel {{ background: transparent; }}
QLabel#title, QLabel#figure {{ font-size: 22px; font-weight: 600; }}
QLabel#section {{ font-size: 14px; font-weight: 600; }}
QLabel#name {{ font-size: 15px; font-weight: 600; }}
QLabel#second {{ font-size: 13px; color: {second}; }}
QLabel#muted {{ font-size: 13px; color: {muted}; }}
QLabel#value {{ color: {second}; }}
QLabel#accent {{ font-size: 13px; color: {ink}; }}
QLabel#error {{ font-size: 13px; color: {error}; }}
QFrame#card {{ background: {card}; border: 1px solid {line}; border-radius: 12px; }}
QFrame#sheet {{ background: {card}; border: 1px solid {line}; }}
QFrame#row, QFrame#cell {{ border: none; }}
QFrame#row[later="true"] {{ border-top: 1px solid {line}; }}
QFrame#cell[later="true"] {{ border-left: 1px solid {line}; }}
QPushButton {{ background: {raised}; color: {text}; border: 2px solid transparent; border-radius: 8px;
               min-height: 32px; padding: 0 12px; }}
QPushButton:hover {{ background: {hover}; }}
QPushButton:focus {{ border-color: {text}; }}
QPushButton:disabled {{ color: {muted}; }}
QFrame#row QPushButton {{ min-height: 28px; padding: 0 10px; }}
QPushButton#main {{ background: {text}; color: {page}; font-weight: 600; }}
QPushButton#main:hover {{ background: {second}; }}
QPushButton#main:focus {{ border-color: {muted}; }}
QPushButton#main:disabled {{ background: {raised}; color: {muted}; }}
QPushButton#nav {{ background: transparent; color: {second}; text-align: left; min-height: 0; padding: 6px 10px; }}
QPushButton#nav:hover {{ color: {text}; }}
QPushButton#nav:checked {{ background: {raised}; color: {text}; }}
QPushButton#nav:focus {{ border-color: {text}; }}
QPushButton#add {{ background: transparent; border: 1px solid {line}; border-radius: 12px; text-align: left;
    min-height: 82px; }}
QPushButton#add:hover {{ background: {card}; }}
QPushButton#add:focus {{ border: 2px solid {text}; min-height: 80px; }}
QPushButton#quiet, QPushButton#gear, QFrame#row QPushButton#gear, QPushButton#earlier, QPushButton#word {{
    background: transparent; }}
QPushButton#quiet {{ color: {second}; }}
QPushButton#quiet:hover, QPushButton#gear:hover, QFrame#row QPushButton#gear:hover, QPushButton#earlier:hover,
QPushButton#word:hover, QPushButton#word:checked {{ background: {raised}; color: {text}; }}
QPushButton#gear, QFrame#row QPushButton#gear {{ min-height: 28px; min-width: 28px; padding: 0; }}
QPushButton#gear::menu-indicator {{ image: none; width: 0; }}
QPushButton#earlier, QPushButton#word {{ min-height: 0; padding: 0; }}
QFrame#segments {{ background: {page}; border: 1px solid {line}; border-radius: 8px; }}
QFrame#segments QPushButton {{ background: transparent; color: {second}; border-radius: 6px; min-height: 24px;
                               padding: 0 14px; }}
QFrame#segments QPushButton:hover {{ color: {text}; }}
QFrame#segments QPushButton:checked {{ background: {raised}; color: {text}; }}
QFrame#segments QPushButton:focus {{ border-color: {text}; }}
QComboBox, QSpinBox {{ background: {raised}; color: {text}; border: 2px solid transparent; border-radius: 8px;
                       min-height: 28px; padding: 0 10px; }}
QLineEdit {{ background: {page}; color: {text}; border: 2px solid {raised}; border-radius: 8px; min-height: 28px;
             padding: 0 10px; }}
QSpinBox QLineEdit {{ background: transparent; border: none; min-height: 0; padding: 0; }}
QComboBox:hover {{ background: {hover}; }}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus {{ border-color: {text}; }}
QSpinBox QLineEdit:focus {{ border: none; }}
QComboBox:disabled {{ color: {muted}; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox::down-arrow {{ image: url("{chevron}"); width: 16px; height: 16px; }}
QComboBox QAbstractItemView {{ background: {card}; color: {text}; border: 1px solid {line}; outline: none;
                               selection-background-color: {raised}; selection-color: {text}; }}
QMenu {{ background: {card}; color: {text}; border: 1px solid {raised}; padding: 4px; }}
QMenu::item {{ padding: 8px 24px; border-radius: 4px; }}
QMenu::item:selected {{ background: {raised}; }}
QMenu::item:disabled {{ color: {muted}; }}
QMenu::separator {{ height: 1px; background: {line}; margin: 4px 0; }}
QToolTip {{ background: {raised}; color: {text}; border: 1px solid {raised}; padding: 4px; }}
QRadioButton, QCheckBox {{ border: 2px solid transparent; border-radius: 8px; padding: 2px; spacing: 8px; }}
QRadioButton:focus, QCheckBox:focus {{ border-color: {text}; }}
QRadioButton::indicator, QCheckBox::indicator {{ width: 14px; height: 14px; border: 2px solid {muted}; }}
QRadioButton::indicator {{ border-radius: 9px; }}
QRadioButton::indicator:checked {{ width: 8px; height: 8px; border: 5px solid {ink}; }}
QCheckBox::indicator {{ border-radius: 4px; }}
QCheckBox::indicator:checked {{ border-color: {ink}; background: {ink}; image: url("{check}"); }}
QSlider {{ border: 2px solid transparent; border-radius: 8px; min-height: 20px; padding: 0 2px; }}
QSlider:focus {{ border-color: {text}; }}
QSlider::groove:horizontal {{ height: 4px; border-radius: 2px; background: {raised}; }}
QSlider::sub-page:horizontal {{ border-radius: 2px; background: {ink}; }}
QSlider::handle:horizontal {{ width: 16px; margin: -6px 0; border-radius: 8px; background: {text}; }}
QTextBrowser {{ background: transparent; color: {text}; border: 2px solid transparent; border-radius: 8px;
                selection-background-color: {hover}; selection-color: {text}; }}
QTextBrowser#list {{ background: {card}; border: 1px solid {line}; border-radius: 12px; padding: 1px; }}
QTextBrowser:focus, QTextBrowser#list:focus {{ border: 2px solid {text}; padding: 0; }}
QSpinBox::up-button, QSpinBox::down-button {{ background: transparent; border: none; width: 24px; }}
QSpinBox::up-arrow {{ image: url("{up}"); width: 12px; height: 12px; }}
QSpinBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 12px; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QTextBrowser#list QScrollBar:vertical {{ width: 12px; margin: 8px 4px 8px 0; }}
QScrollBar::handle:vertical {{ background: {hover}; border-radius: 4px; min-height: 32px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
QProgressBar {{ background: {raised}; border: none; border-radius: 2px; }}
QProgressBar::chunk {{ background: {ink}; border-radius: 2px; }}
"""


def _light(color):
    """How bright a colour looks, from 0 to 1, as WCAG 2 counts it."""
    parts = (value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in color.getRgbF()[:3])
    return sum(part * weight for part, weight in zip(parts, (0.2126, 0.7152, 0.0722)))


def contrast(one, other):
    low, high = sorted((_light(QColor(one)), _light(QColor(other))))
    return (high + 0.05) / (low + 0.05)


def readable(accent, back):
    """The accent, darkened or lightened until it can be read on this colour."""
    end = 0 if _light(QColor(back)) > 0.18 else 255  # 0.18 has the same contrast to black and to white
    color = QColor(accent)
    for step in range(101):
        mixed = QColor(*(round(part + (end - part) * step / 100) for part in color.getRgb()[:3])).name()
        if contrast(mixed, back) >= 4.5:
            break
    return mixed


def palette(name, accent=ACCENTS["Yellow"]):
    """The colours of a theme. "ink" is the accent the way the app window shows it."""
    colors = THEMES.get(name, THEMES["dark"])
    return {**colors, "ink": readable(accent, colors["card"])}


def apply(app, name, accent=ACCENTS["Yellow"]):
    colors = palette(name, accent)
    app.setStyle("Fusion")
    app.setFont(font(14))
    roles = QPalette()
    for role, key in ((QPalette.Window, "page"), (QPalette.Base, "card"), (QPalette.AlternateBase, "card"),
                      (QPalette.Button, "raised"), (QPalette.Text, "text"), (QPalette.WindowText, "text"),
                      (QPalette.ButtonText, "text"), (QPalette.ToolTipBase, "raised"), (QPalette.ToolTipText, "text"),
                      (QPalette.Highlight, "hover"), (QPalette.HighlightedText, "text"), (QPalette.Link, "second")):
        roles.setColor(role, QColor(colors[key]))
    roles.setColor(QPalette.Disabled, QPalette.WindowText, QColor(colors["muted"]))
    app.setPalette(roles)
    check = "check" if name == "light" else "check-dark"  # the accent behind it is dark or light in the same way
    app.setStyleSheet(STYLE.format(up=asset("icons/chevron-up.svg").as_posix(), chevron=asset("icons/chevron-down.svg").as_posix(),
                                   check=asset(f"icons/{check}.svg").as_posix(), **colors))
    return colors


def font(size, language="en", family="", weight=QFont.Normal):
    result = QFont()
    result.setFamilies(list(filter(None, (family, GLYPHS.get(language), "Segoe UI"))))
    result.setPixelSize(max(9, round(size)))
    result.setWeight(weight)
    return result


def line_icon(name, color=ICON, size=20, gap=0):
    """gap: empty pixels on the right, because Qt has no setting for the space between an icon and its text."""
    scale = QGuiApplication.instance().devicePixelRatio()
    pixmap = QPixmap(round((size + gap) * scale), round(size * scale))
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(asset(f"icons/{name}.svg").read_bytes().replace(b"currentColor", color.encode())).render(
        painter, QRectF(0, 0, pixmap.height(), pixmap.height()))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def match_title_bar(window, name):
    """Windows draws the title bar itself, so ask it for the dark one, in the colour of the sidebar."""
    if sys.platform == "win32":
        side = QColor(THEMES.get(name, THEMES["dark"])["side"])
        for attribute, value in ((20, name != "light"), (35, side.red() | side.green() << 8 | side.blue() << 16)):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(int(window.winId())), attribute,
                                                       ctypes.byref(ctypes.c_int(value)), 4)
