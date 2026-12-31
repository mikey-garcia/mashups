import math
import os
import struct
import wave

import pytest
from desktop.editor.render import render
from desktop.ui import session
from shared.models import Clip, Project, Song, Analysis


def tone(path, frequency=440, seconds=2):
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        file.writeframes(b"".join(struct.pack("<h", int(10000*math.sin(2*math.pi*frequency*i/16000)))
                                  for i in range(int(seconds*16000))))
    return str(path)


def test_waveform_and_trim(tmp_path):
    source=tone(tmp_path/"tone.wav")
    wave_data=session.waveform(source)
    assert wave_data.duration==2.
    assert len(wave_data.peaks)==100 and max(wave_data.peaks)>.2
    clip=Clip(source,start=3,offset=.5,duration=1,stretch=2)
    trimmed=session.trim_edge(clip,wave_data,"left",3.5)
    assert (trimmed.start,trimmed.offset,trimmed.duration)==(3.5,.75,.75)
    assert session.end_of(trimmed,{source:wave_data})==5
    extended=session.trim_edge(trimmed,wave_data,"right",30)
    assert extended.duration==1.25
    with pytest.raises(ValueError):
        session.update_clip(clip,wave_data,offset=3)


@pytest.mark.parametrize("four", [False, True])
def test_separation_replaces_lane_and_preserves_alignment(tmp_path,monkeypatch,four):
    source=tone(tmp_path/"full.wav")
    from desktop.analysis import stems
    paths={k:tone(tmp_path/(k+".wav")) for k in ("vocals","drums","bass","other","instrumental")}
    calls=[]
    def fake_separate(path,out_dir,two_stem,device):
        calls.append((path,two_stem,device))
        return paths
    monkeypatch.setattr(stems,"separate",fake_separate)
    project=Project("edit",songs=[Song(source,"Test")],
                    clips=[Clip(source,start=2,offset=.5,duration=1,pitch=2,stretch=1.25)],
                    muted_sources=[source])
    result=session.separate_track(project,0,tmp_path,four,"cpu",lambda _:None)
    assert calls==[(source,not four,"cpu")]
    assert result.songs[0].path==source
    active=("vocals","drums","bass","other") if four else ("vocals","instrumental")
    assert len(result.clips)==len(active)
    assert [c.source for c in result.clips]==[paths[k] for k in active]
    assert all(c.start==2 and c.offset==.5 and c.duration==1 and c.pitch==2 and c.stretch==1.25 for c in result.clips)
    assert set(result.muted_sources)=={paths[k] for k in active}


def test_mute_solo_persist_and_render(tmp_path):
    a=tone(tmp_path/"a.wav")
    b=tone(tmp_path/"b.wav",660)
    project=Project("edit",clips=[Clip(a),Clip(b)],muted_sources=[a],solo_sources=[a])
    saved=tmp_path/"session.mashup"
    session.atomic_save(project,saved)
    loaded=Project.load(saved)
    assert loaded==project
    assert not loaded.is_audible(a) and not loaded.is_audible(b)
    output=render(loaded,str(tmp_path/"muted.wav"))
    from desktop.audio import probe
    assert probe(output)["duration"]==pytest.approx(2.)
    assert max(session.waveform(str(output)).peaks)==0
    loaded.solo_sources=[b]
    assert loaded.is_audible(b)
    assert max(session.waveform(str(render(loaded,str(tmp_path/"solo.wav")))).peaks)>.1


def test_tempo_match_is_not_alignment(tmp_path):
    path=tone(tmp_path/"tone.wav")
    project=Project("edit",songs=[Song(path,analysis=Analysis(bpm=100))])
    clip=Clip(path,start=4)
    changed=session.match_tempo(project,clip,session.waveform(path),125)
    assert changed.stretch==.8 and changed.start==4


def test_qt_editor_drag_split_undo_import(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt, QPoint
    from PySide6.QtTest import QTest
    from desktop.ui.app import MainWindow, STYLE
    app=QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLE)
    window=MainWindow(tmp_path/"workspace")
    window.show()
    source=tone(tmp_path/"first.wav",seconds=8)
    other=tone(tmp_path/"second.wav",660,seconds=8)
    window.import_paths([source,other])
    # Thread completion is queued back to the GUI event loop.
    for _ in range(400):
        if not window.job: break
        QTest.qWait(25)
    assert not window.job and len(window.project.clips)==2
    view=window.view
    view.zoom(40)
    view.refresh()
    app.processEvents()
    # Click and drag the body of the first clip one second.
    origin=QPoint(view.HEADER+40,view.RULER+35)
    QTest.mousePress(view.viewport(),Qt.MouseButton.LeftButton,pos=origin)
    QTest.mouseMove(view.viewport(),origin+QPoint(40,0),delay=10)
    QTest.mouseRelease(view.viewport(),Qt.MouseButton.LeftButton,pos=origin+QPoint(40,0))
    assert window.project.clips[0].start==pytest.approx(1)
    # Trim right edge by one second.
    right=QPoint(round(view.x(9))-2,view.RULER+35)
    QTest.mousePress(view.viewport(),Qt.MouseButton.LeftButton,pos=right)
    QTest.mouseMove(view.viewport(),right-QPoint(40,0),delay=10)
    QTest.mouseRelease(view.viewport(),Qt.MouseButton.LeftButton,pos=right-QPoint(40,0))
    assert window.project.clips[0].duration==pytest.approx(7)
    window.seek(3.)
    window.split()
    assert len(window.project.clips)==3
    assert window.project.clips[-1].start==3
    window.undo()
    assert len(window.project.clips)==2
    window.redo()
    assert len(window.project.clips)==3
    # Click lane mute and inspect persistent project state.
    QTest.mouseClick(view.viewport(),Qt.MouseButton.LeftButton,pos=QPoint(22,view.RULER+48))
    assert window.project.clips[0].source in window.project.muted_sources
    # Play triggers a real render in the worker; the headless runner has no
    # physical audio output, so validate the cached preview rather than speakers.
    window.toggle_play()
    for _ in range(400):
        if not window.job: break
        QTest.qWait(25)
    assert window.preview_path and window.preview_path.is_file()
    assert session.waveform(str(window.preview_path)).duration==pytest.approx(8.)
    window.stop()
    window.invalidate()
    window.path=tmp_path/"edited.mashup"
    assert window.save()
    assert Project.load(window.path)==window.project
    window.grab().save(str(tmp_path/"editor.png"))
    window.close()
    app.processEvents()


