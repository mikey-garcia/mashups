"""Shared visual treatment for the editor and its dialogs."""
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import QCheckBox, QComboBox, QStyle, QStyleOptionButton

STYLE = """
QWidget {
    color: #e9ecf2;
    font-family: "Segoe UI", "Inter", "DejaVu Sans", sans-serif;
    font-size: 13px;
    selection-background-color: #cc713a;
    selection-color: #fff;
}
QMainWindow, QWidget#workspace, QDialog, QMessageBox { background: #101216; }
QFrame#header, QFrame#transport { background:#191c22; border-radius:12px; }
QFrame#panel { background:#191c22; border-radius:12px; }
QWidget#inspectorContent, QWidget#inspectorViewport, QScrollArea#inspectorScroll { background:#191c22; }
QFrame#timelineShell { background:#15181d; border:1px solid #262b34; border-radius:12px; }
QFrame#separator { background:#30353e; min-height:1px; max-height:1px; border:0; }
QFrame#emptyCard { background:#191d24; border:1px solid #2b3039; border-radius:16px; }
QPushButton#navTab { background:transparent; border-color:transparent; color:#aab4c1; padding:7px 17px; }
QPushButton#navTab:checked { background:#39302a; color:#f5b27d; border-color:#644b37; font-weight:700; }
QPushButton#navTab:hover { background:#282d35; color:#f2f3f6; }
QPushButton#genre { padding:4px 9px; min-height:20px; border-radius:6px; font-size:12px; font-weight:500; }
QPushButton#genre:checked { background:#443328; color:#ffd1ad; border-color:#9b643f; }
QFrame#videoCard { background:#191d24; border:1px solid #303743; border-radius:8px; }
QWidget#mediaResults { background:#101216; }
QLabel#videoTitle { color:#edf0f5; font-size:14px; font-weight:650; }
QTreeWidget { background:#14181e; alternate-background-color:#1a1f26; border:1px solid #303743; border-radius:7px; color:#e5eaf0; }
QTreeWidget::item { min-height:35px; padding:5px; border-bottom:1px solid #252c35; }
QTreeWidget::item:selected { background:#3e3027; color:#ffceaa; }
QTreeWidget::indicator { width:16px; height:16px; border:1px solid #778393; border-radius:3px; background:#111419; }
QTreeWidget::indicator:checked { background:#f2a15f; border:1px solid #f2a15f; }
QHeaderView::section { background:#242a34; color:#aeb9c8; padding:9px; border:0; border-right:1px solid #363e4a; }
QLabel#brand { color:#f7f1e9; font-weight:750; font-size:20px; letter-spacing:1px; }
QLabel#projectName { color:#9ea6b2; font-size:13px; }
QLabel#heading { color:#f0f2f6; font-size:17px; font-weight:650; }
QLabel#hero { color:#f4f5f8; font-size:29px; font-weight:650; }
QLabel#selectedTitle { color:#f0f2f6; font-size:19px; font-weight:650; }
QLabel#muted { color:#9ca5b4; font-size:12px; }
QLabel#section { color:#a5afbe; font-size:11px; font-weight:700; }
QLabel#clock { color:#f7f3ec; font-family:"Cascadia Mono","Consolas","DejaVu Sans Mono",monospace; font-size:25px; font-weight:600; }
QLabel#duration { color:#9da7b6; font-family:"Cascadia Mono","Consolas","DejaVu Sans Mono",monospace; font-size:12px; }
QPushButton, QToolButton {
    background:#252a32; border:1px solid #323943; border-radius:7px;
    min-height:22px; padding:7px 12px; color:#eef1f5; font-weight:550;
}
QPushButton:hover, QToolButton:hover { background:#303742; border-color:#4b5564; }
QPushButton:pressed, QToolButton:pressed { background:#20242a; }
QPushButton:disabled, QToolButton:disabled { color:#626b78; background:#1d2127; border-color:#2a3038; }
QPushButton#accent { background:#f2a15f; border-color:#f2a15f; color:#20150d; font-weight:700; }
QPushButton#accent:hover { background:#ffb878; border-color:#ffb878; }
QPushButton#accent:pressed { background:#d7874b; }
QPushButton#accent:disabled { background:#3e3028; border-color:#47382d; color:#8e7461; }
QPushButton#quiet { background:transparent; border-color:transparent; color:#bbc3d0; }
QPushButton#quiet:hover { background:#292e36; color:#f4f5f7; }
QPushButton#quiet:disabled { background:transparent; border-color:transparent; color:#5c6572; }
QPushButton#danger { background:transparent; border:1px solid #3c3338; color:#dba0a0; }
QPushButton#danger:hover { background:#442d30; }
QPushButton#danger:disabled { color:#626b78; border-color:#2a3038; }
QPushButton#disclosure { background:transparent; border:0; text-align:left; color:#aeb8c7; padding:6px 0; }
QPushButton#disclosure:hover { color:#f2a15f; }
QPushButton::menu-indicator { subcontrol-position:right center; subcontrol-origin:padding; width:12px; }
QMenu { background:#20242b; border:1px solid #3b424e; border-radius:8px; padding:5px; }
QMenu::item { min-height:22px; border-radius:5px; padding:7px 28px 7px 12px; }
QMenu::item:selected { background:#3b332d; color:#ffd0a6; }
QMenu::item:disabled { color:#646c78; }
QMenu::separator { background:#343a43; height:1px; margin:5px 8px; }
QLineEdit, QDoubleSpinBox, QComboBox {
    background:#111419; border:1px solid #313844; border-radius:6px; padding:6px 9px;
    min-height:23px;
}
QLineEdit:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color:#f2a15f; }
QLineEdit:disabled, QDoubleSpinBox:disabled, QComboBox:disabled { color:#68717f; }
QComboBox::drop-down { border:0; width:26px; }
QComboBox::down-arrow { image:none; }
QAbstractItemView { background:#20242b; border:1px solid #3b424e; selection-background-color:#3b332d; }
QCheckBox, QRadioButton { spacing:8px; color:#bbc3d0; }
QCheckBox::indicator, QRadioButton::indicator {
 width:16px; height:16px; border:1px solid #626d7c; background:#14181e;
}
QCheckBox::indicator { border-radius:4px; }
QRadioButton::indicator { border-radius:9px; }
QCheckBox::indicator:checked, QRadioButton::indicator:checked { background:#f2a15f; border-color:#f2a15f; }
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled { border-color:#3a424f; background:#242a32; }
QSlider::groove:horizontal { height:4px; background:#353c48; border-radius:2px; }
QSlider::sub-page:horizontal { background:#c98a57; border-radius:2px; }
QSlider::handle:horizontal { background:#e5e8ed; border:1px solid #c3c9d3; width:13px; margin:-5px 0; border-radius:7px; }
QProgressBar { border:0; background:#363d47; height:5px; border-radius:2px; }
QProgressBar::chunk { background:#f2a15f; border-radius:2px; }
QScrollArea, QAbstractScrollArea { border:0; background:transparent; }
QScrollBar:horizontal { height:10px; background:#161a20; margin:0; }
QScrollBar:vertical { width:10px; background:#161a20; margin:0; }
QScrollBar::handle:horizontal, QScrollBar::handle:vertical { background:#444d5b; border-radius:4px; min-width:24px; min-height:24px; }
QScrollBar::handle:hover { background:#647184; }
QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; }
QScrollBar::add-page, QScrollBar::sub-page { background:none; }
QToolTip { background:#2a3038; color:#fff; border:1px solid #454d58; padding:5px; }
"""



