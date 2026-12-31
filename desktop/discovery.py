"""YouTube metadata discovery; never retrieves media bytes."""
from dataclasses import dataclass
import json
import math
import re
import subprocess
import sys

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
GENRES = (
    "Gospel", "Soul", "Funk", "Jazz", "Blues", "Psychedelic soul", "City pop",
    "Bollywood", "Latin", "International", "Electronic", "R&B", "Hip hop",
    "Classical", "Disco", "Reggae", "Folk",
)
DECADES = ("Any decade", "1940s", "1950s", "1960s", "1970s", "1980s",
           "1990s", "2000s", "2010s", "2020s")


@dataclass(frozen=True)
class Video:
    id: str
    title: str
    channel: str = ""
    duration: float | None = None
    views: int | None = None
    uploaded: str | None = None

    def __post_init__(self):
        if not VIDEO_ID.fullmatch(self.id):
            raise ValueError("Invalid YouTube video ID")

    @property
    def url(self):
        return f"https://www.youtube.com/watch?v={self.id}"

    @property
    def thumbnail(self):
        return f"https://i.ytimg.com/vi/{self.id}/mqdefault.jpg"


def build_query(query="", genre="", decade="Any decade"):
    parts = [query.strip(), genre.strip(), "" if decade == "Any decade" else decade]
    return " ".join(part for part in parts if part) or "music"


def positive_number(number):
    if isinstance(number, (int, float)) and math.isfinite(number) and number >= 0:
        return number
    return None


def parse_results(payload):
    videos = []
    seen = set()
    for item in payload.get("entries") or []:
        if not isinstance(item, dict):
            continue
        video_id = item.get("id")
        if not isinstance(video_id, str) or not VIDEO_ID.fullmatch(video_id) or video_id in seen:
            continue
        # Flat search can include live videos without a duration; leave unknown.
        if item.get("is_live") or item.get("live_status") == "is_live":
            continue
        seen.add(video_id)
        date = item.get("upload_date")
        if not isinstance(date, str) or not re.fullmatch(r"[0-9]{8}", date):
            date = None
        views = positive_number(item.get("view_count"))
        videos.append(Video(
            video_id, str(item.get("title") or "Untitled video"),
            str(item.get("channel") or item.get("uploader") or ""),
            positive_number(item.get("duration")), int(views) if views is not None else None, date,
        ))
    return videos


def search_youtube(query, limit=24):
    """Return a flat metadata search using yt-dlp, no API key or audio download."""
    if not query.strip():
        raise ValueError("Enter a search term.")
    limit = max(1, min(60, int(limit)))
    try:
        result = subprocess.run([
            sys.executable, "-m", "yt_dlp", "--ignore-config", "--flat-playlist",
            "--skip-download", "--dump-single-json", "--no-warnings",
            "--socket-timeout", "15", "--retries", "1",
            "--", f"ytsearch{limit}:{query.strip()}",
        ], capture_output=True, text=True, encoding="utf-8", errors="replace",
           timeout=65, check=True)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("YouTube search timed out. Try again.") from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError((exc.stderr or "YouTube search failed.").strip()[-1000:]) from exc
    return parse_results(json.loads(result.stdout))


def sort_videos(videos, order):
    if order == "Most viewed":
        return sorted(videos, key=lambda v: v.views if v.views is not None else -1, reverse=True)
    if order == "Recently uploaded":
        return sorted(videos, key=lambda v: v.uploaded or "", reverse=True)
    return list(videos)
