"""UI-independent operations over the existing project/renderer model."""
from array import array
from dataclasses import dataclass, replace
from pathlib import Path
import math
import subprocess
import sys
import tempfile

from desktop.audio import probe
from desktop.downloader.downloader import import_file, download
from shared.models import Analysis, Clip, Project


@dataclass(frozen=True)
class Waveform:
    duration: float
    peaks: tuple[float, ...]
    bin_seconds: float = .02


def waveform(path: str) -> Waveform:
    """Decode actual audio, collecting stereo peaks in 20 ms bins."""
    duration = probe(path)["duration"]
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(path),
         "-map", "0:a:0", "-vn", "-ar", "8000", "-ac", "2", "-f", "s16le", "-"],
        capture_output=True, check=True,
    )
    samples = array("h", result.stdout)
    if sys.byteorder != "little":
        samples.byteswap()
    block = 320  # 160 stereo frames
    peaks = tuple(max(map(abs, samples[i:i+block]), default=0) / 32768
                  for i in range(0, len(samples), block))
    return Waveform(duration, peaks)


def read_waveforms(project: Project, cache=None):
    cache = cache or {}
    return {source: cache[source] if source in cache else waveform(source)
            for source in dict.fromkeys(c.source for c in project.clips)}


def duration_of(clip: Clip, waves: dict[str, Waveform]) -> float:
    remaining = waves[clip.source].duration - clip.offset
    return max(0., min(remaining, clip.duration) if clip.duration is not None else remaining)


def end_of(clip, waves):
    return clip.start + duration_of(clip, waves) * clip.stretch


def update_clip(clip, wave, **changes):
    candidate = replace(clip, **changes)
    candidate.validate()
    remaining = wave.duration - candidate.offset
    if remaining <= 0 or (candidate.duration is not None and candidate.duration > remaining + 1/48000):
        raise ValueError("Trim must stay inside the source audio.")
    return candidate


def trim_edge(clip, wave, edge, time):
    """Trim in timeline seconds, retaining the opposite edge and source mapping."""
    source_len = duration_of(clip, {clip.source: wave})
    minimum = min(.02, source_len)
    if edge == "left":
        delta = (time - clip.start) / clip.stretch
        delta = max(-min(clip.offset, clip.start / clip.stretch), min(delta, source_len - minimum))
        return update_clip(clip, wave, start=max(0., clip.start + delta * clip.stretch),
                           offset=max(0., clip.offset + delta), duration=source_len - delta)
    if edge == "right":
        length = max(minimum, min((time - clip.start) / clip.stretch, wave.duration - clip.offset))
        return update_clip(clip, wave, duration=length)
    raise ValueError("Unknown trim edge")


def import_tracks(paths, work: Path, progress):
    result = Project("Imported")
    for path in paths:
        progress(f"Importing {Path(path).name}…")
        song = import_file(path, work / "sources")
        result.songs.append(song)
        result.clips.append(Clip(song.path))
    return result, read_waveforms(result)


def import_link(url, work: Path, progress):
    """Import an authorized single URL with the existing yt-dlp adapter."""
    from urllib.parse import urlsplit
    value = urlsplit(url.strip())
    if value.scheme not in ("http", "https") or not value.hostname:
        raise ValueError("Enter a valid HTTP or HTTPS media URL.")
    progress("Downloading audio…")
    song = download(url.strip(), work / "sources")
    progress("Building waveform…")
    imported = Project("Imported", songs=[song], clips=[Clip(song.path)])
    return imported, read_waveforms(imported)


def source_song(project, source):
    return next((s for s in project.songs if source == s.path or source in s.stems.values()), None)


def source_label(project, source):
    song = source_song(project, source)
    if not song:
        return Path(source).stem
    if song.path == source:
        return song.title or Path(source).stem
    stem = next((k for k, v in song.stems.items() if v == source), "stem")
    return f"{song.title} / {stem.replace('_', ' ')}"


def separate_track(project, index, work, four, device, progress, keep=None):
    """Replace a lane's original clips with aligned stem clips, retaining the source."""
    from desktop.analysis.stems import separate
    clip = project.clips[index]
    song = source_song(project, clip.source)
    if song is None or song.path != clip.source:
        raise ValueError("Select an original full-song clip to separate.")
    progress(f"Isolating audio: {song.title}…")
    song.stems = separate(song.path, work / "stems", two_stem=not four, device=device)
    # The instrumental is the sum of drums/bass/other; never play it alongside those.
    names = ("vocals", "drums", "bass", "other") if four else ("vocals", "instrumental")
    if keep is not None:
        if keep not in names:
            raise ValueError("Choose a valid stem to keep.")
        names = (keep,)
    paths = [song.stems[name] for name in names]
    new_clips = []
    for c in project.clips:
        if c.source == song.path:
            new_clips.extend(replace(c, source=p) for p in paths)
        else:
            new_clips.append(c)
    project.clips = new_clips
    for attribute in ("muted_sources", "solo_sources"):
        values = getattr(project, attribute)
        if song.path in values:
            values.remove(song.path)
            values.extend(p for p in paths if p not in values)
    progress("Building stem waveforms…")
    return project


def analyze_song(project, source, progress):
    from desktop.analysis.music import analyze
    song = source_song(project, source)
    if song is None:
        raise ValueError("No associated song; import an audio file first.")
    progress(f"Analyzing {song.title}…")
    song.analysis = Analysis(**analyze(song.path))
    return project


def match_tempo(project, clip, wave, target):
    song = source_song(project, clip.source)
    if not song or not song.analysis.bpm or not math.isfinite(song.analysis.bpm):
        raise ValueError("Analyze the song before matching tempo.")
    return update_clip(clip, wave, stretch=song.analysis.bpm / target)


def atomic_save(project, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        staged = Path(temp) / "project.mashup"
        project.save(staged)
        staged.replace(path)
