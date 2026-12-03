"""Re-encode UHD Blu-ray remuxes into light 4K releases with NVEncC.

Per file: probe -> plan -> apply.
  probe   tracks and HDR metadata (mediainfo, mkvmerge, dovi_tool), black bars, and the bitrate
          the film needs: short samples encoded at a constant QP (--quality), credits left out
  plan    that bitrate kept inside --size-min..--size-max GiB (audio included); the VO and French
          (VFF) audio, E-AC-3 Atmos copied, lossless tracks converted to E-AC-3 768 kb/s;
          full + forced PGS subtitles in both languages; Dolby Vision 7 -> 8.1, 8 copied;
          HDR10+ and HDR10 kept
  apply   NVEncC (HEVC 10-bit, 2-pass VBR) into --work-dir, checks (size, frames, HDR, tracks),
          then mkvpropre (and --library)

--dry-run stops after the plan. The source is never changed or deleted.

Exit code: 0 all files done, 1 some failed, 2 missing tools or bad arguments.
"""
from __future__ import annotations

import argparse
import logging
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

from . import __version__
from .apply import apply
from .config import GIB, Config
from .model import Source, hms
from .plan import Options, Plan, make_plan
from .probe import probe
from .tools import ToolError, missing_tools

log = logging.getLogger(__name__)

TIMESTAMP = re.compile(r"\d{1,2}:\d{2}:\d{2}")


def crop_value(value: str) -> str | tuple[int, int, int, int]:
    if value in ("auto", "none"):
        return value
    parts = value.split(",")
    if len(parts) != 4 or not all(p.strip().isdigit() for p in parts):
        raise argparse.ArgumentTypeError("auto, none or left,top,right,bottom (e.g. 0,42,0,42)")
    return tuple(int(p) for p in parts)  # type: ignore[return-value]


def timestamp(value: str) -> str:
    if not TIMESTAMP.fullmatch(value):
        raise argparse.ArgumentTypeError("hh:mm:ss")
    return value


def build_parser(defaults: Config) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="mkvlight", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", type=Path, metavar="FILE")
    ap.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    ap.add_argument("--dry-run", action="store_true", help="probe and print the plan, encode nothing")
    ap.add_argument("--detach", action="store_true",
                    help="run in a detached tmux session (survives logout), logging to --work-dir")
    ap.add_argument("--test", action="store_true",
                    help="encode only 2 minutes, to test-*.mkv in --work-dir, no mkvpropre")
    ap.add_argument("--test-start", type=timestamp, default=defaults.test_start, metavar="HH:MM:SS",
                    help="where --test starts (default %(default)s)")
    ap.add_argument("-q", "--quiet", action="store_true", help="only print warnings and errors")

    b = ap.add_argument_group("bitrate")
    b.add_argument("--size-min", type=float, default=defaults.size_min_gib, metavar="GIB",
                   help="smallest file size, in GiB (default %(default)s)")
    b.add_argument("--size-max", type=float, default=defaults.size_max_gib, metavar="GIB",
                   help="largest file size, in GiB (default %(default)s)")
    b.add_argument("--quality", type=int, default=defaults.quality_qp, metavar="QP",
                   help="QP the samples are encoded at: lower keeps more grain (default %(default)s)")
    b.add_argument("--samples", type=int, default=defaults.samples, metavar="N",
                   help="number of 10-second samples (default %(default)s)")
    b.add_argument("--size", type=float, metavar="GIB", help="aim for this size instead (no samples)")
    b.add_argument("--bitrate", type=int, metavar="KBPS", help="video bitrate in kb/s (no samples)")

    v = ap.add_argument_group("video")
    v.add_argument("--crop", type=crop_value, default="auto", metavar="auto|none|L,T,R,B",
                   help="black bars: detected (default), kept, or given in pixels")
    v.add_argument("--dv", choices=("auto", "copy", "8.1", "none"), default="auto",
                   help="Dolby Vision: auto (profile 7 -> 8.1, 8 copied), copy, 8.1 or none (dropped)")

    t = ap.add_argument_group("tracks and output")
    t.add_argument("--original", metavar="LANG", help="VO language (default: the first audio track's)")
    t.add_argument("--name", help='output name, "Title (Year)" (default: from the file name)')
    t.add_argument("--work-dir", type=Path, default=defaults.work_dir,
                   help="where encodes are written (default %(default)s)")
    t.add_argument("--library", type=Path, metavar="DIR", help="passed to mkvpropre: move the result into DIR")
    t.add_argument("--no-mkvpropre", action="store_true", help="leave the encode in --work-dir as is")
    return ap


def detach_command(argv: list[str], work_dir: Path, now: float | None = None) -> tuple[str, Path, list[str]]:
    """tmux session name, log file and command that re-run these arguments, minus --detach."""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    session = f"mkvlight-{stamp}"
    log_file = work_dir / f"{session}.log"
    inner = [sys.executable, "-m", "mkvlight", *[a for a in argv if a != "--detach"]]
    shell = f"{shlex.join(inner)} 2>&1 | tee -a {shlex.quote(str(log_file))}"
    return session, log_file, ["tmux", "new-session", "-d", "-s", session, "sh", "-c", shell]


def size_gib(n: float) -> str:
    return f"{n / GIB:.1f} GiB"


