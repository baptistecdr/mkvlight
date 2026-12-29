<h3 align="center">mkvlight</h3>
<p align="center">
    mkvlight re-encodes your UHD Blu-ray remuxes into light 4K releases on an NVIDIA GPU: HEVC 10-bit at the bitrate
    each film needs, Dolby Vision, HDR10+ and HDR10 kept, French and VO audio and subtitles, ready for Plex.
    <br>
    <a href="https://github.com/baptistecdr/mkvlight/issues/new">Report bug</a>
    ·
    <a href="https://github.com/baptistecdr/mkvlight/issues/new">Request feature</a>
</p>

<div align="center">

![GitHub Tag](https://img.shields.io/github/v/tag/baptistecdr/mkvlight?label=Latest%20version)

</div>

## Quick start

mkvlight runs on the machine with the GPU (Linux, NVIDIA driver). It needs [NVEncC](https://github.com/rigaya/NVEnc),
[dovi_tool](https://github.com/quietvoid/dovi_tool), [MediaInfo](https://mediaarea.net/en/MediaInfo),
[MKVToolNix](https://mkvtoolnix.download/), [mkvpropre](https://github.com/baptistecdr/mkvpropre) for the final
clean-up, and tmux for `--detach`.

```bash
# mkvlight (Python 3.11+, no dependencies)
uv tool install git+ssh://git@github.com/baptistecdr/mkvlight    # or: pipx install git+ssh://…
```

Always start with a dry run: it probes the file (tracks, HDR metadata, black bars, and a few short sample encodes to
measure how many bits the film needs) and prints the plan and the exact `nvencc` command, without encoding:

```bash
mkvlight --dry-run "/data/downloads/Project.Hail.Mary.2026.MULTi.2160p.UHD.BLURAY.REMUX.mkv"
```

Then run it for real, detached so it survives the SSH session (a 4K film takes about 1h30 on a T1000):

```bash
mkvlight --detach --library /data/library "/data/downloads/Project.Hail.Mary.2026.MULTi.2160p.UHD.BLURAY.REMUX.mkv"
```

The source is never changed or deleted.

*mkvlight*: a light 4K release, like the "4KLight" encodes of release groups, made from your own remuxes.

## Result

| | |
|---|---|
| **Video** | HEVC Main 10, 2-pass VBR at the bitrate the film needs, within 7–10 GiB; black bars cropped when they are the same everywhere |
| **Dolby Vision** | profile 8.1 (profile 7 converted, its enhancement layer dropped; profile 8 copied); offsets reset after a crop |
| **HDR10+** | dynamic metadata copied |
| **HDR10** | mastering display and MaxCLL / MaxFALL copied (written explicitly) |
| **Audio VO** | E-AC-3 Atmos copied when the disc has it; otherwise the best track converted to E-AC-3 768 kb/s 5.1 |
| **Audio French (VFF)** | same rules; Québec French (VFQ) only when there is nothing else |
| **Subtitles** | PGS (image) subtitles: full and forced, VO and French |
| **Chapters** | copied |

Then [mkvpropre](https://github.com/baptistecdr/mkvpropre) names, orders and flags the tracks, sets the French title,
and with `--library` moves the file into your Plex / Jellyfin library.

A film in French (VO = French) only keeps French tracks. Everything else (TrueHD tracks next to an E-AC-3 copy, VFQ,
commentaries, audio description, SRT duplicates of PGS subtitles, other languages) is dropped; the dry run lists it.

## How the bitrate is chosen

A fixed bitrate is either too much or too little: a clean, recent film looks perfect at 6 Mb/s, while a grainy one
loses its grain at 8. mkvlight measures it:

1. **Samples**: 8 clips of 10 seconds, spread between 5 % and 90 % of the film (logos and credits left out), are
   encoded at a constant QP (`--quality`, default 21) with the same encoder settings, black bars already cropped.
2. **What the film needs**: the samples' average bitrate × 0.79. Constant QP wastes bits that 2-pass VBR with
   lookahead and adaptive quantization doesn't: on Project Hail Mary, QP 24 samples averaged 10.9 Mb/s, while the full
   VBR encode at 8 Mb/s averaged QP 24.3. At that bitrate, every film gets about the same quality.
3. **Kept in the size range**: the bitrate is raised to make at least `--size-min` GiB (default 7) and capped to make at
   most `--size-max` GiB (default 10), audio included. A capped film gets a warning: its quality will be lower.
4. **Peak**: `--max-bitrate` is 3× the average, at least 30 Mb/s.

Project Hail Mary (2026), shot on film and very grainy, 2h36, probed in 80 seconds on a T1000:

```
samples at QP 21: 00:16:08 10.2, 00:32:46 22.7, 00:49:24 24.8, 01:06:02 26.7, 01:22:40 31.8, 01:39:17 35.7,
                  01:55:55 11.4, 02:12:33 12.1 Mb/s -> average 21.9 Mb/s (constant QP; VBR needs less)
video   HEVC 10-bit 3840x2160, 7600 kb/s (peak 30000): the film needs ~17315 kb/s for QP 21; capped at the 10 GiB maximum
```

QP 21 is where the grain of Michael (2026) was kept; at QP 24 (Project Hail Mary at 8 Mb/s) it was visibly smoothed.
Lower `--quality` keeps more grain and makes bigger files. `--size 8` or `--bitrate 9000` skip the samples.

The samples need the GPU: they fail while another encode is running (the T1000 has no memory left for a second 4K
decoder), and mkvlight says so.

## Usage

```bash
# Look first: probe and plan, no encode
mkvlight --dry-run Movie.2026.2160p.REMUX.mkv

# Encode in the background, then mkvpropre moves it into the library
mkvlight --detach --library /data/library Movie.2026.2160p.REMUX.mkv

# Several films, one after the other, in one tmux session
mkvlight --detach --library /data/library /data/downloads/*.REMUX.mkv

# 2-minute test at 35:00, to compare with the source before the full encode
mkvlight --test --test-start 00:35:00 Movie.2026.2160p.REMUX.mkv

# A bigger file for a very grainy film
mkvlight --size-max 14 Movie.2026.2160p.REMUX.mkv
mkvlight --quality 19 --size-max 16 Movie.2026.2160p.REMUX.mkv

# Exactly 8 GiB, or exactly 11.5 Mb/s (no samples)
mkvlight --size 8 Movie.2026.2160p.REMUX.mkv
mkvlight --bitrate 11500 Movie.2026.2160p.REMUX.mkv

# Keep the black bars / give them by hand (left,top,right,bottom)
mkvlight --crop none Movie.mkv
mkvlight --crop 0,42,0,42 Movie.mkv
```

`--detach` starts a tmux session and logs to `--work-dir`:

```
started in tmux session mkvlight-20261203-071500
  follow: tail -f /home/me/encodes/mkvlight-20261203-071500.log
  attach: tmux attach -t mkvlight-20261203-071500
```

### Options

| Option | Default | Description |
|---|---|---|
| `-V`, `--version` | | Print the installed version and exit |
| `--dry-run` | | Probe and print the plan, encode nothing |
| `--detach` | | Run in a detached tmux session (survives logout), logging to `--work-dir` |
| `--test` | | Encode only 2 minutes to `test-*.mkv` in `--work-dir`, no mkvpropre |
| `--test-start HH:MM:SS` | `00:35:00` | Where `--test` starts |
| `-q`, `--quiet` | | Only print warnings and errors |
| **Bitrate** | | |
| `--size-min GIB` | `7` | Smallest file size |
| `--size-max GIB` | `10` | Largest file size |
| `--quality QP` | `21` | QP the samples are encoded at: lower keeps more grain |
| `--samples N` | `8` | Number of 10-second samples |
| `--size GIB` | | Aim for this size instead (no samples) |
| `--bitrate KBPS` | | Video bitrate in kb/s (no samples) |
| **Video** | | |
| `--crop auto\|none\|L,T,R,B` | `auto` | Black bars: detected, kept, or given in pixels (even numbers) |
| `--dv auto\|copy\|8.1\|none` | `auto` | Dolby Vision: profile 7 → 8.1, 8 copied; or forced |
| **Tracks and output** | | |
| `--original LANG` | first audio track | VO language |
| `--name "Title (Year)"` | from the file name | Output file name |
| `--work-dir DIR` | `~/encodes` | Where encodes are written (put it on a disk with room: ~10 GiB per film) |
| `--library DIR` | | Passed to mkvpropre: move the result into `DIR/movies` |
| `--no-mkvpropre` | | Leave the encode in `--work-dir` as is |

### Exit codes

| Code | Meaning |
|---|---|
| `0` | All files encoded (or planned, with `--dry-run`) |
| `1` | Some files failed (see the summary) |
| `2` | A tool is missing, or bad arguments |

## How it works

### Probe

- **Tracks and HDR** from `mediainfo --Output=JSON` and `mkvmerge -J`: codecs, channels, Atmos, languages and
  regions (`fr-FR` / `fr-CA`), subtitle event counts, Dolby Vision profile, HDR10+ and HDR10 metadata. For Dolby
  Vision profile 7, `dovi_tool` tells whether the enhancement layer is MEL (nothing lost by dropping it) or FEL.
- **Black bars**: one frame is decoded at 8 points of the film with NVEncC (no ffmpeg needed) and its black rows and
  columns are measured. Dark scenes can only make bars look bigger, so the smallest bars seen are cropped: a crop never
  cuts picture. When some samples are full frame and others letterboxed (IMAX scenes), the aspect ratio is variable
  and nothing is cropped: Dolby Vision keeps its per-scene offsets.
- **Samples**: see [How the bitrate is chosen](#how-the-bitrate-is-chosen).

### Plan

Pure logic, no I/O: which tracks, which options, which bitrate, the expected size, and the `nvencc` command.

- **Audio**, for the VO and French: the best main track (no commentary, no audio description), ranked E-AC-3 Atmos
  (copied: free encoders can't write Atmos), then lossless (TrueHD, DTS-HD MA, FLAC, PCM: converted to E-AC-3 768 kb/s,
  7.1 downmixed to 5.1), then Dolby (AC-3, E-AC-3: copied), then the rest (converted).
- **Subtitles**, for the VO and French: main tracks only (commentaries, by flag or by name, are ignored, even when a
  language has nothing else); image subtitles (PGS) rather than text duplicates; the full track (not SDH when there is
  another) and the forced one. Forced tracks are often not flagged: a track with fewer than a quarter of the events of
  the fullest one is forced. Blu-rays of English films rarely have English forced subtitles; the plan says so.
- **HDR10**: `--master-display copy` is broken in NVEncC 9.43 (primaries come out as 0), so the mastering display is
  always written explicitly from the source's values.

### Apply

1. `nvencc` writes `<name>.encoding.mkv` in `--work-dir` (ideally a fast disk other than the source's).
2. The result is checked against the plan: picture size, frame count, HDR10 primaries and MaxCLL, Dolby Vision
   profile 8, HDR10+, number of audio and subtitle tracks, chapters. A failed check leaves the file where it is and
   stops there.
3. It is renamed to `<name>.mkv` (never over an existing file), then `mkvpropre [--library DIR]` cleans it up and
   moves it.

## Development

```bash
git clone git@github.com:baptistecdr/mkvlight.git && cd mkvlight
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
```

The tests need no GPU and no tools: the probe is tested on the real `mediainfo` and `mkvmerge` output of a remux
(`tests/fixtures`), and the encoders are replaced by fakes.

```
mkvlight/
  config.py   defaults: sizes, quality, languages, HDR primaries
  model.py    Source, Video, AudioTrack, SubtitleTrack… (what a remux contains)
  tools.py    running the external tools
  crop.py     black bar detection
  bitrate.py  sample encodes, and the bitrate <-> size arithmetic
  probe.py    file -> Source
  plan.py     Source -> Plan (pure logic, no I/O)
  apply.py    Plan -> encode, checks, mkvpropre
  cli.py      command line
tests/        pytest suite
```

To release, bump `__version__` in `mkvlight/__init__.py`, then push a matching tag (`git tag -a v0.2.0 && git push
origin v0.2.0`): the release workflow tests, builds and publishes the GitHub release.

## Thanks to

- [NVEncC](https://github.com/rigaya/NVEnc) by rigaya
- [dovi_tool](https://github.com/quietvoid/dovi_tool) by quietvoid
- [MediaInfo](https://mediaarea.net/en/MediaInfo)
- [MKVToolNix](https://mkvtoolnix.download/)
