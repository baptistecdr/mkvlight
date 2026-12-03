"""Defaults: target size, quality, languages, encoder settings."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

GIB = 1024**3

# Mastering display primaries, in NVEncC's --master-display notation (units of 0.00002).
# `--master-display copy` is broken in NVEncC 9.43 (primaries come out 0,0), so they are always explicit.
PRIMARIES = {
    "Display P3": "G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)",
    "BT.2020": "G(8500,39850)B(6550,2300)R(35400,14600)WP(15635,16450)",
    "BT.709": "G(15000,30000)B(7500,3000)R(32000,16500)WP(15635,16450)",
}


@dataclass(frozen=True)
class Config:
    # ---- size and quality --------------------------------------------------
    # The bitrate is the one that keeps the film at `quality_qp` (measured on samples),
    # kept inside this size range, audio included.
    size_min_gib: float = 7.0
    size_max_gib: float = 10.0
    # Constant QP the samples are encoded at. 21 kept the film grain of Michael (2026) at 8 Mb/s;
    # 24 (Project Hail Mary at 8 Mb/s) visibly smoothed it away.
    quality_qp: int = 21
    # Constant-QP samples overestimate: 2-pass VBR with lookahead and AQ reaches the same average QP
    # with fewer bits. Project Hail Mary: QP 24 samples averaged 10.9 Mb/s, while the full VBR encode at
    # 8 Mb/s averaged QP 24.3 (~10.15 Mb/s of samples) -> 8000 / 10150.
    calibration: float = 0.79
    samples: int = 8
    sample_frames: int = 240          # 10 s at 23.976 fps
    bitrate_step: int = 100           # kb/s, the chosen bitrate is rounded to this
    max_bitrate_min: int = 30000      # kb/s, VBR peak: at least this...
    max_bitrate_ratio: float = 3.0    # ...or this many times the average

    # ---- tracks ------------------------------------------------------------
    native: str = "fr"                # kept next to the VO, audio and subtitles
    native_region: str = "FR"         # fr-FR (VFF) rather than fr-CA (VFQ)
    audio_codec: str = "eac3"
    audio_bitrate: int = 768          # kb/s, converted tracks (5.1 at most)
    forced_ratio: float = 0.25        # forced subtitles: fewer events than this share of the full track

    # ---- files ---------------------------------------------------------------
    work_dir: Path = field(default_factory=lambda: Path.home() / "encodes")
    test_start: str = "00:35:00"
    test_frames: int = 2880           # 2 minutes at 23.976 fps

    def size_bounds_bytes(self) -> tuple[int, int]:
        return int(self.size_min_gib * GIB), int(self.size_max_gib * GIB)


# mediainfo / mkvmerge codec names -> what to do with an audio track.
#   copy     already Dolby (Plex plays it everywhere)
#   convert  lossless or DTS -> E-AC-3
AUDIO_COPY = ("E-AC-3", "AC-3")
LOSSLESS = ("TrueHD", "MLP FBA", "DTS-HD Master Audio", "FLAC", "PCM", "DTS XLL")

# Track names that mark a track as not the main one: regular expressions, matched case-insensitively.
COMMENTARY = r"comment"
DESCRIPTION = r"\bad\b|audio ?description|malvoyant"
SDH = r"\bsdh\b|\bcc\b|malentendant|hearing"
QUEBEC = r"\bvfq\b|qu[ée]b|canad"
