"""Discover, download queue, and local library pages for Mashups."""
from copy import deepcopy
import json
from pathlib import Path
import random
import threading

from PySide6.QtCore import Qt, QThread, Signal, QUrl, QMimeData
from PySide6.QtGui import QDesktopServices, QDrag, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QProgressBar, QScrollArea, QSlider, QSizePolicy,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QHeaderView,
    QAbstractItemView, QDialog,
)

from desktop.catalog import Catalog, checkout, process_song, Cancelled
from desktop.discovery import GENRES, DECADES, build_query, search_youtube, sort_videos
from desktop.ui.dialogs import heading, SeparationDialog
from desktop.ui.theme import CheckBox, ComboBox

MIME = "application/x-mashups-library"
AUDIO_FILTER = "Audio (*.mp3 *.wav *.flac *.m4a *.aac *.ogg *.opus *.aiff);;All files (*)"
STEM_MODES = ("None", "Vocals", "Instrumental", "Both", "Four stems")


def label(text="", object_name="muted"):
    text_widget = QLabel(str(text))
    text_widget.setTextFormat(Qt.TextFormat.PlainText)
    text_widget.setObjectName(object_name)
    return text_widget


def button(text, callback, accent=False):
    widget = QPushButton(text)
    if accent:
        widget.setObjectName("accent")
    widget.clicked.connect(callback)
    return widget


def duration(value):
    if value is None:
        return "—"
    return f"{int(value)//60}:{int(value)%60:02d}"


def bpm(song):
    return f"{song.analysis.bpm:.1f}" if song and song.analysis.bpm else "—"


def key(song):
    return song.analysis.key if song and song.analysis.key else "—"


def views(value):
    if value is None:
        return ""
    if value >= 1_000_000:
        return f"{value/1_000_000:.1f}M views"
    if value >= 1000:
        return f"{value/1000:.1f}K views"
    return f"{value} views"


def root_layout(widget):
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0,0,0,0)
    layout.setSpacing(12)
    return layout


def section(title):
    frame = QFrame()
    frame.setObjectName("timelineShell")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16,14,16,14)
    layout.setSpacing(11)
    if title:
        layout.addWidget(heading(title,"heading"))
    return frame, layout


class Task(QThread):
    progress = Signal(str)
    batch_progress = Signal(int,int,str,str)
    changed = Signal()

    def __init__(self, operation, parent=None):
        super().__init__(parent)
        self.operation = operation
        self.cancel = threading.Event()
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.operation(self)
        except Cancelled:
            self.result = None
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class StudioTab(QPushButton):
    dropped = Signal(str,str)

    def __init__(self, text):
        super().__init__(text)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()

    def dropEvent(self, event):
        try:
            value = json.loads(bytes(event.mimeData().data(MIME)))
            self.dropped.emit(str(value["id"]), str(value["role"]))
            event.acceptProposedAction()
        except (ValueError, KeyError, TypeError):
            event.ignore()


