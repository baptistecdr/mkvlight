"""Plan -> encode, check the result, then mkvpropre."""
from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

from . import probe
from .config import PRIMARIES
from .model import Source
from .plan import Plan
from .tools import ToolError, run_live

log = logging.getLogger(__name__)


def check(plan: Plan, out: Source) -> list[str]:
    """What the encode got wrong (empty when it matches the plan)."""
    problems: list[str] = []
    src, hdr = plan.source, out.video.hdr
    if (out.video.width, out.video.height) != plan.width_height:
        problems.append(f"size {out.video.width}x{out.video.height}, expected {'x'.join(map(str, plan.width_height))}")
    if not plan.test and abs(out.video.frames - src.video.frames) > 2:
        problems.append(f"{out.video.frames} frames, the source has {src.video.frames}")
    if plan.master_display and hdr.primaries not in PRIMARIES:
        problems.append(f"HDR10 mastering display primaries are wrong: {hdr.primaries!r}")
    if plan.max_cll and not hdr.max_cll:
        problems.append("MaxCLL / MaxFALL missing")
    if plan.dv != "none" and hdr.dv_profile != 8:
        problems.append(f"Dolby Vision profile is {hdr.dv_profile}, expected 8")
    if plan.hdr10plus and not hdr.hdr10plus:
        problems.append("HDR10+ metadata missing")
    if len(out.audio) != len(plan.audio):
        problems.append(f"{len(out.audio)} audio tracks, expected {len(plan.audio)}")
    if len(out.subtitles) != len(plan.subtitles):
        problems.append(f"{len(out.subtitles)} subtitle tracks, expected {len(plan.subtitles)}")
    if plan.chapters and not plan.test and not out.chapters:
        problems.append("chapters missing")
    return problems


def describe_output(out: Source, path: Path) -> list[str]:
    v, hdr = out.video, out.video.hdr
    kbps = path.stat().st_size * 8 / 1000 / v.duration_s if v.duration_s else 0
    formats = [f for f, on in (("Dolby Vision 8" if hdr.dv_profile == 8 else f"Dolby Vision {hdr.dv_profile}",
                                hdr.dv_profile is not None), ("HDR10+", hdr.hdr10plus), ("HDR10", hdr.is_hdr10)) if on]
    lines = [f"{path.stat().st_size / 1024**3:.2f} GiB, {v.width}x{v.height}, {kbps / 1000:.1f} Mb/s overall, "
             f"{' + '.join(formats) or 'SDR'}"]
    lines += [f"  {a.describe()}" for a in out.audio]
    lines += [f"  {s.describe()}" for s in out.subtitles]
    if out.chapters:
        lines.append(f"  {out.chapters} chapters")
    return lines


def free_space_ok(plan: Plan) -> bool:
    plan.temp.parent.mkdir(parents=True, exist_ok=True)
    needed = plan.size * 1.1 if not plan.test else 2 * 1024**3
    return shutil.disk_usage(plan.temp.parent).free > needed


def encode(plan: Plan) -> None:
    if plan.output.exists() and not plan.test:
        raise ToolError(f"{plan.output} already exists")
    if not free_space_ok(plan):
        raise ToolError(f"not enough free space in {plan.temp.parent} for ~{plan.size / 1024**3:.1f} GiB")
    code = run_live(plan.nvencc_args())
    if code != 0:
        plan.temp.unlink(missing_ok=True)
        raise ToolError(f"nvencc failed (exit {code})")


def mkvpropre(path: Path, library: Path | None) -> None:
    if not shutil.which("mkvpropre"):
        raise ToolError("mkvpropre not found")
    cmd = ["mkvpropre", str(path)] if library is None else ["mkvpropre", "--library", str(library), str(path)]
    log.info("\n   $ %s", " ".join(cmd))
    code = run_live(cmd)
    if code != 0:
        raise ToolError(f"mkvpropre failed (exit {code}), the encode is at {path}")


def apply(plan: Plan, library: Path | None = None, run_mkvpropre: bool = True) -> Path:
    """Encode, check, then hand the file to mkvpropre. Returns where the encode is."""
    encode(plan)
    out = probe.read(plan.temp)
    for line in describe_output(out, plan.temp):
        log.info("   %s", line)
    problems = check(plan, out)
    if problems:
        raise ToolError("the encode doesn't match the plan (left at "
                        f"{plan.temp}): " + "; ".join(problems))
    if plan.test:
        return plan.output
    os.replace(plan.temp, plan.output)
    if run_mkvpropre:
        mkvpropre(plan.output, library)
    return plan.output