def describe_source(source: Source) -> list[str]:
    v, h = source.video, source.video.hdr
    formats = []
    if h.dv_profile is not None:
        formats.append(f"Dolby Vision {h.dv_profile}" + (f" ({h.dv_el})" if h.dv_el else ""))
    if h.hdr10plus:
        formats.append("HDR10+")
    if h.is_hdr10:
        formats.append(f"HDR10 ({h.primaries}, {h.min_nits:g}-{h.max_nits:g} nits"
                       + (f", MaxCLL {h.max_cll}/{h.max_fall}" if h.max_cll else "") + ")")
    elif h.transfer:
        formats.append(h.transfer)
    lines = [f"source  {v.width}x{v.height} {v.fps:g} fps, {hms(v.duration_s)}, {' + '.join(formats) or 'SDR'}, "
             f"{size_gib(source.path.stat().st_size) if source.path.exists() else '?'}"]
    if source.complexity:
        c = source.complexity
        lines.append(f"samples at QP {c.qp}: " + ", ".join(f"{s.start} {s.kbps / 1000:.1f}" for s in c.samples)
                     + f" Mb/s -> average {c.kbps / 1000:.1f} Mb/s (constant QP; VBR needs less)")
    return lines


def describe_plan(plan: Plan) -> list[str]:
    b = plan.bitrate
    w, h = plan.width_height
    lines = [f"video   HEVC 10-bit {w}x{h}, {b.kbps} kb/s (peak {b.max_kbps}): {b.reason}",
             f"        Dolby Vision {plan.dv}" + (", HDR10+" if plan.hdr10plus else "")
             + (", HDR10" if plan.master_display else "")]
    lines += [f"audio   {a.describe()}" for a in plan.audio]
    lines += [f"subs    {s.role}: {s.track.describe()}" for s in plan.subtitles]
    kept = {a.track.id for a in plan.audio} | {s.track.id for s in plan.subtitles}
    dropped = [t.describe() for t in (*plan.source.audio, *plan.source.subtitles) if t.id not in kept]
    if dropped:
        lines.append(f"dropped {len(dropped)}: " + "; ".join(dropped))
    if plan.chapters:
        lines.append(f"chapters {plan.source.chapters}")
    lines += [f"· {n}" for n in plan.notes]
    if plan.test:
        lines.append(f"test    2 minutes from {plan.test}")
    else:
        lines.append(f"size    ≈ {size_gib(plan.size)}, audio {plan.audio_kbps} kb/s")
    lines.append(f"output  {plan.output}")
    lines.append(f"$ {shlex.join(plan.nvencc_args())}")
    return lines


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    defaults = Config()
    args = build_parser(defaults).parse_args(argv)
    logging.basicConfig(format="%(message)s", level=logging.WARNING if args.quiet else logging.INFO)

    if args.size_min > args.size_max:
        log.error("--size-min is larger than --size-max")
        return 2
    missing = missing_tools()
    if missing:
        log.error("missing tools: %s", ", ".join(missing))
        return 2
    if args.library and not args.library.is_dir():
        log.error("library folder not found: %s", args.library)
        return 2

    if args.detach and not args.dry_run:
        if not shutil.which("tmux"):
            log.error("--detach needs tmux")
            return 2
        args.work_dir.mkdir(parents=True, exist_ok=True)
        session, log_file, cmd = detach_command(argv, args.work_dir)
        subprocess.run(cmd, check=True)
        log.warning("started in tmux session %s\n  follow: tail -f %s\n  attach: tmux attach -t %s",
                    session, shlex.quote(str(log_file)), session)
        return 0

    cfg = replace(defaults, size_min_gib=args.size_min, size_max_gib=args.size_max, quality_qp=args.quality,
                  samples=args.samples, work_dir=args.work_dir)
    options = Options(vo=args.original, crop=args.crop, dv=args.dv, bitrate=args.bitrate, size_gib=args.size,
                      name=args.name if len(args.files) == 1 else None,
                      test=args.test_start if args.test else None)
    sample = not (args.bitrate or args.size)

    failed: list[Path] = []
    for f in args.files:
        f = f.absolute()
        log.info("\n== %s", f.name)
        try:
            source = probe(f, cfg, detect_crop=args.crop == "auto", sample=sample,
                           forced_crop=args.crop if isinstance(args.crop, tuple) else None)
            for line in describe_source(source):
                log.info("   %s", line)
            plan = make_plan(source, cfg, options)
            for line in describe_plan(plan):
                log.info("   %s", line)
            for w in plan.warnings:
                log.warning("   ! %s", w)
            if args.dry_run:
                continue
            log.info("   START %s", time.strftime("%Y-%m-%dT%H:%M:%S"))
            out = apply(plan, args.library, run_mkvpropre=not (args.no_mkvpropre or args.test))
            log.info("   DONE %s %s", time.strftime("%Y-%m-%dT%H:%M:%S"), out)
        except (ToolError, OSError, ValueError) as e:
            log.error("   FAILED %s", e)
            failed.append(f)

    if len(args.files) > 1 or failed:
        log.warning("\nDone: %d file(s), %d failed", len(args.files), len(failed))
        for f in failed:
            log.warning("   - %s", f)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
