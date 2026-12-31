"""Focused import, separation and audio settings dialogs."""
from urllib.parse import urlsplit
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QRadioButton, QVBoxLayout,
)
from desktop.ui.theme import CheckBox, ComboBox


def heading(text, name="heading"):
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def dialog_layout(dialog, width=460):
    dialog.setMinimumWidth(width)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(24, 24, 24, 24)
    layout.setSpacing(14)
    return layout


def dialog_buttons(dialog, layout, accept):
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
    confirm.setText(accept)
    confirm.setObjectName("accent")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return confirm


def valid_url(value):
    try:
        url=urlsplit(value.strip())
        return url.scheme in ("http", "https") and bool(url.hostname) and not any(c.isspace() for c in value.strip())
    except ValueError:
        return False


class LinkImportDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Import from link")
        layout = dialog_layout(self, 510)
        layout.addWidget(heading("Import from a link", "hero"))
        layout.addWidget(heading("Download a single authorized audio or video source and add its audio to your timeline.", "muted"))
        layout.addWidget(heading("Media URL", "section"))
        row = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://…")
        row.addWidget(self.url, 1)
        paste = QPushButton("Paste")
        paste.clicked.connect(lambda: self.url.setText(QApplication.clipboard().text().strip()))
        row.addWidget(paste)
        layout.addLayout(row)
        self.permission = CheckBox("I own this media or have permission to download it.")
        layout.addWidget(self.permission)
        self.confirm = dialog_buttons(self, layout, "Import audio")
        self.confirm.setEnabled(False)
        self.url.textChanged.connect(self.validate)
        self.permission.toggled.connect(self.validate)
        self.url.setFocus()

    def validate(self, *_):
        self.confirm.setEnabled(self.permission.isChecked() and valid_url(self.url.text()))

    def accept(self):
        if self.permission.isChecked() and valid_url(self.url.text()):
            super().accept()

    def value(self):
        return self.url.text().strip()


class SeparationDialog(QDialog):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Isolate audio")
        layout = dialog_layout(self, 470)
        layout.addWidget(heading("What do you want to keep?", "hero"))
        layout.addWidget(heading(title, "muted"))
        self.choices = {}
        for key, text in (
            ("vocals", "Vocals only"),
            ("instrumental", "Instrumental only"),
            ("two", "Vocals + instrumental (two tracks)"),
            ("four", "Vocals, drums, bass + other (four tracks)"),
        ):
            radio = QRadioButton(text)
            layout.addWidget(radio)
            self.choices[key] = radio
        self.choices["two"].setChecked(True)
        layout.addWidget(heading("Your original song stays in the project. Separation may take a few minutes.", "muted"))
        dialog_buttons(self, layout, "Isolate")

    def value(self):
        return next(key for key, radio in self.choices.items() if radio.isChecked())


class AudioSettingsDialog(QDialog):
    def __init__(self, engine, device, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Audio settings")
        layout=dialog_layout(self, 490)
        layout.addWidget(heading("Audio settings", "hero"))
        form=QFormLayout()
        self.quality=ComboBox()
        self.quality.addItem("High quality (pitch and speed)", "rubberband")
        self.quality.addItem("Compatibility (speed only)", "atempo")
        self.quality.setCurrentIndex(self.quality.findData(engine))
        form.addRow("Audio processing", self.quality)
        layout.addLayout(form)
        layout.addWidget(heading("High quality uses Rubber Band to change pitch and speed independently. Compatibility mode works with more FFmpeg builds, but cannot change pitch.", "muted"))
        form=QFormLayout()
        self.device=ComboBox()
        self.device.addItem("CPU (works on most computers)", "cpu")
        self.device.addItem("NVIDIA GPU (CUDA)", "cuda")
        self.device.setCurrentIndex(self.device.findData(device))
        form.addRow("Voice isolation", self.device)
        layout.addLayout(form)
        layout.addWidget(heading("GPU acceleration requires compatible NVIDIA hardware and PyTorch. Both options use Demucs.", "muted"))
        dialog_buttons(self, layout, "Apply settings")

    def values(self):
        return self.quality.currentData(), self.device.currentData()
