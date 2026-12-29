"""Builders for in-memory Sources, and the Project Hail Mary (2026) remux as read by mediainfo and mkvmerge."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mkvlight.config import Config
from mkvlight.model import AudioTrack, Hdr, Source, SubtitleTrack, Video
from mkvlight.probe import parse

FIXTURES = Path(__file__).parent / "fixtures"
PHM = Path("/data/downloads/Project.Hail.Mary.2026.CUSTOM.MULTi.VF2.2160p.UHD.BLURAY.REMUX."
           "HDR10Plus.TrueHD.7.1.Atmos.HEVC-LaFistiniere.mkv")

HDR10 = Hdr(transfer="PQ", primaries="Display P3", min_nits=0.005, max_nits=4000, max_cll=1013, max_fall=142)
DV8 = Hdr(transfer="PQ", primaries="Display P3", min_nits=0.005, max_nits=4000, max_cll=1013, max_fall=142,
          dv_profile=8, hdr10plus=True)


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def audio(index: int, fmt: str = "E-AC-3", lang: str = "en", region: str = "", channels: int = 6, *,
          commercial: str = "", name: str = "", bitrate: int | None = None, **kw) -> AudioTrack:
    return AudioTrack(index=index, id=index, format=fmt, commercial=commercial or fmt, channels=channels,
                      language=lang, region=region, name=name, bitrate=bitrate, **kw)


def sub(index: int, lang: str = "en", region: str = "", events: int | None = 3000, *, codec: str = "PGS",
        name: str = "", forced: bool = False, sdh: bool = False, commentary: bool = False,
        id: int | None = None) -> SubtitleTrack:
    return SubtitleTrack(index=index, id=100 + index if id is None else id, codec=codec, language=lang,
                         region=region, name=name, events=events, forced_flag=forced, sdh_flag=sdh,
                         commentary=commentary)


def source(*tracks, hdr: Hdr = DV8, width: int = 3840, height: int = 2160, minutes: float = 120,
           chapters: int = 12, path: str = "Movie.Name.2026.2160p.UHD.BluRay.REMUX.mkv", **kw) -> Source:
    video = Video(width=width, height=height, fps=23.976, frames=round(minutes * 60 * 23.976),
                  duration_s=minutes * 60, hdr=hdr)
    return Source(Path(path), "Movie", video,
                  tuple(t for t in tracks if isinstance(t, AudioTrack)),
                  tuple(t for t in tracks if isinstance(t, SubtitleTrack)), chapters, **kw)


@pytest.fixture
def cfg(tmp_path) -> Config:
    return Config(work_dir=tmp_path / "encodes")


@pytest.fixture
def phm() -> Source:
    return parse(PHM, load("phm-mediainfo.json"), load("phm-mkvmerge.json"))
