"""Persistent discovery queue and local audio library (SQLite, no cloud)."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time

from desktop.discovery import Video
from shared.models import Analysis, Song


@dataclass(frozen=True)
class Entry:
    id: str
    title: str
    video: Video | None
    song: Song | None
    queued: bool
    error: str | None

    @property
    def available(self):
        return self.song is not None and Path(self.song.path).is_file()


def song_from_json(value):
    if not value:
        return None
    data = json.loads(value)
    return Song(**(data | {"analysis": Analysis(**data.get("analysis", {}))}))


class Catalog:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS media (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, video TEXT,
                    song TEXT, source_path TEXT, queued INTEGER NOT NULL DEFAULT 0,
                    error TEXT, created REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS media_source ON media(source_path);
                CREATE TABLE IF NOT EXISTS searches (
                    query TEXT PRIMARY KEY, results TEXT NOT NULL, created REAL NOT NULL
                );
            """)

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def decode(row):
        if row is None:
            return None
        video = Video(**json.loads(row["video"])) if row["video"] else None
        return Entry(row["id"], row["title"], video, song_from_json(row["song"]),
                     bool(row["queued"]), row["error"])

    def get(self, entry_id):
        with self.db() as db:
            return self.decode(db.execute("SELECT * FROM media WHERE id=?", (entry_id,)).fetchone())

    def queue(self, video):
        entry_id = "yt:" + video.id
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            old = self.decode(db.execute("SELECT * FROM media WHERE id=?", (entry_id,)).fetchone())
            if old and old.available and not old.queued:
                return entry_id
            db.execute("""
                INSERT INTO media(id,title,video,queued,created) VALUES(?,?,?,1,?)
                ON CONFLICT(id) DO UPDATE SET title=excluded.title,video=excluded.video,queued=1
            """, (entry_id, video.title, json.dumps(asdict(video)), time.time()))
        return entry_id

    def unqueue(self, entry_id):
        with self.db() as db:
            db.execute("UPDATE media SET queued=0,error=NULL WHERE id=?", (entry_id,))

    def queue_entries(self):
        with self.db() as db:
            return [self.decode(row) for row in db.execute(
                "SELECT * FROM media WHERE queued=1 ORDER BY created,id")]

    def library_entries(self):
        with self.db() as db:
            rows = db.execute("SELECT * FROM media WHERE song IS NOT NULL ORDER BY video IS NULL, created DESC,id").fetchall()
        entries, seen = [], set()
        for row in rows:
            entry = self.decode(row)
            if entry.song.path not in seen:
                seen.add(entry.song.path)
                entries.append(entry)
        return entries

    def record_song(self, song, entry_id=None, *, queued=None):
        """Save/merge cached analysis and stems without losing richer previous metadata."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if entry_id is None:
                old_row = db.execute("SELECT * FROM media WHERE source_path=? ORDER BY video IS NULL LIMIT 1",
                                     (song.path,)).fetchone()
                entry_id = old_row["id"] if old_row else "local:" + hashlib.sha256(song.path.encode()).hexdigest()
            else:
                old_row = db.execute("SELECT * FROM media WHERE id=?", (entry_id,)).fetchone()
            old = self.decode(old_row)
            stored = song_from_json(json.dumps(asdict(song)))
            if old and old.song and old.song.path == song.path:
                if not stored.analysis.bpm:
                    stored.analysis = old.song.analysis
                stored.stems = {**old.song.stems, **stored.stems}
            title = old.title if old and old.video else stored.title or Path(stored.path).stem
            stored.title = title
            flag = bool(queued) if queued is not None else bool(old and old.queued)
            payload = json.dumps(asdict(stored), allow_nan=False)
            db.execute("""
                INSERT INTO media(id,title,song,source_path,queued,created) VALUES(?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET title=excluded.title,song=excluded.song,
                    source_path=excluded.source_path,queued=excluded.queued
            """, (entry_id, title, payload, stored.path, int(flag), time.time()))
        return entry_id

    def fail(self, entry_id, message):
        with self.db() as db:
            db.execute("UPDATE media SET error=? WHERE id=?", (str(message)[:1200], entry_id))

    def complete(self, entry_id):
        self.unqueue(entry_id)

    def cache_search(self, query, videos):
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO searches VALUES(?,?,?)",
                       (query, json.dumps([asdict(video) for video in videos]), time.time()))

    def cached_search(self, query, max_age=86400):
        with self.db() as db:
            row = db.execute("SELECT * FROM searches WHERE query=?", (query,)).fetchone()
        if row and time.time() - row["created"] <= max_age:
            return [Video(**video) for video in json.loads(row["results"])]
        return None


class Cancelled(Exception):
    pass


def check_cancel(cancel):
    if cancel.is_set():
        raise Cancelled()


def process_song(catalog, entry_id, song, work, analyze=False, stems="None", device="cpu",
                 *, cancel=None, progress=lambda _: None):
    """Cache completed stages immediately, so retries do not repeat completed work."""
    cancel = cancel or threading.Event()
    catalog.record_song(song, entry_id)
    check_cancel(cancel)
    if analyze and not song.analysis.bpm:
        from desktop.analysis.music import analyze as detect
        progress("Analyzing BPM and key")
        song.analysis = Analysis(**detect(song.path))
        catalog.record_song(song, entry_id)
    check_cancel(cancel)
    if stems != "None":
        required = ("vocals","drums","bass","other") if stems == "Four stems" else ("vocals","instrumental")
        if not all(name in song.stems and Path(song.stems[name]).is_file() for name in required):
            from desktop.analysis.stems import separate
            progress("Isolating stems")
            separated = separate(song.path, Path(work)/"stems", two_stem=stems!="Four stems", device=device)
            song.stems.update(separated)
            catalog.record_song(song, entry_id)
    check_cancel(cancel)
    return song


def checkout(catalog, entry_ids, authorized_ids, work, analyze, stems, device,
             cancel, progress, changed):
    """Process only explicitly authorized queued URLs or already-local audio.

    Authorization is supplied per run and is deliberately not persisted. Stops
    between stages, with successful imports/analysis retained for retry.
    """
    from desktop.downloader.downloader import download
    ids = list(dict.fromkeys(entry_ids))
    completed, failures = 0, 0
    for index, entry_id in enumerate(ids, 1):
        if cancel.is_set():
            break
        entry = catalog.get(entry_id)
        if not entry or not entry.queued:
            continue
        def report(stage):
            progress(index, len(ids), entry_id, f"{stage}: {entry.title}")
        try:
            song = entry.song if entry.available else None
            if song is None:
                if entry_id not in authorized_ids or entry.video is None:
                    raise ValueError("Download permission is required; attach your local audio instead.")
                report("Downloading")
                song = download(entry.video.url, Path(work)/"sources")
                song.title = entry.title
                catalog.record_song(song, entry_id, queued=True)
                changed()
            process_song(catalog, entry_id, song, work, analyze, stems, device,
                         cancel=cancel, progress=report)
            catalog.complete(entry_id)
            completed += 1
        except Cancelled:
            changed()
            break
        except Exception as exc:
            catalog.fail(entry_id, str(exc) or type(exc).__name__)
            failures += 1
        changed()
    return completed, failures, cancel.is_set()