class Thumbnail(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(170)
        self.setMinimumWidth(100)
        self.pixmap = None
        self.setObjectName("thumbnail")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,True)

    def set_image(self, pixmap):
        self.pixmap = pixmap
        self.update()

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter, QColor
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#111419"))
        if self.pixmap and not self.pixmap.isNull():
            scaled = self.pixmap.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap((self.width()-scaled.width())//2,(self.height()-scaled.height())//2,scaled)
        else:
            p.setPen(QColor("#657181"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "YouTube")


class VideoCard(QFrame):
    def __init__(self, video, entry, controller):
        super().__init__()
        self.video = video
        self.setObjectName("videoCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10,10,10,10)
        lay.setSpacing(7)
        self.thumbnail = Thumbnail()
        lay.addWidget(self.thumbnail)
        title = label(video.title, "videoTitle")
        title.setWordWrap(True)
        title.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
        title.setMinimumHeight(40)
        title.setMaximumHeight(45)
        title.setToolTip(video.title)
        lay.addWidget(title)
        description = label(video.channel or "YouTube")
        description.setToolTip(video.channel)
        description.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        lay.addWidget(description)
        info = "  ·  ".join(x for x in (duration(video.duration), views(video.views)) if x)
        if video.uploaded:
            info += "  ·  " + video.uploaded[:4] + " upload"
        lay.addWidget(label(info))
        self.analysis = label()
        lay.addWidget(self.analysis)
        row = QHBoxLayout()
        self.preview = button("Preview", lambda: controller.open_video(video))
        row.addWidget(self.preview)
        self.add = button("＋ Queue", lambda: controller.enqueue(video), True)
        row.addWidget(self.add)
        lay.addLayout(row)
        more = button("Explore uploader", lambda: controller.explore(video.channel or video.title))
        more.setObjectName("quiet")
        lay.addWidget(more)
        self.refresh(entry)

    def refresh(self, entry):
        self.analysis.setText(f"BPM {bpm(entry.song if entry else None)}   ·   Key {key(entry.song if entry else None)}")
        ready = bool(entry and entry.available and not entry.queued)
        queued = bool(entry and entry.queued)
        self.add.setText("In library" if ready else "Queued" if queued else "＋ Queue")
        self.add.setEnabled(not (ready or queued))


class DiscoverPage(QWidget):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.genre = ""
        self.videos = []
        self.cards = {}
        root = root_layout(self)
        controls, box = section("Discover")
        search = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Search YouTube…")
        self.query.returnPressed.connect(self.search)
        search.addWidget(self.query, 1)
        self.search_button = button("Search", self.search, True)
        search.addWidget(self.search_button)
        self.refresh_button = button("Refresh", lambda: self.search(True))
        search.addWidget(self.refresh_button)
        self.random_button = button("Random", self.randomize)
        search.addWidget(self.random_button)
        box.addLayout(search)
        self.genre_buttons = {}
        chips = QGridLayout()
        chips.setHorizontalSpacing(7)
        chips.setVerticalSpacing(6)
        for i, genre in enumerate(("All",)+GENRES):
            b = QPushButton(genre.replace("&", "&&"))
            b.setObjectName("genre")
            b.setCheckable(True)
            b.setChecked(genre=="All")
            b.clicked.connect(lambda checked,g=genre:self.choose_genre(g))
            self.genre_buttons[genre] = b
            chips.addWidget(b,i//9,i%9)
        box.addLayout(chips)
        filters = QHBoxLayout()
        self.decade = ComboBox()
        self.decade.addItems(DECADES)
        self.decade.setMinimumWidth(138)
        filters.addWidget(self.decade)
        self.sort = ComboBox()
        self.sort.addItems(["Relevance","Most viewed","Recently uploaded"])
        self.sort.setMinimumWidth(165)
        self.sort.currentTextChanged.connect(self.render)
        filters.addWidget(self.sort)
        self.status = label("Choose a genre or search YouTube.")
        filters.addWidget(self.status,1)
        box.addLayout(filters)
        root.addWidget(controls)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results = QWidget()
        self.results.setObjectName("mediaResults")
        self.grid = QGridLayout(self.results)
        self.grid.setContentsMargins(0,0,0,0)
        self.grid.setSpacing(12)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(self.results)
        root.addWidget(scroll,1)
        self.render()

    def choose_genre(self, genre):
        self.genre = "" if genre=="All" else genre
        for name,b in self.genre_buttons.items():
            b.setChecked(name==(genre or "All"))
        if self.genre:
            self.query.clear()
            self.search()

    def randomize(self):
        genre = random.choice([g for g in GENRES if g!=self.genre])
        self.decade.setCurrentText(random.choice(DECADES))
        self.choose_genre(genre)

    def search(self, force=False):
        query = build_query(self.query.text(), self.genre, self.decade.currentText())
        self.controller.search(query, bool(force))

    def searching(self, active):
        for control in (self.search_button,self.refresh_button,self.random_button,self.query,self.decade,*self.genre_buttons.values()):
            control.setEnabled(not active)

    def set_results(self, videos, note):
        self.videos = videos
        self.status.setText(note)
        self.render()

    def render(self, *_):
        while self.grid.count():
            item=self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.cards={}
        results=sort_videos(self.videos,self.sort.currentText())
        if not results:
            empty=heading("No results to display", "heading")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(180)
            self.grid.addWidget(empty,0,0,1,3)
            return
        for i,video in enumerate(results):
            entry=self.controller.catalog.get("yt:"+video.id)
            card=VideoCard(video,entry,self.controller)
            self.cards[video.id]=card
            self.grid.addWidget(card,i//3,i%3)
            self.controller.request_thumbnail(video)
        for i in range(3):
            self.grid.setColumnStretch(i,1)

    def update_cards(self):
        for vid,card in self.cards.items():
            card.refresh(self.controller.catalog.get("yt:"+vid))


class QueuePage(QWidget):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.authorized = set()
        self.current = None
        self.current_stage = ""
        root = root_layout(self)
        shell, layout = section("Download queue")
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Download permitted","Title","Duration","Status"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0,QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(2,QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(3,QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemChanged.connect(self.permission_changed)
        self.tree.itemSelectionChanged.connect(self.update_buttons)
        layout.addWidget(self.tree,1)
        row=QHBoxLayout()
        self.preview_button=button("Open on YouTube",self.preview)
        self.attach_button=button("Attach local audio",self.attach)
        self.remove_button=button("Remove",self.remove)
        self.authorize_all_button=button("Select all permitted",self.authorize_all)
        for b in (self.preview_button,self.attach_button,self.remove_button,self.authorize_all_button):
            row.addWidget(b)
        row.addStretch()
        layout.addLayout(row)
        root.addWidget(shell,1)
        options, bottom=section("")
        row=QHBoxLayout()
        self.analyze=CheckBox("Analyze BPM and key")
        self.analyze.setChecked(True)
        row.addWidget(self.analyze)
        row.addStretch()
        row.addWidget(label("Isolate after import"))
        self.stems=ComboBox()
        self.stems.addItems(STEM_MODES)
        row.addWidget(self.stems)
        bottom.addLayout(row)
        bottom.addWidget(label("Confirm permission for each remote source. You can attach a local file instead."))
        progress_row=QHBoxLayout()
        self.status=label("No tracks queued.")
        self.status.setWordWrap(True)
        progress_row.addWidget(self.status,1)
        self.progress=QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setFixedWidth(170)
        self.progress.hide()
        progress_row.addWidget(self.progress)
        self.cancel_button=button("Stop after current step",self.cancel)
        self.cancel_button.hide()
        progress_row.addWidget(self.cancel_button)
        self.download_button=button("Download selected (0)",self.start,True)
        progress_row.addWidget(self.download_button)
        bottom.addLayout(progress_row)
        root.addWidget(options)

    def selected_id(self):
        items=self.tree.selectedItems()
        return items[0].data(0,Qt.ItemDataRole.UserRole) if items else None

    def permission_changed(self,item,column):
        if column!=0:
            return
        entry_id=item.data(0,Qt.ItemDataRole.UserRole)
        if item.checkState(0)==Qt.CheckState.Checked:
            self.authorized.add(entry_id)
        else:
            self.authorized.discard(entry_id)
        self.update_buttons()

    def refresh(self):
        selected=self.selected_id()
        entries=self.controller.catalog.queue_entries()
        valid_ids={e.id for e in entries}
        self.authorized.intersection_update(valid_ids)
        self.tree.blockSignals(True)
        self.tree.clear()
        for entry in entries:
            status=self.current_stage if self.current==entry.id else (
                "Needs retry" if entry.error else "Audio ready" if entry.available else "Queued")
            item=QTreeWidgetItem(["",entry.title,duration(entry.song.duration if entry.available else entry.video.duration if entry.video else None),status])
            item.setData(0,Qt.ItemDataRole.UserRole,entry.id)
            item.setToolTip(1,entry.title)
            if entry.error:
                item.setToolTip(3,entry.error)
            if entry.available:
                item.setText(0, "Local file")
            else:
                item.setFlags(item.flags()|Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0,Qt.CheckState.Checked if entry.id in self.authorized else Qt.CheckState.Unchecked)
            self.tree.addTopLevelItem(item)
            if selected==entry.id:
                self.tree.setCurrentItem(item)
        self.tree.blockSignals(False)
        if not self.controller.work_task and not self.current:
            self.status.setText(f"{len(entries)} queued" if entries else "No tracks queued.")
        self.update_buttons()

    def batch_ids(self):
        return [e.id for e in self.controller.catalog.queue_entries() if e.available or e.id in self.authorized]

    def update_buttons(self):
        entries=self.batch_ids()
        busy=self.controller.work_task is not None
        selected=self.controller.catalog.get(self.selected_id()) if self.selected_id() else None
        self.download_button.setText(f"Download selected ({len(entries)})")
        self.download_button.setEnabled(bool(entries) and not busy)
        self.remove_button.setEnabled(selected is not None and not busy)
        self.authorize_all_button.setEnabled(not busy and any(not e.available and e.id not in self.authorized for e in self.controller.catalog.queue_entries()))
        self.attach_button.setEnabled(selected is not None and not busy)
        self.preview_button.setEnabled(bool(selected and selected.video))
        self.analyze.setEnabled(not busy)
        self.stems.setEnabled(not busy)

    def authorize_all(self):
        if self.controller.work_task:
            return
        pending = [e.id for e in self.controller.catalog.queue_entries() if not e.available]
        if pending and QMessageBox.question(self, "Download permission",
                "Do you own or have permission to download every remote source in this queue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)==QMessageBox.StandardButton.Yes:
            self.authorized.update(pending)
            self.refresh()

    def preview(self):
        entry=self.controller.catalog.get(self.selected_id())
        if entry and entry.video:
            self.controller.open_video(entry.video)

    def attach(self):
        entry_id=self.selected_id()
        if not entry_id:
            return
        path,_=QFileDialog.getOpenFileName(self,"Attach local audio","",AUDIO_FILTER)
        if path:
            self.controller.attach(entry_id,path)

    def remove(self):
        if self.selected_id() and not self.controller.work_task:
            self.controller.catalog.unqueue(self.selected_id())
            self.controller.refresh()

    def start(self):
        ids=self.batch_ids()
        if not ids:
            return
        authorized=set(self.authorized)
        self.authorized.clear()
        self.controller.start_checkout(ids,authorized,self.analyze.isChecked(),self.stems.currentText())

    def cancel(self):
        if self.controller.work_task:
            self.controller.work_task.cancel.set()
            self.cancel_button.setEnabled(False)
            self.status.setText("Stopping after the current operation…")

    def set_progress(self,index,total,entry_id,message):
        self.current=entry_id
        self.current_stage=message.split(":",1)[0]
        self.progress.setRange(0,total)
        self.progress.setValue(index-1)
        self.status.setText(f"{index}/{total} · {message}")
        self.refresh()


class LibraryTree(QTreeWidget):
    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)

    def startDrag(self, supported):
        item=self.currentItem()
        if not item:
            return
        eid=item.data(0,Qt.ItemDataRole.UserRole)
        role=item.data(1,Qt.ItemDataRole.UserRole)
        if not eid or not role:
            return
        mime=QMimeData()
        mime.setData(MIME,json.dumps({"id":eid,"role":role}).encode())
        drag=QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.CopyAction)


class LibraryItem(QTreeWidgetItem):
    def __lt__(self, other):
        column=self.treeWidget().sortColumn()
        lhs=self.data(column,Qt.ItemDataRole.UserRole+1)
        rhs=other.data(column,Qt.ItemDataRole.UserRole+1)
        if lhs is not None and rhs is not None:
            return lhs<rhs
        return self.text(column).casefold() < other.text(column).casefold()


class LibraryPage(QWidget):
    def __init__(self,controller):
        super().__init__()
        self.controller=controller
        root=root_layout(self)
        shell,layout=section("Library")
        row=QHBoxLayout()
        self.filter=QLineEdit()
        self.filter.setPlaceholderText("Filter by title, uploader, BPM or key…")
        self.filter.textChanged.connect(self.refresh)
        row.addWidget(self.filter,1)
        self.import_button=button("＋ Import local audio",self.import_files,True)
        row.addWidget(self.import_button)
        layout.addLayout(row)
        self.tree=LibraryTree()
        self.tree.setHeaderLabels(["Title / stem","Type","Uploader","BPM","Key","Duration"])
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        for col in range(1,6):
            self.tree.header().setSectionResizeMode(col,QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setSortingEnabled(True)
        self.tree.sortItems(0,Qt.SortOrder.AscendingOrder)
        self.tree.itemSelectionChanged.connect(self.update_buttons)
        self.tree.itemDoubleClicked.connect(lambda item,col:self.preview())
        layout.addWidget(self.tree,1)
        row=QHBoxLayout()
        self.play_button=button("Preview",self.preview)
        self.detect_button=button("Analyze BPM/key",lambda:self.process(True,"None"))
        self.isolate_button=button("Isolate stems",self.isolate)
        self.youtube_button=button("Open on YouTube",self.youtube)
        self.studio_button=button("＋ Add to Studio",self.add,True)
        for b in (self.play_button,self.detect_button,self.isolate_button,self.youtube_button):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(self.studio_button)
        layout.addLayout(row)
        layout.addWidget(label("Drag a track or stem onto the Studio tab, or select Add to Studio."))
        root.addWidget(shell,1)
        transport,bar=section("")
        row=QHBoxLayout()
        self.now_playing=label("No local preview")
        self.now_playing.setMinimumWidth(210)
        row.addWidget(self.now_playing,1)
        self.pause_button=button("Play",self.toggle)
        self.stop_button=button("Stop",self.stop)
        row.addWidget(self.pause_button)
        row.addWidget(self.stop_button)
        self.seek=QSlider(Qt.Orientation.Horizontal)
        self.seek.setRange(0,0)
        row.addWidget(self.seek,2)
        self.clock=label("0:00 / 0:00")
        row.addWidget(self.clock)
        bar.addLayout(row)
        self.status=label("")
        self.status.setWordWrap(True)
        bar.addWidget(self.status)
        root.addWidget(transport)
        self.player=QMediaPlayer(self)
        self.audio=QAudioOutput(self)
        self.audio.setVolume(.75)
        self.player.setAudioOutput(self.audio)
        self.player.durationChanged.connect(self.duration_changed)
        self.player.positionChanged.connect(self.position_changed)
        self.player.playbackStateChanged.connect(self.play_state)
        self.player.errorOccurred.connect(lambda _,message:self.status.setText(message))
        self.seek.sliderReleased.connect(lambda:self.player.setPosition(self.seek.value()))
        self.current_path=None
        self.refresh()

    def selected(self):
        item=self.tree.currentItem()
        if not item:
            return None,None
        return item.data(0,Qt.ItemDataRole.UserRole),item.data(1,Qt.ItemDataRole.UserRole)

    def refresh(self,*_):
        previous=self.selected()
        expanded={self.tree.topLevelItem(i).data(0,Qt.ItemDataRole.UserRole)
                  for i in range(self.tree.topLevelItemCount()) if self.tree.topLevelItem(i).isExpanded()}
        self.tree.blockSignals(True)
        self.tree.clear()
        search=self.filter.text().casefold().strip()
        for entry in self.controller.catalog.library_entries():
            song=entry.song
            channel=entry.video.channel if entry.video else ""
            hay=" ".join([entry.title,channel,bpm(song),key(song)]).casefold()
            if search and search not in hay:
                continue
            def item_for(title,role):
                it=LibraryItem([title,"Full mix" if role=="full" else role.capitalize(),channel,bpm(song),key(song),duration(song.duration)])
                it.setData(0,Qt.ItemDataRole.UserRole,entry.id)
                it.setData(1,Qt.ItemDataRole.UserRole,role)
                it.setData(3,Qt.ItemDataRole.UserRole+1,song.analysis.bpm or -1)
                it.setData(5,Qt.ItemDataRole.UserRole+1,song.duration or -1)
                return it
            item=item_for(entry.title,"full")
            if not entry.available:
                item.setText(1,"Missing file")
            self.tree.addTopLevelItem(item)
            for role,path in song.stems.items():
                if Path(path).is_file():
                    child=item_for(role.capitalize(),role)
                    item.addChild(child)
                    if previous==(entry.id,role):
                        self.tree.setCurrentItem(child)
            item.setExpanded(entry.id in expanded or bool(song.stems))
            if previous==(entry.id,"full"):
                self.tree.setCurrentItem(item)
        self.tree.blockSignals(False)
        self.update_buttons()

    def selected_entry(self):
        entry_id,role=self.selected()
        entry=self.controller.catalog.get(entry_id) if entry_id else None
        path=(entry.song.path if role=="full" else entry.song.stems.get(role)) if entry and entry.song else None
        return entry,role,path

    def update_buttons(self):
        entry,role,path=self.selected_entry()
        local=bool(path and Path(path).is_file())
        busy=self.controller.work_task is not None
        self.play_button.setEnabled(local)
        self.studio_button.setEnabled(local)
        self.detect_button.setEnabled(local and not busy)
        self.isolate_button.setEnabled(local and not busy)
        self.youtube_button.setEnabled(bool(entry and entry.video))
        self.import_button.setEnabled(not busy)
        self.pause_button.setEnabled(bool(self.current_path))
        self.stop_button.setEnabled(bool(self.current_path))

    def import_files(self):
        paths,_=QFileDialog.getOpenFileNames(self,"Import local audio","",AUDIO_FILTER)
        if paths:
            self.controller.import_local(paths)

    def preview(self):
        entry,role,path=self.selected_entry()
        if path and Path(path).is_file():
            self.controller.pause_studio()
            self.current_path=path
            self.now_playing.setText(entry.title if role=="full" else f"{entry.title} · {role}")
            self.player.setSource(QUrl.fromLocalFile(path))
            self.player.play()
            self.update_buttons()

    def toggle(self):
        if self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        elif self.current_path:
            self.controller.pause_studio()
            self.player.play()

    def stop(self):
        self.player.stop()

    def duration_changed(self,value):
        self.seek.setRange(0,value)
        self.position_changed(self.player.position())

    def position_changed(self,value):
        if not self.seek.isSliderDown():
            self.seek.setValue(value)
        self.clock.setText(f"{duration(value/1000)} / {duration(self.player.duration()/1000)}")

    def play_state(self,*_):
        self.pause_button.setText("Pause" if self.player.playbackState()==QMediaPlayer.PlaybackState.PlayingState else "Play")

    def process(self,analyze,stems):
        entry,_,_=self.selected_entry()
        if entry:
            self.controller.process_local(entry.id,analyze,stems)

    def isolate(self):
        entry,_,_=self.selected_entry()
        if not entry:
            return
        dialog=SeparationDialog(entry.title,self)
        if dialog.exec()==QDialog.DialogCode.Accepted:
            mode={"vocals":"Vocals","instrumental":"Instrumental","two":"Both","four":"Four stems"}[dialog.value()]
            self.process(False,mode)

    def youtube(self):
        entry,_,_=self.selected_entry()
        if entry and entry.video:
            self.controller.open_video(entry.video)

    def add(self):
        entry_id,role=self.selected()
        if entry_id:
            self.controller.send_to_studio(entry_id,role)


class MediaWorkspace(QWidget):
    queue_count = Signal(int)
    studio_import = Signal(object,str)

    def __init__(self,work,pause_studio,device,parent=None,thumbnails=True):
        super().__init__(parent)
        self.work=Path(work)
        self.catalog=Catalog(self.work/"catalog.sqlite")
        self.pause_studio=pause_studio
        self.device=device
        self.search_task=None
        self.work_task=None
        self.work_kind=None
        self.thumbnails=thumbnails
        self.thumbnail_cache={}
        self.pending_images=set()
        self.network=QNetworkAccessManager(self)
        self.discover=DiscoverPage(self)
        self.queue=QueuePage(self)
        self.library=LibraryPage(self)
        self.refresh()

    @property
    def busy(self):
        return self.search_task is not None or self.work_task is not None

    def refresh(self):
        self.queue.refresh()
        self.library.refresh()
        self.discover.update_cards()
        self.queue_count.emit(len(self.catalog.queue_entries()))

    def open_video(self,video):
        QDesktopServices.openUrl(QUrl(video.url))

    def explore(self,query):
        self.discover.choose_genre("All")
        self.discover.decade.setCurrentText("Any decade")
        self.discover.query.setText(query)
        self.discover.search()

    def enqueue(self,video):
        self.catalog.queue(video)
        self.refresh()

    def request_thumbnail(self,video):
        if not self.thumbnails:
            return
        if video.id in self.thumbnail_cache:
            card=self.discover.cards.get(video.id)
            if card:
                card.thumbnail.set_image(self.thumbnail_cache[video.id])
            return
        path=self.work/"thumbnails"/f"{video.id}.jpg"
        if path.is_file():
            pixmap=QPixmap(str(path))
            if not pixmap.isNull():
                self.store_thumbnail(video.id,pixmap)
                return
        if video.id in self.pending_images:
            return
        self.pending_images.add(video.id)
        request=QNetworkRequest(QUrl(video.thumbnail))
        request.setTransferTimeout(10000)
        reply=self.network.get(request)
        reply.finished.connect(lambda:self.thumbnail_done(video.id,reply,path))

    def store_thumbnail(self,vid,pixmap):
        self.thumbnail_cache[vid]=pixmap
        if len(self.thumbnail_cache)>120:
            self.thumbnail_cache.pop(next(iter(self.thumbnail_cache)))
        card=self.discover.cards.get(vid)
        if card:
            card.thumbnail.set_image(pixmap)

    def thumbnail_done(self,vid,reply,path):
        self.pending_images.discard(vid)
        data=bytes(reply.readAll())
        pixmap=QPixmap()
        if len(data)<600000 and pixmap.loadFromData(data):
            self.store_thumbnail(vid,pixmap)
            try:
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(data)
            except OSError:
                pass
        reply.deleteLater()

    def search(self,query,force=False):
        if self.search_task:
            return
        self.discover.searching(True)
        self.discover.status.setText("Searching YouTube…")
        def operation(task):
            if not force:
                cached=self.catalog.cached_search(query)
                if cached is not None:
                    return cached,True
            videos=search_youtube(query)
            self.catalog.cache_search(query,videos)
            return videos,False
        task=Task(operation,self)
        self.search_task=task
        task.finished.connect(self.search_done)
        task.start()

    def search_done(self):
        task=self.search_task
        self.search_task=None
        self.discover.searching(False)
        if task.error:
            self.discover.status.setText("Search failed. Use Refresh to retry.")
            QMessageBox.warning(self.discover,"YouTube search",task.error)
        else:
            videos,cached=task.result
            self.discover.set_results(videos,f"{len(videos)} results"+(" · cached" if cached else ""))
        task.deleteLater()

    def start_work(self,kind,operation):
        if self.work_task:
            return
        self.work_kind=kind
        task=Task(operation,self)
        self.work_task=task
        task.progress.connect(self.work_status)
        task.batch_progress.connect(self.queue.set_progress)
        task.changed.connect(self.refresh)
        task.finished.connect(self.work_done)
        self.queue.cancel_button.setVisible(kind=="checkout")
        self.queue.cancel_button.setEnabled(True)
        if kind=="checkout":
            self.queue.progress.show()
            self.queue.progress.setRange(0,0)
        self.refresh()
        task.start()

    def work_status(self,message):
        self.library.status.setText(message)
        self.queue.status.setText(message)

    def start_checkout(self,ids,authorized,analyze,stems):
        device=self.device()
        self.start_work("checkout",lambda task:checkout(
            self.catalog,ids,authorized,self.work,analyze,stems,device,task.cancel,
            task.batch_progress.emit,task.changed.emit))

    def work_done(self):
        task=self.work_task
        kind=self.work_kind
        self.work_task=None
        self.work_kind=None
        self.queue.current=None
        self.queue.cancel_button.hide()
        self.queue.progress.hide()
        self.refresh()
        if task.error:
            self.work_status("Operation failed.")
            QMessageBox.warning(self,"Media library",task.error)
        elif kind=="checkout":
            completed,failed,cancelled=task.result
            message=f"{completed} completed · {failed} need retry"+(" · stopped" if cancelled else "")
            self.work_status(message)
        else:
            self.work_status("Library updated.")
        task.deleteLater()

    def attach(self,entry_id,path):
        def operation(task):
            from desktop.downloader.downloader import import_file
            task.progress.emit("Importing local audio…")
            song=import_file(path,self.work/"sources")
            self.catalog.record_song(song,entry_id,queued=True)
        self.start_work("attach",operation)

    def import_local(self,paths):
        def operation(task):
            from desktop.downloader.downloader import import_file
            for path in paths:
                task.progress.emit(f"Importing {Path(path).name}…")
                self.catalog.record_song(import_file(path,self.work/"sources"))
                task.changed.emit()
        self.start_work("import",operation)

    def process_local(self,entry_id,analyze,stems):
        entry=self.catalog.get(entry_id)
        if not entry or not entry.available:
            return
        device=self.device()
        def operation(task):
            process_song(self.catalog,entry_id,deepcopy(entry.song),self.work,analyze,stems,device,
                         cancel=task.cancel,progress=task.progress.emit)
        self.start_work("process",operation)

    def register_songs(self,songs):
        for song in songs:
            if Path(song.path).is_file():
                self.catalog.record_song(song)
        self.refresh()

    def send_to_studio(self,entry_id,role):
        entry=self.catalog.get(entry_id)
        if not entry or not entry.available:
            return
        path=entry.song.path if role=="full" else entry.song.stems.get(role)
        if path and Path(path).is_file():
            self.library.stop()
            self.studio_import.emit(deepcopy(entry.song),path)