def test_import_link_uses_existing_downloader(tmp_path, monkeypatch):
    path = tone(tmp_path/"authorized.wav")
    calls = []
    def download(url, dest):
        calls.append((url, dest))
        return Song(path, "Imported audio")
    monkeypatch.setattr(session, "download", download)
    statuses = []
    project, waves = session.import_link("https://example.test/own-audio",tmp_path,statuses.append)
    assert calls == [("https://example.test/own-audio", tmp_path/"sources")]
    assert project.songs[0].title == "Imported audio"
    assert project.clips[0].source == path
    assert waves[path].duration == 2.
    assert len(statuses) == 2
    with pytest.raises(ValueError):
        session.import_link("file:///somewhere", tmp_path, statuses.append)
    assert len(calls)==1


@pytest.mark.parametrize("keep", ["vocals", "instrumental"])
def test_isolate_one_stem(tmp_path, monkeypatch, keep):
    source = tone(tmp_path/"full.wav")
    stems = {name: tone(tmp_path/(name+".wav")) for name in ("vocals","instrumental")}
    from desktop.analysis import stems as adapter
    monkeypatch.setattr(adapter, "separate", lambda *args, **kwargs: stems)
    p = Project("mix", songs=[Song(source, "Song")], clips=[Clip(source,start=3)])
    result = session.separate_track(p,0,tmp_path,False,"cpu",lambda _:None,keep=keep)
    assert [c.source for c in result.clips] == [stems[keep]]
    assert result.clips[0].start == 3
    assert result.songs[0].path == source
    assert result.songs[0].stems == stems


def test_qt_link_menu_and_friendly_controls(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from desktop.ui.app import MainWindow
    from desktop.ui.dialogs import LinkImportDialog, AudioSettingsDialog, SeparationDialog
    from desktop.ui.theme import apply_theme
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    window = MainWindow(tmp_path/"work")
    window.show()
    assert window.canvas.currentWidget() is window.empty
    assert {a.text() for a in window.import_menu.actions()}=={"Audio files…","Import from link…"}
    dialog = LinkImportDialog(window)
    dialog.url.setText("file:///wrong")
    dialog.permission.setChecked(True)
    assert not dialog.confirm.isEnabled()
    dialog.url.setText("https://example.test/my-own-audio")
    dialog.permission.setChecked(False)
    assert not dialog.confirm.isEnabled()
    dialog.permission.setChecked(True)
    assert dialog.confirm.isEnabled()
    dialog.accept()
    assert dialog.value()=="https://example.test/my-own-audio"

    downloaded = tone(tmp_path/"download.wav")
    monkeypatch.setattr(session, "download", lambda url, dest: Song(downloaded,"My audio"))
    window.import_link(dialog.value())
    for _ in range(400):
        if not window.job: break
        QTest.qWait(25)
    assert not window.job and len(window.project.clips)==1
    assert window.canvas.currentWidget() is window.view
    assert window.clip_label.text() == "My audio"
    assert window.separate_button.isVisible()
    assert window.fields["stretch"].value() == 100
    window.sliders["stretch"].setValue(125)
    assert window.project.clips[0].stretch == pytest.approx(.8)
    assert window.fields["stretch"].value() == 125
    assert window.fields["stretch"].suffix() == " %"
    window.undo()
    assert window.project.clips[0].stretch == 1
    window.select(0)
    window.fields["stretch"].setValue(80)
    window.change_field("stretch")
    assert window.project.clips[0].stretch == pytest.approx(1.25)
    assert window.sliders["stretch"].value() == 80
    settings = AudioSettingsDialog("rubberband","cpu",window)
    assert settings.values() == ("rubberband","cpu")
    settings.quality.setCurrentIndex(1)
    assert settings.values()[0] == "atempo"
    choice = SeparationDialog("My audio",window)
    choice.choices["instrumental"].setChecked(True)
    assert choice.value() == "instrumental"
    window.path = tmp_path/"test.mashup"
    assert window.save()
    window.close()
    app.processEvents()
