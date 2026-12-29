"""What a remux contains, as read from mediainfo, mkvmerge and dovi_tool."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .config import COMMENTARY, DESCRIPTION, LOSSLESS, QUEBEC, SDH

# Legacy Matroska codes -> IETF, for tracks without an IETF tag.
LEGACY_LANGUAGES = {"eng": "en", "fre": "fr", "fra": "fr", "ger": "de", "deu": "de", "spa": "es", "ita": "it",
                    "jpn": "ja", "kor": "ko", "chi": "zh", "zho": "zh", "por": "pt", "rus": "ru", "und": "und"}


def split_language(ietf: str | None, legacy: str | None = None) -> tuple[str, str]:
    """("fr-FR", _) -> ("fr", "FR"); (None, "fre") -> ("fr", "")."""
    if ietf and ietf != "und":
        base, _, region = ietf.partition("-")
        return base.lower(), region.upper()
    return LEGACY_LANGUAGES.get((legacy or "und").lower(), (legacy or "und").lower()), ""


def matches(pattern: str, name: str) -> bool:
    return bool(re.search(pattern, name or "", re.IGNORECASE))


@dataclass(frozen=True)
class Hdr:
    transfer: str = ""                   # "PQ", "HLG", "" (SDR)
    primaries: str | None = None         # mastering display: "Display P3", "BT.2020"
    min_nits: float | None = None
    max_nits: float | None = None
    max_cll: int | None = None
    max_fall: int | None = None
    dv_profile: int | None = None        # 5, 7, 8; None without Dolby Vision
    dv_el: str | None = None             # profile 7 enhancement layer: "FEL" or "MEL"
    hdr10plus: bool = False

    @property
    def is_hdr10(self) -> bool:
        return self.transfer == "PQ" and self.primaries is not None and self.max_nits is not None


@dataclass(frozen=True)
class Video:
    width: int
    height: int
    fps: float
    frames: int
    duration_s: float
    hdr: Hdr = Hdr()


@dataclass(frozen=True)
class AudioTrack:
    index: int                # 1-based among audio tracks: NVEncC's numbering
    id: int                   # mkvmerge track id
    format: str               # mediainfo Format: "E-AC-3", "MLP FBA", "DTS", "AC-3"...
    commercial: str           # mediainfo Format_Commercial_IfAny, e.g. "Dolby TrueHD with Dolby Atmos"
    channels: int
    language: str             # "fr", "en"
    region: str               # "FR", "CA", ""
    name: str = ""
    bitrate: int | None = None    # b/s
    commentary: bool = False
    description: bool = False     # audio description (visually impaired)

    @property
    def atmos(self) -> bool:
        return "atmos" in f"{self.commercial} {self.name}".lower()

    @property
    def lossless(self) -> bool:
        return any(x in f"{self.format} {self.commercial}" for x in LOSSLESS)

    @property
    def quebec(self) -> bool:
        return self.region == "CA" or matches(QUEBEC, self.name)

    @property
    def main(self) -> bool:
        """Not a commentary or an audio description."""
        return not (self.commentary or self.description or matches(COMMENTARY, self.name)
                    or matches(DESCRIPTION, self.name))

    def describe(self) -> str:
        lang = f"{self.language}-{self.region}" if self.region else self.language
        label = self.commercial or self.format
        return f"audio {self.index} ({lang}, {label}, {self.channels} ch{', ' + repr(self.name) if self.name else ''})"


@dataclass(frozen=True)
class SubtitleTrack:
    index: int                # 1-based among subtitle tracks: NVEncC's numbering
    id: int
    codec: str                # "PGS", "SRT", "ASS", "VobSub"
    language: str
    region: str
    name: str = ""
    events: int | None = None
    forced_flag: bool = False
    sdh_flag: bool = False
    commentary: bool = False

    @property
    def sdh(self) -> bool:
        return self.sdh_flag or matches(SDH, self.name)

    @property
    def quebec(self) -> bool:
        return self.region == "CA" or matches(QUEBEC, self.name)

    @property
    def main(self) -> bool:
        """Not the subtitles of a commentary."""
        return not (self.commentary or matches(COMMENTARY, self.name))

    def describe(self) -> str:
        lang = f"{self.language}-{self.region}" if self.region else self.language
        events = f", {self.events} events" if self.events is not None else ""
        return f"subtitles {self.index} ({lang}, {self.codec}{events}{', ' + repr(self.name) if self.name else ''})"


@dataclass(frozen=True)
class Bars:
    """Black bars of one frame, in pixels; all -1 for a black frame."""
    top: int
    bottom: int
    left: int
    right: int

    @property
    def black(self) -> bool:
        return self.top < 0


@dataclass(frozen=True)
class CropResult:
    verdict: str                                    # "crop", "none", "variable", "unsure"
    crop: tuple[int, int, int, int] | None = None   # left, top, right, bottom
    samples: tuple[tuple[str, Bars], ...] = ()      # (timestamp, bars)
    detail: str = ""


@dataclass(frozen=True)
class Sample:
    start: str          # hh:mm:ss
    kbps: float


@dataclass(frozen=True)
class Complexity:
    """Bitrate the film needs at a constant QP, measured on samples."""
    qp: int
    samples: tuple[Sample, ...]

    @property
    def kbps(self) -> float:
        return sum(s.kbps for s in self.samples) / len(self.samples)


@dataclass(frozen=True)
class Source:
    path: Path
    title: str
    video: Video
    audio: tuple[AudioTrack, ...]
    subtitles: tuple[SubtitleTrack, ...]
    chapters: int = 0
    crop: CropResult | None = None
    complexity: Complexity | None = None


def hms(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def spread(duration_s: float, n: int, start: float = 0.0, end: float = 1.0) -> list[str]:
    """n timestamps at the centres of n equal slices of [start, end] × duration."""
    span = (end - start) * duration_s
    return [hms(start * duration_s + span * (2 * i + 1) / (2 * n)) for i in range(n)]
