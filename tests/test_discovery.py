"""Discovery and checkout tests. Remote services are mocked; no media fetched."""
import json
import os
from pathlib import Path
import subprocess
import threading

import pytest

from desktop.catalog import Catalog, checkout
from desktop.discovery import Video, build_query, search_youtube, sort_videos
from shared.models import Analysis, Song

V1 = Video("AbcDEF12345", "Example gospel recording", "Example uploader", 120, 50, "20200101")
V2 = Video("AbcDEF12346", "Example soul recording", "Example uploader", 170, 100, "20210101")


def test_search_metadata_only(monkeypatch):
    calls = []
    rows = [
        {"id": V1.id, "title": V1.title, "channel": V1.channel,
         "duration": 120, "view_count": 50, "upload_date": "20200101"},
        {"id": V2.id, "title": V2.title, "channel": V2.channel,
         "duration": 170, "view_count": 100, "upload_date": "20210101"},
        {"id": V1.id}, {"id": "invalid"}, {"id": "AbcDEF12347", "is_live": True},
        None, {"id": "AbcDEF12348", "title": "Missing metadata", "duration": -1},
    ]
    def run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0, json.dumps({"entries": rows}), "")
    monkeypatch.setattr(subprocess, "run", run)
    query = build_query("choir", "Gospel", "1970s")
    assert query == "choir Gospel 1970s"
    videos = search_youtube(query)
    assert videos[:2] == [V1, V2] and len(videos) == 3
    assert videos[2].duration is None and videos[2].uploaded is None
    assert sort_videos(videos, "Most viewed")[:2] == [V2, V1]
    assert sort_videos(videos, "Recently uploaded")[:2] == [V2, V1]
    args, kwargs = calls[0]
    assert "--flat-playlist" in args and "--skip-download" in args
    assert "--ignore-config" in args and args[-1] == "ytsearch24:choir Gospel 1970s"
    assert kwargs["timeout"] > 0
    assert V1.url == "https://www.youtube.com/watch?v=" + V1.id


def test_catalog_persistence_and_dedup(tmp_path):
    db = Catalog(tmp_path/"catalog.sqlite")
    assert db.cached_search("gospel") is None
    db.cache_search("gospel", [V1, V2])
    id1 = db.queue(V1)
    assert db.queue(V1) == id1
    db = Catalog(db.path)
    assert db.cached_search("gospel") == [V1, V2]
    assert db.cached_search("gospel", max_age=-1) is None
    assert [e.id for e in db.queue_entries()] == [id1]
    path = tmp_path/"audio.wav"
    path.touch()
    db.record_song(Song(str(path), "local", Analysis(99.0, "C")), id1)
    db.record_song(Song(str(path), "local"), id1)
    db.complete(id1)
    assert db.queue(V1) == id1 and db.queue_entries() == []
    assert db.library_entries()[0].song.analysis.bpm == 99.0
    assert db.record_song(Song(str(path))) == id1
    assert len(db.library_entries()) == 1


def test_checkout_authorization_and_partial_retry(tmp_path, monkeypatch):
    from desktop.downloader import downloader
    from desktop.analysis import music, stems
    db = Catalog(tmp_path/"catalog.sqlite")
    eid = db.queue(V1)
    audio = tmp_path/"audio.wav"
    audio.touch()
    calls = []
    def download(url, out):
        calls.append(url)
        return Song(str(audio), duration=10)
    monkeypatch.setattr(downloader, "download", download)
    monkeypatch.setattr(music, "analyze", lambda path: {"bpm": 94., "key": "F", "beats": []})
    def fail(*args, **kwargs):
        raise RuntimeError("Mock separator failed")
    monkeypatch.setattr(stems, "separate", fail)
    def run(authorized, cancel=None):
        return checkout(db,[eid],authorized,tmp_path,True,"Both","cpu",
                        cancel or threading.Event(),lambda *args: None,lambda: None)
    assert run(set()) == (0,1,False)
    assert not calls and "permission" in db.get(eid).error
    assert run({eid}) == (0,1,False)
    assert calls == [V1.url]
    assert db.get(eid).queued and db.get(eid).song.analysis.bpm == 94.
    assert "separator failed" in db.get(eid).error
    separated = {name: str(tmp_path/(name+".wav")) for name in ("vocals","instrumental")}
    for p in separated.values(): Path(p).touch()
    monkeypatch.setattr(stems, "separate", lambda *args, **kwargs: separated)
    # An already imported track may be retried locally without remote permission.
    assert run(set()) == (1,0,False)
    assert calls == [V1.url] and db.get(eid).song.stems == separated
    assert not db.get(eid).queued and db.get(eid).error is None


