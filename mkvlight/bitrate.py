"""How many bits a film needs, and the bitrate <-> size arithmetic.

The film is sampled: short clips spread over it (credits and logos left out) are encoded at a
constant QP, the quality wanted, and their bitrate is measured. Grainy or busy films need more,
clean animation much less. A 2-pass VBR encode at that average lands at about the same average
QP. The bitrate is then kept inside the wanted size range.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .model import Complexity, Sample, Video, spread
from .tools import ToolError, run

OVERHEAD = 1.005       # Matroska container, subtitles, chapters


def size_bytes(video_kbps: float, audio_kbps: float, duration_s: float) -> int:
    return int((video_kbps + audio_kbps) * 1000 / 8 * duration_s * OVERHEAD)


def video_kbps_for(size: float, audio_kbps: float, duration_s: float) -> float:
    """Video bitrate that makes a file of `size` bytes."""
    return size * 8 / 1000 / duration_s / OVERHEAD - audio_kbps


@dataclass(frozen=True)
class Choice:
    kbps: int
    max_kbps: int
    reason: str


def choose(cfg: Config, duration_s: float, audio_kbps: float, needed_kbps: float | None = None,
           size_gib: float | None = None, kbps: int | None = None) -> Choice:
    """The video bitrate: given (`kbps`), for a size (`size_gib`), or the one the film needs
    (`needed_kbps`, from the samples) kept inside the size range."""
    def done(value: float, reason: str) -> Choice:
        value = max(cfg.bitrate_step, round(value / cfg.bitrate_step) * cfg.bitrate_step)
        peak = max(cfg.max_bitrate_min, round(value * cfg.max_bitrate_ratio / 1000) * 1000)
        return Choice(int(value), int(peak), reason)

    if kbps:
        return done(kbps, "given with --bitrate")
    if size_gib:
        return done(video_kbps_for(size_gib * 1024**3, audio_kbps, duration_s), f"for {size_gib:g} GiB (--size)")
    lo_size, hi_size = cfg.size_bounds_bytes()
    lo = video_kbps_for(lo_size, audio_kbps, duration_s)
    hi = video_kbps_for(hi_size, audio_kbps, duration_s)
    if needed_kbps is None:
        return done((lo + hi) / 2, "middle of the size range (no samples)")
    needed = needed_kbps * cfg.calibration
    if needed < lo:
        return done(lo, f"the film needs ~{needed:.0f} kb/s for QP {cfg.quality_qp}; "
                        f"raised to the {cfg.size_min_gib:g} GiB minimum")
    if needed > hi:
        return done(hi, f"the film needs ~{needed:.0f} kb/s for QP {cfg.quality_qp}; "
                        f"capped at the {cfg.size_max_gib:g} GiB maximum (quality will be lower)")
    return done(needed, f"what the film needs for QP {cfg.quality_qp}")


def sample_cmd(src: Path, start: str, frames: int, qp: int, crop: tuple[int, int, int, int] | None,
               out: Path) -> list[str]:
    cmd = ["nvencc", "--avhw", "-i", str(src), "--seek", start, "--frames", str(frames),
           "--codec", "hevc", "--profile", "main10", "--output-depth", "10", "--preset", "quality",
           "--cqp", str(qp)]
    if crop:
        cmd += ["--crop", ",".join(map(str, crop))]
    return cmd + ["-o", str(out)]


def measure(src: Path, video: Video, crop: tuple[int, int, int, int] | None, cfg: Config) -> Complexity:
    """Encode the samples at cfg.quality_qp and measure their bitrate."""
    samples: list[Sample] = []
    seconds = cfg.sample_frames / video.fps
    with tempfile.TemporaryDirectory(prefix="mkvlight-samples-") as tmp:
        for start in spread(video.duration_s, cfg.samples, 0.05, 0.90):
            out = Path(tmp) / f"{start.replace(':', '')}.hevc"
            try:
                run(sample_cmd(src, start, cfg.sample_frames, cfg.quality_qp, crop, out))
            except ToolError:
                continue
            if out.exists() and out.stat().st_size:
                samples.append(Sample(start, out.stat().st_size * 8 / 1000 / seconds))
            out.unlink(missing_ok=True)
    if not samples:
        raise ToolError("no sample could be encoded (is another encode using the GPU? the T1000 has no memory "
                        "left for a second 4K decoder)")
    return Complexity(cfg.quality_qp, tuple(samples))
