"""Mashups native editor; all separation and rendering use the CLI's engines."""
from copy import deepcopy
from pathlib import Path
import sys
import math
import tempfile
import uuid

from PySide6.QtCore import Qt, QThread, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QApplication, QDialog, QDoubleSpinBox, QAbstractSpinBox,
    QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QProgressBar, QPushButton, QSlider, QVBoxLayout, QWidget,
    QMenu, QScrollArea, QStackedWidget, QSizePolicy,
)

from desktop.editor.render import render
from desktop.editor.timeline import Timeline
from desktop.publisher.publisher import publish
from desktop.ui import session
from desktop.ui.timeline_view import TimelineView
from shared.models import Project, Clip
from desktop.ui.media import MediaWorkspace, StudioTab, MIME
import json


from desktop.ui.theme import STYLE, apply_theme, CheckBox
from desktop.ui.dialogs import (
    AudioSettingsDialog, LinkImportDialog, SeparationDialog, heading,
    dialog_layout, dialog_buttons,
)


class Job(QThread):
    progress = Signal(str)

    def __init__(self, operation, parent=None):
        super().__init__(parent)
        self.operation = operation
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.operation(self.progress.emit)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class ExportDialog(QDialog):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export MP3")
        layout = dialog_layout(self, 480)
        layout.addWidget(heading("Export your mix", "hero"))
        layout.addWidget(heading("Save a finished MP3 with your preferred title and artist.", "muted"))
        form = QFormLayout()
        self.title = QLineEdit(title)
        self.artist = QLineEdit("Shnatty")
        self.album = QLineEdit("Mashups")
        self.year = QLineEdit()
        self.genre = QLineEdit()
        self.comments = QLineEdit()
        self.artwork = QLineEdit()
        form.addRow("Title", self.title)
        form.addRow("Artist", self.artist)
        layout.addLayout(form)
        more = QPushButton("＋  Additional metadata")
        more.setObjectName("disclosure")
        more.setCheckable(True)
        layout.addWidget(more)
        extra = QWidget()
        extra_form = QFormLayout(extra)
        extra_form.setContentsMargins(0, 0, 0, 0)
        for label, field in (("Album", self.album), ("Year", self.year),
                             ("Genre", self.genre), ("Comments", self.comments)):
            extra_form.addRow(label, field)
        art = QHBoxLayout()
        browse = QPushButton("Browse")
        browse.clicked.connect(self.browse)
        art.addWidget(self.artwork)
        art.addWidget(browse)
        extra_form.addRow("Artwork", art)
        extra.hide()
        more.toggled.connect(extra.setVisible)
        more.toggled.connect(lambda on: more.setText("−  Additional metadata" if on else "＋  Additional metadata"))
        layout.addWidget(extra)
        dialog_buttons(self, layout, "Choose destination")

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Artwork", "", "Images (*.png *.jpg *.jpeg)")
        if path:
            self.artwork.setText(path)

    def values(self):
        return dict(title=self.title.text(), artist=self.artist.text(), album=self.album.text(),
                    year=self.year.text(), genre=self.genre.text(), comments=self.comments.text(),
                    artwork=self.artwork.text() or None)


