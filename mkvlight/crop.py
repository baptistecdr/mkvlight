"""Black bar detection.

One frame is decoded at several points of the film with NVEncC (no ffmpeg needed), and the
black rows and columns are measured on its luma plane. Dark scenes can only make bars look
bigger, never smaller, so the bars kept are the smallest seen: cropping never cuts picture.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from .model import Bars, CropResult, Video, spread
from .tools import ToolError, run

THRESHOLD = 24     # 8-bit limited range: black is 16
NOISE = 8          # bars of this many pixels or fewer are dark edges, not bars
MIN_SAMPLES = 3


def measure(luma: bytes, width: int, height: int, threshold: int = THRESHOLD) -> Bars:
    """Black bars of one 8-bit luma plane (one pixel in 8 is read)."""
    step = 8
    rows = [sum(luma[r * width:(r + 1) * width:step]) / len(range(0, width, step)) for r in range(height)]
    cols = [sum(luma[c:width * height:width * step]) / len(range(0, height, step)) for c in range(width)]

    def first(values: list[float]) -> int:
        return next((i for i, v in enumerate(values) if v > threshold), -1)

    top = first(rows)
    if top < 0:
        return Bars(-1, -1, -1, -1)
    return Bars(top, first(rows[::-1]), first(cols), first(cols[::-1]))


def even(n: int) -> int:
    return n - n % 2


def verdict(samples: list[tuple[str, Bars]], noise: int = NOISE) -> CropResult:
    """What to crop, from the bars of each sample."""
    seen = [b for _, b in samples if not b.black]
    if len(seen) < MIN_SAMPLES:
        return CropResult("unsure", None, tuple(samples), f"only {len(seen)} usable frame(s): not cropped")

    def side(values: list[int]) -> int:
        smallest = min(values)
        return 0 if smallest <= noise else even(smallest)

    top, bottom = side([b.top for b in seen]), side([b.bottom for b in seen])
    left, right = side([b.left for b in seen]), side([b.right for b in seen])
    full = [b for b in seen if b.top <= noise and b.bottom <= noise]
    boxed = [b for b in seen if b.top > noise and b.bottom > noise and abs(b.top - b.bottom) <= 2 * noise]

    if (top, bottom, left, right) != (0, 0, 0, 0):
        return CropResult("crop", (left, top, right, bottom), tuple(samples))
    if full and len(boxed) >= 2:
        return CropResult("variable", None, tuple(samples),
                          f"{len(full)} full-frame and {len(boxed)} letterboxed samples: variable aspect ratio, "
                          "not cropped (Dolby Vision keeps per-scene offsets)")
    return CropResult("none", None, tuple(samples))


def decode_luma(src: Path, start: str, video: Video, tmp: Path) -> bytes:
    """The first frame decoded after `start` (seeks land on the next keyframe), luma only."""
    out = tmp / f"{start.replace(':', '')}.yuv"
    run(["nvencc", "--avhw", "-i", str(src), "--seek", start, "--frames", "72",
         "-c", "raw", "--output-csp", "yuv420", "--output-depth", "8", "-f", "raw", "-o", str(out)])
    with out.open("rb") as fh:
        luma = fh.read(video.width * video.height)
    out.unlink()
    if len(luma) < video.width * video.height:
        raise ToolError(f"nvencc decoded no full frame at {start}")
    return luma


def detect(src: Path, video: Video, samples: int = 8) -> CropResult:
    found: list[tuple[str, Bars]] = []
    with tempfile.TemporaryDirectory(prefix="mkvlight-crop-") as tmp:
        for start in spread(video.duration_s, samples):
            try:
                luma = decode_luma(src, start, video, Path(tmp))
            except ToolError:
                continue
            found.append((start, measure(luma, video.width, video.height)))
    return verdict(found)
