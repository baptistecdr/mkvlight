"""Read a remux into a Source: tracks and HDR metadata, black bars, and how many bits it needs."""
from __future__ import annotations

import json
import logging
import re
import tempfile
from dataclasses import replace
from pathlib import Path

from . import bitrate, crop
from .config import Config
from .model import AudioTrack, Hdr, Source, SubtitleTrack, Video, split_language
from .tools import ToolError, run

log = logging.getLogger(__name__)

SUBTITLE_CODECS = {"HDMV PGS": "PGS", "SubRip/SRT": "SRT", "SubStationAlpha": "ASS", "VobSub": "VobSub",
                   "WebVTT": "WebVTT"}


def number(value, kind=float):
    """mediainfo values: "1445", "1445 cd/m2", "23.976"; None when missing."""
    if value is None:
        return None
    m = re.search(r"-?\d+(\.\d+)?", str(value))
    return kind(float(m.group())) if m else None


def parse_hdr(v: dict) -> Hdr:
    fmt = v.get("HDR_Format", "") or ""
    profile = re.search(r"dv(?:he|av)\.0*(\d+)", v.get("HDR_Format_Profile", "") or "")
    lum = v.get("MasteringDisplay_Luminance", "") or ""     # "min: 0.0001 cd/m2, max: 1000 cd/m2"

    def luminance(key: str) -> float | None:
        if v.get(f"MasteringDisplay_Luminance_{key.capitalize()}"):
            return number(v[f"MasteringDisplay_Luminance_{key.capitalize()}"])
        m = re.search(rf"{key}: ([\d.]+)", lum)
        return float(m.group(1)) if m else None

    return Hdr(
        transfer=v.get("transfer_characteristics", "") or "",
        primaries=v.get("MasteringDisplay_ColorPrimaries") or None,
        min_nits=luminance("min"),
        max_nits=luminance("max"),
        max_cll=number(v.get("MaxCLL"), int),
        max_fall=number(v.get("MaxFALL"), int),
        dv_profile=int(profile.group(1)) if profile else (None if "Dolby Vision" not in fmt else 0),
        hdr10plus="2094 App 4" in fmt or "HDR10+" in (v.get("HDR_Format_Compatibility") or ""),
    )


def parse(path: Path, mediainfo: dict, mkvmerge: dict) -> Source:
    """Source from `mediainfo --Output=JSON` and `mkvmerge -J` (no crop, no samples)."""
    mi = mediainfo["media"]["track"]
    general = next(t for t in mi if t["@type"] == "General")
    v = next((t for t in mi if t["@type"] == "Video"), None)
    if v is None:
        raise ToolError("no video track")
    duration = number(v.get("Duration")) or number(general.get("Duration")) or 0.0
    fps = number(v.get("FrameRate")) or 23.976
    video = Video(width=int(v["Width"]), height=int(v["Height"]), fps=fps,
                  frames=number(v.get("FrameCount"), int) or round(duration * fps),
                  duration_s=duration, hdr=parse_hdr(v))

    by_order = {number(t.get("StreamOrder"), int): t for t in mi if "StreamOrder" in t}
    audio: list[AudioTrack] = []
    subtitles: list[SubtitleTrack] = []
    for t in mkvmerge.get("tracks", []):
        p = t.get("properties", {})
        info = by_order.get(t["id"], {})
        language, region = split_language(p.get("language_ietf"), p.get("language"))
        if t["type"] == "audio":
            audio.append(AudioTrack(
                index=len(audio) + 1, id=t["id"],
                format=info.get("Format", "") or t.get("codec", ""),
                commercial=info.get("Format_Commercial_IfAny", "") or t.get("codec", ""),
                channels=number(info.get("Channels"), int) or p.get("audio_channels") or 2,
                language=language, region=region, name=p.get("track_name", "") or "",
                bitrate=number(info.get("BitRate"), int),
                commentary=bool(p.get("flag_commentary")), description=bool(p.get("flag_visual_impaired"))))
        elif t["type"] == "subtitles":
            subtitles.append(SubtitleTrack(
                index=len(subtitles) + 1, id=t["id"],
                codec=SUBTITLE_CODECS.get(t.get("codec", ""), t.get("codec", "")),
                language=language, region=region, name=p.get("track_name", "") or "",
                events=number(info.get("ElementCount"), int) or p.get("num_index_entries"),
                forced_flag=bool(p.get("forced_track")), sdh_flag=bool(p.get("flag_hearing_impaired")),
                commentary=bool(p.get("flag_commentary"))))
    chapters = sum(c.get("num_entries", 0) for c in mkvmerge.get("chapters") or [])
    title = general.get("Title") or general.get("Movie") or \
        mkvmerge.get("container", {}).get("properties", {}).get("title", "")
    return Source(path, title, video, tuple(audio), tuple(subtitles), chapters)


def parse_dv_summary(summary: str) -> str | None:
    """'Profile: 7 (MEL)' -> "MEL" (dovi_tool info -s)."""
    m = re.search(r"Profile:\s*7\s*\((FEL|MEL)\)", summary)
    return m.group(1) if m else None


def dv_enhancement_layer(path: Path) -> str | None:
    """FEL or MEL, from the RPUs of the first 2000 frames."""
    with tempfile.TemporaryDirectory(prefix="mkvlight-rpu-") as tmp:
        rpu = Path(tmp) / "RPU.bin"
        run(["dovi_tool", "extract-rpu", "-i", str(path), "--limit", "2000", "-o", str(rpu)])
        return parse_dv_summary(run(["dovi_tool", "info", "-i", str(rpu), "-s"]))


def read(path: Path) -> Source:
    """Tracks and HDR metadata only (fast)."""
    mediainfo = json.loads(run(["mediainfo", "--Output=JSON", str(path)]))
    mkvmerge = json.loads(run(["mkvmerge", "-J", str(path)]))
    if not mkvmerge.get("container", {}).get("recognized"):
        raise ToolError("not a file mkvmerge can read")
    source = parse(path, mediainfo, mkvmerge)
    if source.video.hdr.dv_profile == 7:
        try:
            source = replace(source, video=replace(source.video, hdr=replace(
                source.video.hdr, dv_el=dv_enhancement_layer(path))))
        except ToolError as e:
            log.warning("   ! could not read the Dolby Vision enhancement layer: %s", e)
    return source


def probe(path: Path, cfg: Config, detect_crop: bool = True, sample: bool = True,
          forced_crop: tuple[int, int, int, int] | None = None) -> Source:
    """Read the file, detect black bars, and measure what bitrate it needs (minutes on a 4K film)."""
    source = read(path)
    if detect_crop:
        log.info("   detecting black bars...")
        source = replace(source, crop=crop.detect(path, source.video))
    if sample:
        area = forced_crop or (source.crop.crop if source.crop else None)
        log.info("   encoding %d samples at QP %d...", cfg.samples, cfg.quality_qp)
        source = replace(source, complexity=bitrate.measure(path, source.video, area, cfg))
    return source
