"""Mashups native editor; all separation and rendering use the CLI's engines."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import uuid

from PySide6.QtCore import Qt, QThread, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QProgressBar, QPushButton, QSlider, QVBoxLayout, QWidget,
)

from desktop.editor.render import render
from desktop.editor.timeline import Timeline
from desktop.publisher.publisher import publish
from desktop.ui import session
from desktop.ui.timeline_view import TimelineView
from shared.models import Project


STYLE = """
QWidget { background: #17191d; color: #e7e9ed; font-size: 13px; }
QMainWindow, QMenuBar { background:#202328; }
QPushButton, QComboBox, QDoubleSpinBox, QLineEdit {
 background:#2a2e34; border:1px solid #42474f; border-radius:5px; padding:7px; }
QPushButton:hover { background:#3b4048; }
QPushButton:disabled { color:#72777f; background:#23262a; }
QPushButton#accent { background:#dc8147; color:#181818; font-weight:600; border:0; }
QPushButton#accent:disabled { background:#645044; color:#a8a4a0; }
QLabel#heading { font-size:19px; font-weight:700; color:#f0a06a; }
QLabel#muted { color:#a5acb6; }
QFrame#panel { background:#202328; border:1px solid #30343b; border-radius:7px; }
QProgressBar { border:0; background:#34383e; height:5px; }
QProgressBar::chunk { background:#e18a50; }
QScrollBar:horizontal, QScrollBar:vertical { background:#202328; }
QScrollBar::handle:horizontal, QScrollBar::handle:vertical { background:#555b64; min-width:25px; min-height:25px; }
"""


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
        layout = QFormLayout(self)
        self.title = QLineEdit(title)
        self.artist = QLineEdit("Shnatty")
        self.album = QLineEdit("Mashups")
        self.year = QLineEdit()
        self.genre = QLineEdit()
        self.comments = QLineEdit()
        self.artwork = QLineEdit()
        for label, field in (("Title", self.title), ("Artist", self.artist), ("Album", self.album),
                             ("Year", self.year), ("Genre", self.genre), ("Comments", self.comments)):
            layout.addRow(label, field)
        art = QHBoxLayout()
        browse = QPushButton("Browse")
        browse.clicked.connect(self.browse)
        art.addWidget(self.artwork)
        art.addWidget(browse)
        layout.addRow("Artwork", art)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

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
        self.resize(1240, 720)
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
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 12, 14, 10)
        root.setSpacing(11)
        self.tools = QWidget()
        top = QHBoxLayout(self.tools)
        top.setContentsMargins(0,0,0,0)
        logo = QLabel("MASHUPS")
        logo.setObjectName("heading")
        top.addWidget(logo)
        self.import_button = self.button(top,"+ Import",self.pick_files)
        self.separate_button = self.button(top,"Separate stems",self.separate)
        self.analyze_button = self.button(top,"Analyze",self.analyze)
        self.device = QComboBox()
        self.device.addItems(["CPU","CUDA"])
        self.device.setToolTip("CUDA requires a compatible NVIDIA PyTorch installation.")
        top.addWidget(self.device)
        top.addStretch()
        self.open_button = self.button(top,"Open",self.open_project)
        self.save_button = self.button(top,"Save",self.save)
        self.export_button = self.button(top,"Export MP3",self.export)
        self.export_button.setObjectName("accent")
        root.addWidget(self.tools)

        transport = QHBoxLayout()
        self.play_button=self.button(transport,"▶ Play",self.toggle_play)
        self.stop_button=self.button(transport,"■ Stop",self.stop)
        self.clock = QLabel("00:00.00")
        self.clock.setMinimumWidth(95)
        transport.addWidget(self.clock)
        self.target = QDoubleSpinBox()
        self.target.setRange(20,300); self.target.setDecimals(2); self.target.setSuffix(" BPM")
        self.target.setValue(120.)
        self.target.editingFinished.connect(self.change_target)
        transport.addWidget(QLabel("Target")); transport.addWidget(self.target)
        self.snap=QCheckBox("Snap to beat")
        self.snap.toggled.connect(self.set_snap)
        transport.addWidget(self.snap)
        transport.addStretch()
        transport.addWidget(QLabel("Volume"))
        volume = QSlider(Qt.Orientation.Horizontal)
        volume.setRange(0,100); volume.setValue(75); volume.setFixedWidth(85)
        volume.valueChanged.connect(lambda value:self.output.setVolume(value/100))
        transport.addWidget(volume)
        self.engine=QComboBox()
        self.engine.addItems(["Rubber Band","Tempo only"])
        self.engine.currentIndexChanged.connect(self.invalidate)
        transport.addWidget(self.engine)
        root.addLayout(transport)

        main=QHBoxLayout()
        self.view=TimelineView()
        self.view.selected.connect(self.select)
        self.view.edit_started.connect(self.begin_edit)
        self.view.edited.connect(self.finish_edit)
        self.view.seeked.connect(self.seek)
        main.addWidget(self.view,1)
        self.inspector=QFrame()
        self.inspector.setObjectName("panel")
        self.inspector.setFixedWidth(246)
        side=QVBoxLayout(self.inspector)
        title=QLabel("Clip")
        title.setObjectName("heading")
        side.addWidget(title)
        self.clip_label=QLabel("Select a waveform")
        self.clip_label.setWordWrap(True)
        side.addWidget(self.clip_label)
        self.analysis_label=QLabel("")
        self.analysis_label.setObjectName("muted")
        self.analysis_label.setWordWrap(True)
        side.addWidget(self.analysis_label)
        fields=QFormLayout()
        self.fields={}
        for name,label,low,high,step,decimals in (
            ("start","Position (s)",0,86400,.1,5),
            ("offset","Source in (s)",0,86400,.1,5),
            ("duration","Length (s)",.00001,86400,.1,5),
            ("gain_db","Gain (dB)",-60,24,1,2),
            ("pitch","Pitch (st)",-24,24,1,2),
            ("stretch","Stretch",.5,2,.01,5),
        ):
            box=QDoubleSpinBox()
            box.setRange(low,high); box.setDecimals(decimals); box.setSingleStep(step)
            box.setKeyboardTracking(False)
            box.editingFinished.connect(lambda n=name:self.change_field(n))
            fields.addRow(label,box)
            self.fields[name]=box
        side.addLayout(fields)
        self.match_button=self.button(side,"Match target tempo",self.match)
        self.split_button=self.button(side,"Split at playhead",self.split)
        self.delete_button=self.button(side,"Delete clip",self.delete)
        side.addStretch()
        main.addWidget(self.inspector)
        root.addLayout(main,1)

        bottom=QHBoxLayout()
        self.status=QLabel("Drop audio files to start.")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        bottom.addWidget(self.status,1)
        self.progress=QProgressBar()
        self.progress.setRange(0,0); self.progress.setTextVisible(False); self.progress.setFixedWidth(100)
        self.progress.hide()
        bottom.addWidget(self.progress)
        bottom.addWidget(QLabel("Zoom"))
        self.zoom=QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(1,250); self.zoom.setValue(36); self.zoom.setFixedWidth(120)
        self.zoom.valueChanged.connect(self.view.zoom)
        bottom.addWidget(self.zoom)
        self.button(bottom,"Fit",self.fit)
        root.addLayout(bottom)

    def button(self, layout, text, slot):
        button=QPushButton(text)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    def install_actions(self):
        for title,keys,callback in (
            ("New","Ctrl+N",self.new),("Open","Ctrl+O",self.open_project),
            ("Save","Ctrl+S",self.save),("Save as","Ctrl+Shift+S",lambda:self.save(True)),
            ("Import","Ctrl+I",self.pick_files),("Undo","Ctrl+Z",self.undo),
            ("Redo","Ctrl+Y",self.redo),("Play / pause","Space",self.toggle_play),
            ("Split","Ctrl+K",self.split),("Delete","Delete",self.delete),
        ):
            action=QAction(title,self)
            action.setShortcut(QKeySequence(keys))
            action.triggered.connect(callback)
            self.addAction(action)
            if title in ("New","Open","Save","Save as","Import"):
                menu=getattr(self,"file_menu",None)
                if menu is None:
                    self.file_menu=menu=self.menuBar().addMenu("File")
                menu.addAction(action)
            elif title in ("Undo","Redo","Split","Delete"):
                menu=getattr(self,"edit_menu",None)
                if menu is None:
                    self.edit_menu=menu=self.menuBar().addMenu("Edit")
                menu.addAction(action)

    def engine_name(self):
        return "rubberband" if self.engine.currentIndex()==0 else "atempo"

    def refresh(self, selection=None):
        if selection is None:
            selection=self.active_index
        self.view.set_project(self.project,self.waves)
        if self.project.bpm:
            self.target.setValue(self.project.bpm)
        self.select(selection)
        self.setWindowTitle(f"Mashups — {self.project.name}{' *' if self.dirty else ''}")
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
        self.engine.setEnabled(ready)
        self.snap.setEnabled(ready)
        self.inspector.setEnabled(ready and self.active_index>=0)
        c=self.clip()
        song=session.source_song(self.project,c.source) if c else None
        self.separate_button.setEnabled(ready and song is not None and c.source==song.path)
        self.analyze_button.setEnabled(ready and song is not None)

    def clip(self):
        return self.project.clips[self.active_index] if 0<=self.active_index<len(self.project.clips) else None

    @Slot(int)
    def select(self,index):
        self.active_index=index if 0<=index<len(self.project.clips) else -1
        self.view.selection=self.active_index
        c=self.clip()
        self.setting_fields=True
        try:
            if c:
                self.clip_label.setText(session.source_label(self.project,c.source))
                song=session.source_song(self.project,c.source)
                bpm=song.analysis.bpm if song else None
                key=song.analysis.key if song else None
                self.analysis_label.setText(f"Source: {bpm:.2f} BPM" if bpm else "BPM not analyzed")
                if key:
                    self.analysis_label.setText(self.analysis_label.text()+f" · {key} chroma estimate")
                self.match_button.setEnabled(bool(bpm))
                for name, box in self.fields.items():
                    value = session.duration_of(c,self.waves) if name=="duration" else getattr(c,name)
                    if name=="duration":
                        box.setMaximum(max(.00001,self.waves[c.source].duration-c.offset))
                    if name=="offset":
                        box.setMaximum(max(0,self.waves[c.source].duration-.00001))
                    box.setValue(value)
            else:
                self.clip_label.setText("Select a waveform")
                self.analysis_label.clear()
                for name, box in self.fields.items():
                    box.setValue(1. if name=="stretch" else 0.)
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
        value=self.fields[name].value()
        old=session.duration_of(c,self.waves) if name=="duration" else getattr(c,name)
        if abs(old-value)<.000011:
            return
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
        if not self.job and self.project.bpm!=self.target.value():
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
        self.zoom.setValue(round(self.view.pps))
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
        if not self.job and event.mimeData().hasUrls() and all(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self,event):
        if not self.job and event.mimeData().hasUrls():
            paths=[u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                event.acceptProposedAction()
                self.import_paths(paths)

    def import_paths(self,paths):
        if self.job: return
        self.invalidate()
        def done(result):
            imported,waves=result
            new=deepcopy(self.project)
            index=len(new.clips)
            # Canonical files already present can be added as additional clips.
            for song in imported.songs:
                if not any(s.path==song.path for s in new.songs):
                    new.songs.append(song)
            new.clips.extend(imported.clips)
            self.replace_project(new,waves,index)
            self.fit()
            self.status.setText("Imported. Select a clip to separate or analyze.")
        self.start_job("Importing audio…",lambda progress:session.import_tracks(paths,self.work,progress),done)

    def separate(self):
        c=self.clip()
        if not c or self.job: return
        song=session.source_song(self.project,c.source)
        if not song or c.source!=song.path: return
        choice=QMessageBox(self)
        choice.setWindowTitle("Demucs")
        choice.setText("Separate the selected song into stems?")
        two=choice.addButton("Vocals + instrumental",QMessageBox.ButtonRole.AcceptRole)
        four=choice.addButton("Vocals, drums, bass, other",QMessageBox.ButtonRole.AcceptRole)
        choice.addButton(QMessageBox.StandardButton.Cancel)
        choice.exec()
        clicked=choice.clickedButton()
        if clicked not in (two,four): return
        self.invalidate()
        project,index,device=deepcopy(self.project),self.active_index,self.device.currentText().lower()
        use_four=clicked==four
        cache=dict(self.waves)
        def operation(progress):
            updated=session.separate_track(project,index,self.work,use_four,device,progress)
            return updated,session.read_waveforms(updated,cache)
        def done(result):
            self.replace_project(*result)
            self.status.setText("Stems ready. Mute unwanted lanes and drag clips into alignment.")
        self.start_job("Starting Demucs…",operation,done)

    def analyze(self):
        c=self.clip()
        if not c or self.job: return
        source=c.source
        project=deepcopy(self.project)
        def done(result):
            self.replace_project(result,{},self.active_index)
            self.status.setText("Analysis complete. Select Match target tempo if desired.")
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
            self.play_button.setText("Ⅱ Pause" if self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState else "▶ Play")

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
            self.status.setText("Preview ready. Edits invalidate the cached mix.")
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
        self.path=path
        self.history.clear(); self.future.clear()
        self.dirty=False
        self.refresh(-1); self.seek(0.); self.fit()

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
        if self.job:
            self.status.setText("Wait for the current background operation to finish before closing.")
            event.ignore()
        elif self.confirm_discard():
            self.invalidate()
            self.temp.cleanup()
            event.accept()
        else:
            event.ignore()


def main():
    app=QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window=MainWindow()
    window.show()
    return app.exec()