class MainWindow(QMainWindow):
    def __init__(self, work_dir=None):
        super().__init__()
        self.setWindowTitle("Mashups")
        self.resize(1380, 820)
        self.setMinimumSize(980, 620)
        self.setAcceptDrops(True)
        self.project = Project("Untitled mashup", bpm=120.)
        self.waves = {}
        self.work = Path(work_dir or Path.cwd()/"projects"/"studio").resolve()
        self.path = None
        self.dirty = False
        self.history = []
        self.future = []
        self.before = None
        self.job = None
        self.job_callback = None
        self.temp = tempfile.TemporaryDirectory(prefix="mashups-preview-", ignore_cleanup_errors=True)
        self.preview_path = None
        self.pending_play = None
        self.setting_fields = False
        self.resetting_player = False
        self.active_index = -1
        self.audio_engine = "rubberband"
        self.separation_device = "cpu"
        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.output.setVolume(.75)
        self.player.setAudioOutput(self.output)
        self.player.positionChanged.connect(self.position_changed)
        self.player.mediaStatusChanged.connect(self.media_status)
        self.player.playbackStateChanged.connect(self.update_play_button)
        self.player.errorOccurred.connect(self.playback_error)
        self.build_ui()
        self.install_actions()
        self.refresh()

    def build_ui(self):
        central = QWidget()
        central.setObjectName("workspace")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(12)

        navigation = QFrame()
        navigation.setObjectName("header")
        nav = QHBoxLayout(navigation)
        nav.setContentsMargins(16,9,16,9)
        nav.setSpacing(8)
        brand = QLabel("MASHUPS")
        brand.setObjectName("brand")
        nav.addWidget(brand)
        nav.addSpacing(22)
        self.nav_buttons = {}
        for name in ("Studio","Discover","Library","Download queue"):
            tab = StudioTab(name) if name=="Studio" else QPushButton(name)
            tab.setObjectName("navTab")
            tab.setCheckable(True)
            tab.clicked.connect(lambda checked,n=name:self.show_page(n))
            self.nav_buttons[name]=tab
            nav.addWidget(tab)
        nav.addStretch()
        root.addWidget(navigation)
        self.pages = QStackedWidget()
        root.addWidget(self.pages,1)
        self.studio_page = QWidget()
        self.pages.addWidget(self.studio_page)
        self.media = MediaWorkspace(self.work,self.player.pause,lambda:self.separation_device,self)
        self.pages.addWidget(self.media.discover)
        self.pages.addWidget(self.media.library)
        self.pages.addWidget(self.media.queue)
        self.page_widgets = {"Studio":self.studio_page,"Discover":self.media.discover,
                             "Library":self.media.library,"Download queue":self.media.queue}
        self.media.queue_count.connect(self.update_queue_count)
        self.media.studio_import.connect(self.add_library_song)
        self.nav_buttons["Studio"].dropped.connect(self.media.send_to_studio)
        self.update_queue_count(len(self.media.catalog.queue_entries()))
        self.nav_buttons["Studio"].setChecked(True)
        root = QVBoxLayout(self.studio_page)
        root.setContentsMargins(0,0,0,0)
        root.setSpacing(10)

        self.tools = QFrame()
        self.tools.setObjectName("header")
        top = QHBoxLayout(self.tools)
        top.setContentsMargins(16, 12, 16, 12)
        top.setSpacing(9)
        self.project_name = QLabel()
        self.project_name.setObjectName("projectName")
        self.project_name.setTextFormat(Qt.TextFormat.PlainText)
        self.project_name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.project_name, 1)
        self.project_button = QPushButton("Project")
        self.project_button.setObjectName("quiet")
        self.project_menu = QMenu(self.project_button)
        self.project_button.setMenu(self.project_menu)
        top.addWidget(self.project_button)
        self.import_button = QPushButton("＋  Import audio")
        self.import_button.setMinimumWidth(153)
        self.import_menu = QMenu(self.import_button)
        self.import_button.setMenu(self.import_menu)
        top.addWidget(self.import_button)
        self.settings_button = self.button(top, "Settings", self.settings, "quiet")
        self.save_button = self.button(top, "Save", self.save)
        self.export_button = self.button(top, "Export MP3", self.export, "accent")
        root.addWidget(self.tools)

        main = QHBoxLayout()
        main.setSpacing(12)
        timeline_shell = QFrame()
        timeline_shell.setObjectName("timelineShell")
        arrangement = QVBoxLayout(timeline_shell)
        arrangement.setContentsMargins(12, 12, 12, 10)
        arrangement.setSpacing(10)
        timeline_tools = QHBoxLayout()
        timeline_tools.setSpacing(8)
        timeline_tools.addWidget(heading("Arrangement"))
        self.track_count = heading("", "muted")
        timeline_tools.addWidget(self.track_count)
        timeline_tools.addStretch()
        self.undo_button = self.button(timeline_tools, "Undo", self.undo, "quiet")
        self.redo_button = self.button(timeline_tools, "Redo", self.redo, "quiet")
        self.split_button = self.button(timeline_tools, "Split", self.split)
        self.split_button.setToolTip("Split the selected clip at the playhead (Ctrl+K)")
        self.delete_button = self.button(timeline_tools, "Delete", self.delete, "quiet")
        arrangement.addLayout(timeline_tools)

        self.canvas = QStackedWidget()
        self.view = TimelineView()
        self.view.selected.connect(self.select)
        self.view.edit_started.connect(self.begin_edit)
        self.view.edited.connect(self.finish_edit)
        self.view.seeked.connect(self.seek)
        self.canvas.addWidget(self.view)
        self.empty = QWidget()
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.setContentsMargins(18, 16, 18, 16)
        card = QFrame()
        card.setObjectName("emptyCard")
        card.setMaximumWidth(470)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(36, 38, 36, 38)
        card_layout.setSpacing(15)
        hero = heading("Start your mashup", "hero")
        hero.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(hero)
        description = heading("Drop two audio files here, or bring in audio from your computer or a link.", "muted")
        description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(description)
        empty_buttons = QHBoxLayout()
        self.button(empty_buttons, "Choose audio files", self.pick_files, "accent")
        self.button(empty_buttons, "Import from link", self.pick_link)
        card_layout.addLayout(empty_buttons)
        empty_layout.addWidget(card)
        self.canvas.addWidget(self.empty)
        arrangement.addWidget(self.canvas, 1)

        editing = QHBoxLayout()
        editing.setSpacing(8)
        self.target = QDoubleSpinBox()
        self.target.setRange(20,300)
        self.target.setDecimals(2)
        self.target.setSuffix(" BPM")
        self.target.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.target.setValue(120.)
        self.target.setToolTip("The tempo of your mashup. Match individual songs to this tempo below.")
        self.target.editingFinished.connect(self.change_target)
        editing.addWidget(heading("Project", "muted"))
        editing.addWidget(self.target)
        self.snap = CheckBox("Snap to beat")
        self.snap.setToolTip("Align clip movements and trims to the project beat grid.")
        self.snap.toggled.connect(self.set_snap)
        editing.addWidget(self.snap)
        editing.addStretch()
        editing.addWidget(heading("Zoom", "muted"))
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(0, 100)
        self.zoom.setValue(round(math.log(36) / math.log(250) * 100))
        self.zoom.setFixedWidth(105)
        self.zoom.valueChanged.connect(lambda v: self.view.zoom(250 ** (v / 100)))
        editing.addWidget(self.zoom)
        self.fit_button = self.button(editing, "Fit", self.fit)
        arrangement.addLayout(editing)
        main.addWidget(timeline_shell, 1)

        self.inspector = QFrame()
        self.inspector.setObjectName("panel")
        self.inspector.setFixedWidth(288)
        outer = QVBoxLayout(self.inspector)
        outer.setContentsMargins(14,14,14,12)
        outer.setSpacing(12)
        outer.addWidget(heading("Clip controls"))
        self.inspector_stack = QStackedWidget()
        no_selection = QWidget()
        no_layout = QVBoxLayout(no_selection)
        no_layout.setContentsMargins(0,0,0,0)
        no_layout.addWidget(heading("Select a clip", "selectedTitle"))
        no_layout.addWidget(heading("Click a waveform or track name to isolate vocals, adjust volume, pitch and speed, or edit its timing.", "muted"))
        no_layout.addStretch()
        self.inspector_stack.addWidget(no_selection)

        scroll = QScrollArea()
        scroll.setObjectName("inspectorScroll")
        scroll.viewport().setObjectName("inspectorViewport")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inspector_content = QWidget()
        self.inspector_content.setObjectName("inspectorContent")
        side = QVBoxLayout(self.inspector_content)
        side.setContentsMargins(0,0,1,4)
        side.setSpacing(10)
        self.clip_label = heading("", "selectedTitle")
        self.clip_label.setMaximumHeight(75)
        side.addWidget(self.clip_label)
        self.analysis_label = heading("", "muted")
        side.addWidget(self.analysis_label)
        self.separate_button = self.button(side, "Isolate vocals or instruments", self.separate, "accent")
        self.separate_button.setToolTip("Use Demucs to separate the original song.")
        self.analyze_button = self.button(side, "Detect tempo and key", self.analyze)
        self.match_button = self.button(side, "Match project tempo", self.match)
        self.match_button.setToolTip("Adjust this clip's speed to match the project BPM.")
        side.addWidget(self.separator())
        side.addWidget(heading("SOUND", "section"))

        self.fields = {}
        self.sliders = {}
        for name,label,low,high,step,decimals,suffix,tip in (
            ("gain_db","Volume",-60,24,1,1," dB","0 dB is the original volume. Lower values make the clip quieter."),
            ("pitch","Pitch",-24,24,1,1," st","Semitones: +12 raises pitch one octave, −12 lowers it."),
            ("stretch","Speed",50,200,1,1," %","100% is original speed. 125% is faster; 75% is slower."),
        ):
            group = QHBoxLayout()
            group.addWidget(heading(label, "muted"))
            group.addStretch()
            field = self.make_field(name,low,high,step,decimals,suffix,tip)
            field.setFixedWidth(100)
            group.addWidget(field)
            side.addLayout(group)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(low,high)
            slider.setToolTip(tip)
            slider.valueChanged.connect(lambda value,n=name:self.slide_field(n,value))
            slider.sliderReleased.connect(lambda n=name:self.change_field(n))
            self.sliders[name]=slider
            side.addWidget(slider)
        side.addWidget(self.separator())
        self.timing_button = QPushButton("＋  Precise timing")
        self.timing_button.setObjectName("disclosure")
        self.timing_button.setCheckable(True)
        side.addWidget(self.timing_button)
        timing = QWidget()
        precise = QFormLayout(timing)
        precise.setContentsMargins(0,0,0,0)
        for name,label,low,high in (
            ("start","Position",0,86400),
            ("offset","Source start",0,86400),
            ("duration","Source length",.00001,86400),
        ):
            precise.addRow(label,self.make_field(name,low,high,.05,5," s","Time in seconds. You can also drag the waveform or its edges."))
        timing.hide()
        self.timing_button.toggled.connect(timing.setVisible)
        self.timing_button.toggled.connect(lambda on: self.timing_button.setText("−  Precise timing" if on else "＋  Precise timing"))
        side.addWidget(timing)
        side.addStretch()
        scroll.setWidget(self.inspector_content)
        self.inspector_stack.addWidget(scroll)
        outer.addWidget(self.inspector_stack,1)
        main.addWidget(self.inspector)
        root.addLayout(main,1)

        self.transport = QFrame()
        self.transport.setObjectName("transport")
        transport = QHBoxLayout(self.transport)
        transport.setContentsMargins(16,12,16,12)
        transport.setSpacing(12)
        self.play_button = self.button(transport, "Play", self.toggle_play, "accent")
        self.play_button.setMinimumWidth(100)
        self.play_button.setToolTip("Play / pause (Space)")
        self.stop_button = self.button(transport, "Stop", self.stop)
        self.clock = QLabel("00:00.00")
        self.clock.setObjectName("clock")
        self.clock.setMinimumWidth(120)
        transport.addWidget(self.clock)
        self.total_time = QLabel("/ 00:00.00")
        self.total_time.setObjectName("duration")
        transport.addWidget(self.total_time)
        transport.addStretch(1)
        transport.addWidget(heading("Master volume", "muted"))
        volume = QSlider(Qt.Orientation.Horizontal)
        volume.setRange(0,100)
        volume.setValue(75)
        volume.setFixedWidth(110)
        volume.valueChanged.connect(lambda value:self.output.setVolume(value/100))
        transport.addWidget(volume)
        root.addWidget(self.transport)

        bottom = QHBoxLayout()
        self.status = heading("Drop audio files to start.", "muted")
        bottom.addWidget(self.status,1)
        self.progress = QProgressBar()
        self.progress.setRange(0,0)
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(130)
        self.progress.hide()
        bottom.addWidget(self.progress)
        root.addLayout(bottom)

    def update_queue_count(self,count):
        self.nav_buttons["Download queue"].setText(f"Download queue ({count})" if count else "Download queue")

    def show_page(self,name):
        self.pages.setCurrentWidget(self.page_widgets[name])
        for key,tab in self.nav_buttons.items():
            tab.setChecked(key==name)
        if name=="Studio":
            self.media.library.stop()
            self.view.refresh()
        else:
            self.player.pause()
            self.media.refresh()
        self.update_controls()

    def add_library_song(self,song,path):
        if self.job:
            QMessageBox.information(self,"Studio busy","Wait for the current Studio operation to finish.")
            return
        self.show_page("Studio")
        self.invalidate()
        imported=Project("Imported",songs=[deepcopy(song)],clips=[Clip(path)])
        self.start_job("Loading library audio…",lambda progress:(imported,session.read_waveforms(imported,self.waves)),self.finish_import)

    def separator(self):
        line = QFrame()
        line.setObjectName("separator")
        line.setFixedHeight(1)
        return line

    def make_field(self, name, low, high, step, decimals, suffix, tooltip):
        box = QDoubleSpinBox()
        box.setRange(low,high)
        box.setDecimals(decimals)
        box.setSingleStep(step)
        box.setSuffix(suffix)
        box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        box.setToolTip(tooltip)
        box.setKeyboardTracking(False)
        box.editingFinished.connect(lambda n=name:self.change_field(n))
        self.fields[name]=box
        return box

    def slide_field(self, name, value):
        if self.setting_fields or self.job:
            return
        self.fields[name].setValue(value)
        if not self.sliders[name].isSliderDown():
            self.change_field(name)

    def button(self, layout, text, slot, style=None):
        button=QPushButton(text)
        if style:
            button.setObjectName(style)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    def install_actions(self):
        self.actions_by_name = {}
        for title,keys,callback,menu in (
            ("New project","Ctrl+N",self.new,self.project_menu),
            ("Open project…","Ctrl+O",self.open_project,self.project_menu),
            ("Save project","Ctrl+S",self.save,self.project_menu),
            ("Save project as…","Ctrl+Shift+S",lambda:self.save(True),self.project_menu),
            ("Audio files…","Ctrl+I",self.pick_files,self.import_menu),
            ("Import from link…","Ctrl+L",self.pick_link,self.import_menu),
            ("Undo","Ctrl+Z",self.undo,None),
            ("Redo","Ctrl+Y",self.redo,None),
            ("Play / pause","Space",self.toggle_play,None),
            ("Split","Ctrl+K",self.split,None),
            ("Delete","Delete",self.delete,None),
        ):
            action=QAction(title,self)
            action.setShortcut(QKeySequence(keys))
            action.triggered.connect(callback)
            self.addAction(action)
            if menu is not None:
                menu.addAction(action)
            self.actions_by_name[title]=action

    def engine_name(self):
        return self.audio_engine

    def settings(self):
        if self.job:
            return
        dialog = AudioSettingsDialog(self.audio_engine, self.separation_device, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            engine, device = dialog.values()
            if engine != self.audio_engine:
                self.audio_engine = engine
                self.invalidate()
                self.select(self.active_index)
            self.separation_device = device
            self.status.setText("Audio settings updated.")

    def refresh(self, selection=None):
        if selection is None:
            selection=self.active_index
        self.view.set_project(self.project,self.waves)
        if self.project.bpm:
            self.target.setValue(self.project.bpm)
        self.select(selection)
        name = self.project.name + ("  •" if self.dirty else "")
        self.setWindowTitle(f"Mashups — {name}")
        self.project_name.setText(name)
        self.project_name.setToolTip(name)
        count = len(self.view.sources)
        self.track_count.setText(f"{count} track" + ("s" if count != 1 else "") if count else "")
        self.total_time.setText(f"/ {int(self.view.length//60):02d}:{self.view.length%60:05.2f}")
        self.canvas.setCurrentWidget(self.view if count else self.empty)
        self.inspector.setVisible(bool(count))
        self.update_controls()

    def update_controls(self):
        ready=self.job is None
        has=bool(self.project.clips)
        self.view.setEnabled(ready)
        self.tools.setEnabled(ready)
        self.export_button.setEnabled(has and ready)
        self.play_button.setEnabled(has and ready)
        self.stop_button.setEnabled(has and ready)
        self.target.setEnabled(ready)
        self.snap.setEnabled(ready)
        self.inspector.setEnabled(ready)
        self.empty.setEnabled(ready)
        self.undo_button.setEnabled(ready and bool(self.history))
        self.redo_button.setEnabled(ready and bool(self.future))
        self.split_button.setEnabled(ready and self.active_index>=0)
        self.delete_button.setEnabled(ready and self.active_index>=0)
        self.fit_button.setEnabled(ready and has)
        self.zoom.setEnabled(ready and has)
        for title, action in self.actions_by_name.items():
            allowed = ready and self.pages.currentWidget() is self.studio_page
            if title=="Undo": allowed=allowed and bool(self.history)
            elif title=="Redo": allowed=allowed and bool(self.future)
            elif title in ("Split","Delete"): allowed=allowed and self.active_index>=0
            elif title=="Play / pause": allowed=allowed and has
            action.setEnabled(allowed)
        c=self.clip()
        song=session.source_song(self.project,c.source) if c else None
        self.separate_button.setVisible(bool(song and c.source==song.path))
        self.separate_button.setEnabled(ready and song is not None and c.source==song.path)
        self.analyze_button.setVisible(song is not None)
        self.analyze_button.setEnabled(ready and song is not None)
        self.match_button.setEnabled(ready and bool(song and song.analysis.bpm))
        self.fields["pitch"].setEnabled(ready and self.audio_engine == "rubberband")
        self.sliders["pitch"].setEnabled(ready and self.audio_engine == "rubberband")
        self.match_button.setToolTip("Adjust speed to match the project BPM." if song and song.analysis.bpm else "Detect the song's tempo first.")

    def clip(self):
        return self.project.clips[self.active_index] if 0<=self.active_index<len(self.project.clips) else None

    @Slot(int)
    def select(self,index):
        self.active_index=index if 0<=index<len(self.project.clips) else -1
        self.view.selection=self.active_index
        c=self.clip()
        self.inspector_stack.setCurrentIndex(1 if c else 0)
        self.setting_fields=True
        try:
            if c:
                label = session.source_label(self.project,c.source)
                self.clip_label.setText(label if len(label)<=85 else label[:82]+"…")
                self.clip_label.setToolTip(label)
                song=session.source_song(self.project,c.source)
                bpm=song.analysis.bpm if song else None
                key=song.analysis.key if song else None
                self.analysis_label.setText(f"{bpm:.1f} BPM" if bpm else "Tempo not detected")
                if key:
                    self.analysis_label.setText(self.analysis_label.text()+f"  ·  Key hint: {key}")
                self.match_button.setEnabled(bool(bpm))
                for name, box in self.fields.items():
                    value = session.duration_of(c,self.waves) if name=="duration" else getattr(c,name)
                    if name=="duration":
                        box.setMaximum(max(.00001,self.waves[c.source].duration-c.offset))
                    if name=="offset":
                        box.setMaximum(max(0,self.waves[c.source].duration-.00001))
                    shown=100/value if name=="stretch" else value
                    box.setValue(shown)
                    if name in self.sliders:
                        self.sliders[name].setValue(round(shown))
            else:
                self.clip_label.setText("Select a waveform")
                self.analysis_label.clear()
                for name, box in self.fields.items():
                    box.setValue(100. if name=="stretch" else 0.)
        finally:
            self.setting_fields=False
        self.view.viewport().update()
        self.update_controls()

    def begin_edit(self):
        if self.job:
            return
        self.before=deepcopy(self.project)
        self.invalidate()

    def finish_edit(self):
        if self.before is not None and self.project!=self.before:
            self.history.append(self.before)
            self.history=self.history[-40:]
            self.future.clear()
            self.dirty=True
        self.before=None
        self.refresh()

    def replace_project(self,new,waves,index=-1):
        self.begin_edit()
        self.project=new
        self.waves.update(waves)
        self.active_index=index
        self.finish_edit()

    def undo(self):
        if self.job or not self.history:
            return
        self.invalidate()
        self.future.append(deepcopy(self.project))
        self.project=self.history.pop()
        self.dirty=True
        self.refresh(-1)

    def redo(self):
        if self.job or not self.future:
            return
        self.invalidate()
        self.history.append(deepcopy(self.project))
        self.project=self.future.pop()
        self.dirty=True
        self.refresh(-1)

    def change_field(self,name):
        c=self.clip()
        if self.setting_fields or self.job or c is None:
            return
        shown=self.fields[name].value()
        old=session.duration_of(c,self.waves) if name=="duration" else getattr(c,name)
        old_shown = 100/old if name=="stretch" else old
        if abs(old_shown-shown) <= .5 * 10 ** (-self.fields[name].decimals()) + 1e-8:
            return
        value=100/shown if name=="stretch" else shown
        try:
            changes={name:value}
            if name=="offset" and c.duration is not None:
                changes["duration"]=min(c.duration,self.waves[c.source].duration-value)
            edited=session.update_clip(c,self.waves[c.source],**changes)
            self.begin_edit()
            self.project.clips[self.active_index]=edited
            self.finish_edit()
        except ValueError as exc:
            self.status.setText(str(exc))
            self.select(self.active_index)

    def change_target(self):
        if not self.job and (self.project.bpm is None or abs(self.project.bpm-self.target.value())>.005):
            self.begin_edit()
            self.project.bpm=self.target.value()
            self.finish_edit()

    def set_snap(self,on):
        if on and not self.project.bpm:
            self.change_target()
        self.view.snap=on
        self.view.refresh()

    def fit(self):
        self.view.fit()
        self.zoom.blockSignals(True)
        self.zoom.setValue(round(math.log(self.view.pps)/math.log(250)*100))
        self.zoom.blockSignals(False)

    def match(self):
        c=self.clip()
        if not c or self.job:
            return
        try:
            result=session.match_tempo(self.project,c,self.waves[c.source],self.target.value())
            self.begin_edit()
            self.project.bpm=self.target.value()
            self.project.clips[self.active_index]=result
            self.finish_edit()
        except ValueError as exc:
            self.status.setText(str(exc))

    def split(self):
        c=self.clip()
        if not c or self.job:
            return
        at=self.view.playhead
        if not c.start < at < session.end_of(c,self.waves):
            self.status.setText("Move the playhead inside the selected clip.")
            return
        self.begin_edit()
        Timeline(self.project).split(c,at)
        self.finish_edit()

    def delete(self):
        c=self.clip()
        if c is None or self.job or isinstance(self.focusWidget(),(QLineEdit,QDoubleSpinBox)):
            return
        self.begin_edit()
        del self.project.clips[self.active_index]
        if not any(x.source==c.source for x in self.project.clips):
            for values in (self.project.muted_sources,self.project.solo_sources):
                if c.source in values: values.remove(c.source)
        self.active_index=-1
        self.finish_edit()

    def start_job(self, label, operation, callback):
        if self.job:
            return
        self.status.setText(label)
        self.progress.show()
        self.job_callback=callback
        self.job=Job(operation,self)
        self.job.progress.connect(self.status.setText)
        self.job.finished.connect(self.job_done)
        self.update_controls()
        self.job.start()

    @Slot()
    def job_done(self):
        job=self.job
        callback=self.job_callback
        self.job=None
        self.job_callback=None
        self.progress.hide()
        self.update_controls()
        if job.error:
            self.status.setText("Operation failed.")
            QMessageBox.critical(self,"Mashups",job.error)
        else:
            try:
                callback(job.result)
            except Exception as exc:
                QMessageBox.critical(self,"Mashups",str(exc))
        job.deleteLater()

    def pick_files(self):
        if self.job: return
        paths,_=QFileDialog.getOpenFileNames(self,"Import audio","","Audio (*.mp3 *.wav *.flac *.m4a *.aac *.ogg *.opus *.aiff);;All files (*)")
        if paths: self.import_paths(paths)

    def dragEnterEvent(self,event):
        if not self.job and (event.mimeData().hasFormat(MIME) or
                             (event.mimeData().hasUrls() and all(u.isLocalFile() for u in event.mimeData().urls()))):
            event.acceptProposedAction()

    def dropEvent(self,event):
        if self.job:
            return
        if event.mimeData().hasFormat(MIME):
            try:
                value=json.loads(bytes(event.mimeData().data(MIME)))
                self.media.send_to_studio(str(value["id"]),str(value["role"]))
                event.acceptProposedAction()
            except (ValueError,KeyError,TypeError):
                event.ignore()
        elif event.mimeData().hasUrls():
            paths=[u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                event.acceptProposedAction()
                self.show_page("Studio")
                self.import_paths(paths)

    def pick_link(self):
        if self.job:
            return
        dialog = LinkImportDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.import_link(dialog.value())

    def finish_import(self, result):
        imported,waves=result
        new=deepcopy(self.project)
        index=len(new.clips)
        for song in imported.songs:
            existing=next((s for s in new.songs if s.path==song.path),None)
            if existing is None:
                new.songs.append(song)
            else:
                existing.stems.update(song.stems)
                if song.analysis.bpm:
                    existing.analysis=song.analysis
        new.clips.extend(imported.clips)
        self.replace_project(new,waves,index)
        self.media.register_songs(imported.songs)
        self.studio_page.layout().activate()
        self.fit()
        self.status.setText("Audio imported. Select a clip to isolate vocals, instruments or adjust its sound.")

    def import_paths(self,paths):
        if self.job: return
        self.invalidate()
        self.start_job("Importing audio…",lambda progress:session.import_tracks(paths,self.work,progress),self.finish_import)

    def import_link(self,url):
        if self.job: return
        self.invalidate()
        self.start_job("Importing from link…",lambda progress:session.import_link(url,self.work,progress),self.finish_import)

    def separate(self):
        c=self.clip()
        if not c or self.job: return
        song=session.source_song(self.project,c.source)
        if not song or c.source!=song.path: return
        dialog=SeparationDialog(song.title,self)
        if dialog.exec()!=QDialog.DialogCode.Accepted:
            return
        mode=dialog.value()
        self.invalidate()
        project,index,device=deepcopy(self.project),self.active_index,self.separation_device
        use_four=mode=="four"
        keep=mode if mode in ("vocals","instrumental") else None
        cache=dict(self.waves)
        def operation(progress):
            updated=session.separate_track(project,index,self.work,use_four,device,progress,keep=keep)
            return updated,session.read_waveforms(updated,cache)
        def done(result):
            updated,waves=result
            # Select the first new stem instead of leaving the controls empty.
            self.replace_project(updated,waves,min(index,len(updated.clips)-1))
            self.media.register_songs(updated.songs)
            self.status.setText("Isolation complete. Drag the new clip(s) to align them.")
        self.start_job("Isolating audio…",operation,done)

    def analyze(self):
        c=self.clip()
        if not c or self.job: return
        source=c.source
        project=deepcopy(self.project)
        def done(result):
            self.replace_project(result,{},self.active_index)
            self.media.register_songs(result.songs)
            self.status.setText("Tempo detected. Use Match project tempo to synchronize speed.")
        self.start_job("Analyzing BPM/key…",lambda progress:session.analyze_song(project,source,progress),done)

    def invalidate(self,*args):
        self.pending_play=None
        self.resetting_player=True
        self.player.stop()
        self.player.setSource(QUrl())
        self.resetting_player=False
        if self.preview_path:
            try: self.preview_path.unlink(missing_ok=True)
            except OSError: pass
            self.preview_path=None

    def seek(self,time):
        time=min(time,self.view.length)
        self.view.set_playhead(time)
        self.update_clock(time)
        if self.pending_play is not None:
            self.pending_play=time
        if self.preview_path and self.player.isSeekable():
            self.player.setPosition(round(time*1000))

    def update_clock(self,time):
        self.clock.setText(f"{int(time//60):02d}:{time%60:05.2f}")

    def position_changed(self,ms):
        if not self.resetting_player and self.preview_path and self.pending_play is None:
            self.view.set_playhead(ms/1000,follow=self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState)
            self.update_clock(ms/1000)

    def media_status(self,status):
        if self.pending_play is not None and status in (QMediaPlayer.MediaStatus.LoadedMedia,QMediaPlayer.MediaStatus.BufferedMedia):
            pos=self.pending_play
            self.pending_play=None
            self.player.setPosition(round(pos*1000))
            self.player.play()

    def playback_error(self,error,message):
        if error!=QMediaPlayer.Error.NoError:
            self.pending_play=None
            self.status.setText(f"Playback error: {message}")

    def update_play_button(self,*args):
        if hasattr(self,"play_button"):
            self.play_button.setText("Pause" if self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState else "Play")

    def toggle_play(self):
        if self.job or not self.project.clips: return
        if self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
            return
        pos=self.view.playhead if self.view.playhead<self.view.length else 0.
        if self.preview_path:
            if self.player.isSeekable():
                self.player.setPosition(round(pos*1000))
                self.player.play()
            else:
                self.pending_play=pos
                self.player.setSource(QUrl.fromLocalFile(str(self.preview_path)))
            return
        project=deepcopy(self.project)
        path=Path(self.temp.name)/(uuid.uuid4().hex+".wav")
        engine=self.engine_name()
        def done(result):
            self.preview_path=result
            self.pending_play=pos
            self.player.setSource(QUrl.fromLocalFile(str(result)))
            self.status.setText("Mix ready to play. Changes will refresh the preview.")
        self.start_job("Rendering playback preview…",lambda progress:render(project,str(path),engine),done)

    def stop(self):
        self.pending_play=None
        self.player.stop()
        self.seek(0.)

    def confirm_discard(self):
        if self.job: return False
        if not self.dirty: return True
        response=QMessageBox.question(self,"Unsaved changes","Save changes to the current project?",
                                      QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
        if response==QMessageBox.StandardButton.Cancel: return False
        return self.save() if response==QMessageBox.StandardButton.Save else True

    def new(self):
        if not self.confirm_discard(): return
        self.load(Project("Untitled mashup",bpm=120.),{},None)

    def load(self,project,waves,path):
        self.invalidate()
        self.project=project
        self.waves=waves
        self.media.register_songs(project.songs)
        self.path=path
        self.history.clear(); self.future.clear()
        self.dirty=False
        self.refresh(0 if project.clips else -1); self.seek(0.)
        self.studio_page.layout().activate()
        self.fit()
        self.status.setText("Select and drag clips to arrange your mix." if project.clips else "Drop audio files to start.")

    def open_project(self):
        if not self.confirm_discard(): return
        path,_=QFileDialog.getOpenFileName(self,"Open project","","Mashups (*.mashup)")
        if not path: return
        def operation(progress):
            project=Project.load(path)
            for c in project.clips: c.validate()
            waves=session.read_waveforms(project)
            for c in project.clips: session.update_clip(c,waves[c.source])
            return project,waves
        def done(result):
            self.load(*result,Path(path))
            self.status.setText(f"Opened {Path(path).name}")
        self.start_job("Loading project and waveforms…",operation,done)

    def save(self,as_new=False):
        if self.job: return False
        path=self.path if not as_new else None
        if not path:
            chosen,_=QFileDialog.getSaveFileName(self,"Save project",str(self.work/"Untitled.mashup"),"Mashups (*.mashup)")
            if not chosen: return False
            path=Path(chosen)
            if path.suffix.lower()!=".mashup": path=path.with_suffix(".mashup")
        try:
            project=deepcopy(self.project)
            project.name=path.stem
            session.atomic_save(project,path)
            self.project.name=project.name
            self.path=path
            self.dirty=False
            self.refresh()
            self.status.setText(f"Saved {path.name}")
            return True
        except Exception as exc:
            QMessageBox.critical(self,"Save failed",str(exc))
            return False

    def export(self):
        if self.job or not self.project.clips: return
        dialog=ExportDialog(self.project.name,self)
        if dialog.exec()!=QDialog.DialogCode.Accepted: return
        path,_=QFileDialog.getSaveFileName(self,"Export MP3",str(Path.cwd()/"library"/"Mashup.mp3"),"MP3 (*.mp3)")
        if not path: return
        path=Path(path)
        if path.suffix.lower()!=".mp3": path=path.with_suffix(".mp3")
        overwrite=False
        if path.exists():
            overwrite=QMessageBox.question(self,"Replace MP3?",f"Replace {path.name}?")==QMessageBox.StandardButton.Yes
            if not overwrite: return
        project=deepcopy(self.project)
        metadata=dialog.values()
        engine=self.engine_name()
        self.start_job("Rendering and exporting MP3…",
                       lambda progress:publish(project,**metadata,output=path,engine=engine,overwrite=overwrite),
                       lambda result:self.status.setText(f"Exported {result}"))

    def closeEvent(self,event):
        if self.media.busy:
            QMessageBox.information(self,"Background operation","Wait for the current discovery or library operation to finish. You can stop a checkout from the Download queue.")
            event.ignore()
        elif self.job:
            self.status.setText("Wait for the current background operation to finish before closing.")
            event.ignore()
        elif self.confirm_discard():
            self.invalidate()
            self.media.library.stop()
            self.temp.cleanup()
            event.accept()
        else:
            event.ignore()


def main():
    app=QApplication(sys.argv)
    apply_theme(app)
    window=MainWindow()
    window.show()
    return app.exec()