def apply_theme(app):
    """Use a dark native palette as well as QSS (including spinbox arrows)."""
    app.setStyle("Fusion")
    palette = QPalette()
    for role, value in (
        (QPalette.ColorRole.Window, "#191c22"),
        (QPalette.ColorRole.WindowText, "#e9ecf2"),
        (QPalette.ColorRole.Base, "#111419"),
        (QPalette.ColorRole.AlternateBase, "#20252d"),
        (QPalette.ColorRole.Text, "#e9ecf2"),
        (QPalette.ColorRole.Button, "#252a32"),
        (QPalette.ColorRole.ButtonText, "#e9ecf2"),
        (QPalette.ColorRole.Highlight, "#f2a15f"),
        (QPalette.ColorRole.HighlightedText, "#20150d"),
        (QPalette.ColorRole.PlaceholderText, "#758090"),
        (QPalette.ColorRole.Mid, "#343c48"),
        (QPalette.ColorRole.ToolTipBase, "#222832"),
        (QPalette.ColorRole.ToolTipText, "#e9ecf2"),
    ):
        palette.setColor(role, QColor(value))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#626b78"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#626b78"))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)



class CheckBox(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        rect = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, opt, self)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#20150d"), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        x, y = rect.center().x(), rect.center().y()
        painter.drawLine(QPointF(x-4,y), QPointF(x-1,y+3))
        painter.drawLine(QPointF(x-1,y+3), QPointF(x+5,y-4))


class ComboBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#aab5c4"), 1.5))
        x, y = self.width()-14, self.height()/2
        painter.drawLine(QPointF(x-4,y-2), QPointF(x,y+2))
        painter.drawLine(QPointF(x,y+2), QPointF(x+4,y-2))
