"""Source -> Plan: which tracks, which HDR options, which bitrate. Pure logic, no I/O."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .bitrate import Choice, choose, size_bytes
from .config import AUDIO_COPY, GIB, PRIMARIES, Config
from .model import AudioTrack, Source, SubtitleTrack

# Assumed bitrates (kb/s) of copied tracks that don't state one.
FALLBACK_KBPS = {"E-AC-3": 768, "AC-3": 640, "MLP FBA": 4500, "TrueHD": 4500, "DTS": 1509}

Crop = tuple[int, int, int, int]


@dataclass(frozen=True)
class Options:
    vo: str | None = None                  # VO language; default: the first main audio track's
    crop: str | Crop = "auto"              # "auto", "none" or (left, top, right, bottom)
    dv: str = "auto"                       # "auto", "copy", "8.1", "none"
    bitrate: int | None = None             # kb/s, instead of the samples
    size_gib: float | None = None          # target size, instead of the samples
    name: str | None = None                # "Title (Year)"; default: from the file name
    test: str | None = None                # start of a 2-minute test encode


@dataclass(frozen=True)
class AudioChoice:
    track: AudioTrack
    role: str              # "VO" or the native language
    action: str            # "copy" or "convert"
    kbps: int              # for the size estimate
    downmix: bool = False  # 7.1 -> 5.1

    def describe(self) -> str:
        if self.action == "copy":
            what = "copied"
        else:
            what = f"converted to E-AC-3 {self.kbps} kb/s" + (" 5.1" if self.downmix else "")
        return f"{self.role}: {self.track.describe()} -> {what}"


@dataclass(frozen=True)
class SubtitleChoice:
    track: SubtitleTrack
    role: str              # "VO", "VO forced", "fr", "fr forced"


@dataclass
class Plan:
    source: Source
    name: str
    output: Path
    temp: Path
    audio: list[AudioChoice]
    subtitles: list[SubtitleChoice]
    chapters: bool
    crop: Crop | None
    dv: str                    # "copy", "8.1", "none"
    hdr10plus: bool
    master_display: str | None
    max_cll: str | None
    bitrate: Choice
    test: str | None = None
    test_frames: int = 0
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def audio_kbps(self) -> int:
        return sum(a.kbps for a in self.audio)

    @property
    def size(self) -> int:
        return size_bytes(self.bitrate.kbps, self.audio_kbps, self.source.video.duration_s)

    @property
    def width_height(self) -> tuple[int, int]:
        v = self.source.video
        if not self.crop:
            return v.width, v.height
        left, top, right, bottom = self.crop
        return v.width - left - right, v.height - top - bottom

    def nvencc_args(self) -> list[str]:
        cmd = ["nvencc", "--avhw", "-i", str(self.source.path), "-o", str(self.temp),
               "--codec", "hevc", "--profile", "main10", "--output-depth", "10",
               "--preset", "quality", "--vbr", str(self.bitrate.kbps), "--max-bitrate", str(self.bitrate.max_kbps),
               "--multipass", "2pass-full", "--lookahead", "32", "--aq",
               "--colormatrix", "auto", "--colorprim", "auto", "--transfer", "auto", "--chromaloc", "auto"]
        if self.master_display:
            cmd += ["--master-display", self.master_display]
        if self.max_cll:
            cmd += ["--max-cll", self.max_cll]
        if self.hdr10plus:
            cmd += ["--dhdr10-info", "copy"]
        if self.crop:
            cmd += ["--crop", ",".join(map(str, self.crop))]
        if self.dv == "copy":
            cmd += ["--dolby-vision-profile", "copy", "--dolby-vision-rpu", "copy"]
        elif self.dv == "8.1":
            cmd += ["--dolby-vision-profile", "8.1", "--dolby-vision-rpu", "copy"]
        if self.dv != "none" and self.crop:
            cmd += ["--dolby-vision-rpu-prm", "crop=true"]     # active area offsets (L5) -> 0
        copies = [a for a in self.audio if a.action == "copy"]
        if copies:
            cmd += ["--audio-copy", ",".join(str(a.track.index) for a in copies)]
        for a in self.audio:
            if a.action == "convert":
                n = a.track.index
                cmd += ["--audio-codec", f"{n}?eac3", "--audio-bitrate", f"{n}?{a.kbps}"]
                if a.downmix:
                    cmd += ["--audio-stream", f"{n}?5.1"]
        if self.subtitles:
            cmd += ["--sub-copy", ",".join(str(s.track.index) for s in self.subtitles)]
        if self.chapters:
            cmd += ["--chapter-copy"]
        if self.test:
            cmd += ["--seek", self.test, "--frames", str(self.test_frames)]
        return cmd


# ---- names -------------------------------------------------------------------

def name_from_file(path: Path) -> str:
    """"Project.Hail.Mary.2026.CUSTOM.MULTi.2160p..." -> "Project Hail Mary (2026)"."""
    words = [w.strip("()[]") for w in re.split(r"[.\s_]+", path.stem) if w.strip("()[]")]

    def is_year(i: int) -> bool:
        return i < len(words) and bool(re.fullmatch(r"(19|20)\d\d", words[i]))

    for i in range(1, len(words)):
        if is_year(i):
            while is_year(i + 1):      # "Blade.Runner.2049.2017": the last year is the release year
                i += 1
            return f"{' '.join(words[:i])} ({words[i]})"
    return " ".join(words)


def safe_name(name: str) -> str:
    """A file name that stays in the work directory."""
    name = re.sub(r'[/\\:\0]', "-", name).strip(" .")
    return name or "encode"


# ---- audio -------------------------------------------------------------------

def audio_rank(t: AudioTrack) -> tuple:
    """Best first: E-AC-3 Atmos (copied, keeps Atmos), lossless, Dolby, the rest; then channels."""
    if t.format == "E-AC-3" and t.atmos:
        group = 0
    elif t.lossless:
        group = 1
    elif t.format in AUDIO_COPY:
        group = 2
    else:
        group = 3
    return group, -t.channels, t.index


def pick_audio(tracks: list[AudioTrack], role: str, cfg: Config) -> AudioChoice | None:
    if not tracks:
        return None
    t = min(tracks, key=audio_rank)
    if t.format in AUDIO_COPY:
        kbps = round(t.bitrate / 1000) if t.bitrate else FALLBACK_KBPS.get(t.format, 768)
        return AudioChoice(t, role, "copy", kbps)
    kbps = cfg.audio_bitrate if t.channels > 2 else 224
    return AudioChoice(t, role, "convert", kbps, downmix=t.channels > 6)


def native_pool(tracks: list, cfg: Config, what: str, warnings: list[str]) -> list:
    """Native-language tracks, France French (VFF) rather than Québec (VFQ) when there is one."""
    mine = [t for t in tracks if t.language == cfg.native]
    regular = [t for t in mine if not t.quebec]
    if mine and not regular:
        warnings.append(f"only Québec French {what} (VFQ): using it")
        return mine
    return regular


# ---- subtitles -----------------------------------------------------------------

def pick_subtitles(tracks: list[SubtitleTrack], role: str, cfg: Config) -> list[SubtitleChoice]:
    """The full track (not SDH when possible) and the forced one; image subtitles (PGS) first."""
    if not tracks:
        return []
    images = [t for t in tracks if t.codec in ("PGS", "VobSub")]
    pool = images or tracks
    most = max((t.events or 0 for t in pool), default=0)

    def is_forced(t: SubtitleTrack) -> bool:
        return t.forced_flag or (bool(most) and t.events is not None and t.events < cfg.forced_ratio * most)

    forced = [t for t in pool if is_forced(t)]
    full = [t for t in pool if not is_forced(t)]
    chosen: list[SubtitleChoice] = []
    if full:
        chosen.append(SubtitleChoice(min(full, key=lambda t: (t.sdh, -(t.events or 0), t.index)), role))
    if forced:
        chosen.append(SubtitleChoice(min(forced, key=lambda t: (not t.forced_flag, t.index)), f"{role} forced"))
    return chosen


# ---- the plan ------------------------------------------------------------------

def vo_language(source: Source, options: Options) -> str:
    if options.vo:
        return options.vo
    main = [a for a in source.audio if a.main and a.language != "und"]
    return main[0].language if main else "en"


def make_plan(source: Source, cfg: Config, options: Options = Options()) -> Plan:
    notes: list[str] = []
    warnings: list[str] = []
    hdr = source.video.hdr
    vo = vo_language(source, options)
    languages = [vo] if vo == cfg.native else [vo, cfg.native]

    # Audio: the VO and the native language, main tracks only (no commentary, no audio description).
    main_audio = [a for a in source.audio if a.main]
    audio: list[AudioChoice] = []
    for lang in languages:
        pool = native_pool(main_audio, cfg, "audio", warnings) if lang == cfg.native else \
            [a for a in main_audio if a.language == lang]
        choice = pick_audio(pool, "VO" if lang == vo else lang, cfg)
        if choice is None:
            warnings.append(f"no {lang} audio track")
            continue
        if choice.track.atmos and choice.action == "convert":
            warnings.append(f"{choice.track.describe()}: Atmos is lost (free encoders can't write E-AC-3 JOC)")
        audio.append(choice)
    if not audio and source.audio:
        audio.append(pick_audio(list(source.audio), "first", cfg))
        warnings.append("no VO or native audio found: keeping the best audio track")
    audio.sort(key=lambda a: a.track.index)

    # Subtitles: full + forced, VO then native, main tracks only (no commentary: it can have more events than the film).
    main_subtitles = [s for s in source.subtitles if s.main]
    subtitles: list[SubtitleChoice] = []
    for lang in languages:
        pool = native_pool(main_subtitles, cfg, "subtitles", warnings) if lang == cfg.native else \
            [s for s in main_subtitles if s.language == lang]
        found = pick_subtitles(pool, "VO" if lang == vo else lang, cfg)
        if found and not any(s.role.endswith("forced") for s in found):
            notes.append(f"no forced {lang} subtitles on the disc")
        subtitles += found
    subtitles.sort(key=lambda s: s.track.index)

    # Black bars.
    crop: Crop | None = None
    if isinstance(options.crop, tuple):
        crop = options.crop
        notes.append(f"crop {crop} (given)")
    elif options.crop == "auto" and source.crop:
        if source.crop.verdict == "crop":
            crop = source.crop.crop
            notes.append(f"black bars: crop {crop}")
        else:
            notes.append(f"black bars: {source.crop.verdict}" + (f", {source.crop.detail}" if source.crop.detail else ""))
    if crop and any(n % 2 for n in crop):
        raise ValueError(f"crop values must be even: {crop}")

    # Dolby Vision.
    dv = options.dv
    if dv == "auto":
        if hdr.dv_profile is None:
            dv = "none"
        elif hdr.dv_profile == 7:
            dv = "8.1"
            el = hdr.dv_el
            notes.append(f"Dolby Vision profile 7{f' ({el})' if el else ''} -> 8.1: the enhancement layer is dropped" +
                         (", nothing is lost (MEL)" if el == "MEL" else
                          ", a little detail is lost (FEL); most Plex clients can't play profile 7 anyway"
                          if el == "FEL" else ""))
        else:
            dv = "copy"
            if hdr.dv_profile == 5:
                warnings.append("Dolby Vision profile 5 has no HDR10 base layer: players without DV show wrong colours")
            elif hdr.dv_profile != 8:
                warnings.append(f"unusual Dolby Vision profile {hdr.dv_profile}: copied as is")

    # HDR10 static metadata, always explicit (NVEncC's "copy" is broken).
    master_display = max_cll = None
    if hdr.transfer == "PQ":
        if hdr.is_hdr10 and hdr.primaries in PRIMARIES:
            master_display = (f"{PRIMARIES[hdr.primaries]}"
                              f"L({round(hdr.max_nits * 10000)},{round((hdr.min_nits or 0) * 10000)})")
        else:
            warnings.append(f"HDR10 mastering display unknown ({hdr.primaries}): not written")
        if hdr.max_cll:
            max_cll = f"{hdr.max_cll},{hdr.max_fall or 0}"

    # Bitrate.
    needed = source.complexity.kbps if source.complexity else None
    choice = choose(cfg, source.video.duration_s, sum(a.kbps for a in audio), needed,
                    options.size_gib, options.bitrate)

    name = safe_name(options.name or name_from_file(source.path))
    if options.test:
        output = cfg.work_dir / f"test-{re.sub(r'[^A-Za-z0-9]+', '_', name)}-{choice.kbps}.mkv"
        temp = output
    else:
        output = cfg.work_dir / f"{name}.mkv"
        temp = cfg.work_dir / f"{name}.encoding.mkv"

    plan = Plan(source=source, name=name, output=output, temp=temp, audio=audio, subtitles=subtitles,
                chapters=source.chapters > 0, crop=crop, dv=dv, hdr10plus=hdr.hdr10plus,
                master_display=master_display, max_cll=max_cll, bitrate=choice,
                test=options.test, test_frames=cfg.test_frames if options.test else 0,
                notes=notes, warnings=warnings)
    if not options.test and plan.size > cfg.size_max_gib * GIB * 1.02 and not (options.size_gib or options.bitrate):
        warnings.append(f"the audio alone makes the file bigger than {cfg.size_max_gib:g} GiB")
    return plan