def test_checkout_stops_between_stages(tmp_path, monkeypatch):
    from desktop.downloader import downloader
    from desktop.analysis import music
    db = Catalog(tmp_path/"catalog.sqlite")
    ids = [db.queue(V1), db.queue(V2)]
    cancel = threading.Event()
    path = tmp_path/"tone.wav"
    path.touch()
    def download(*args):
        cancel.set()
        return Song(str(path))
    monkeypatch.setattr(downloader,"download",download)
    monkeypatch.setattr(music,"analyze",lambda *args: pytest.fail("Should stop before analysis"))
    assert checkout(db,ids,set(ids),tmp_path,True,"None","cpu",cancel,
                    lambda *args:None,lambda:None) == (0,0,True)
    assert db.get(ids[0]).available and db.get(ids[0]).queued
    assert not db.get(ids[1]).available


def test_discover_queue_library_studio(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt, QMimeData, QPointF
    from PySide6.QtGui import QDropEvent
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from desktop.ui.app import MainWindow
    from desktop.ui import media
    from desktop.ui.theme import apply_theme
    from desktop.analysis import music, stems
    from test_editor import tone
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    win = MainWindow(tmp_path/"work")
    win.media.thumbnails = False
    win.show()
    audio = tone(tmp_path/"test-tone.wav")
    vocals = tone(tmp_path/"test-vocals.wav", 660)
    instrumental = tone(tmp_path/"test-instrumental.wav", 880)
    searches = []
    monkeypatch.setattr(media, "search_youtube", lambda q: searches.append(q) or [V1,V2])
    monkeypatch.setattr(music,"analyze",lambda path: {"bpm":100.,"key":"C","beats":[]})
    monkeypatch.setattr(stems,"separate",lambda *a,**kw: {"vocals":vocals,"instrumental":instrumental})
    def wait(ready):
        for _ in range(400):
            if ready(): break
            QTest.qWait(25)
        assert ready()
    win.nav_buttons["Discover"].click()
    win.media.discover.genre_buttons["Gospel"].click()
    wait(lambda:win.media.search_task is None)
    assert searches == ["Gospel"]
    assert len(win.media.discover.cards) == 2
    win.media.discover.cards[V1.id].add.click()
    win.media.discover.cards[V2.id].add.click()
    assert win.nav_buttons["Download queue"].text().endswith("(2)")
    win.nav_buttons["Download queue"].click()
    queue = win.media.queue
    assert queue.tree.topLevelItemCount() == 2
    assert not queue.download_button.isEnabled()
    first = queue.tree.topLevelItem(0)
    first.setCheckState(0,Qt.CheckState.Checked)
    assert queue.download_button.isEnabled()
    first.setCheckState(0,Qt.CheckState.Unchecked)
    assert not queue.download_button.isEnabled()
    eid = "yt:"+V1.id
    win.media.attach(eid,audio)
    wait(lambda:win.media.work_task is None)
    assert queue.download_button.isEnabled()
    queue.stems.setCurrentText("Both")
    queue.download_button.click()
    wait(lambda:win.media.work_task is None)
    entry = win.media.catalog.get(eid)
    assert entry.available and not entry.queued and entry.song.analysis.bpm == 100.
    assert queue.tree.topLevelItemCount() == 1
    win.nav_buttons["Library"].click()
    lib = win.media.library
    assert lib.tree.topLevelItemCount() == 1
    item = lib.tree.topLevelItem(0)
    assert item.childCount() == 2
    lib.filter.setText("100.0")
    assert lib.tree.topLevelItemCount() == 1
    item = lib.tree.topLevelItem(0)
    lib.tree.setCurrentItem(item)
    lib.studio_button.click()
    wait(lambda:win.job is None)
    assert win.pages.currentWidget() is win.studio_page
    assert win.project.clips[0].source == entry.song.path
    win.nav_buttons["Library"].click()
    # Exercise the same custom drop payload that LibraryTree sends.
    mime = QMimeData()
    mime.setData(media.MIME,json.dumps({"id":eid,"role":"vocals"}).encode())
    drop = QDropEvent(QPointF(10,10),Qt.DropAction.CopyAction,mime,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    win.nav_buttons["Studio"].dropEvent(drop)
    wait(lambda:win.job is None)
    assert drop.isAccepted()
    assert [clip.source for clip in win.project.clips] == [entry.song.path,vocals]
    assert win.project.songs[0].analysis.bpm == 100.
    win.path = tmp_path/"session.mashup"
    assert win.save()
    win.close()
    app.processEvents()
