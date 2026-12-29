from pathlib import Path

import pytest

from mkvlight.cli import describe_plan
from mkvlight.model import Complexity, CropResult, Hdr, Sample
from mkvlight.plan import Options, make_plan, name_from_file, safe_name
from tests.conftest import DV8, HDR10, audio, source, sub


def args_after(cmd: list[str], flag: str) -> list[str]:
    return [cmd[i + 1] for i, a in enumerate(cmd) if a == flag]


# ---- the real case ----------------------------------------------------------------

def test_phm_plan_matches_the_hand_made_encode(phm, cfg):
    plan = make_plan(phm, cfg, Options(bitrate=8000))
    cmd = plan.nvencc_args()
    assert args_after(cmd, "--audio-copy") == ["4"]
    assert args_after(cmd, "--audio-codec") == ["2?eac3"]
    assert args_after(cmd, "--audio-bitrate") == ["2?768"]
    assert "--audio-stream" not in cmd
    assert args_after(cmd, "--sub-copy") == ["1,2,7"]
    assert args_after(cmd, "--dolby-vision-profile") == ["8.1"]
    assert args_after(cmd, "--master-display") == ["G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)"
                                                   "L(10000000,1)"]
    assert args_after(cmd, "--max-cll") == ["1445,475"]
    assert args_after(cmd, "--dhdr10-info") == ["copy"]
    assert args_after(cmd, "--vbr") == ["8000"] and args_after(cmd, "--max-bitrate") == ["30000"]
    assert "--chapter-copy" in cmd and "--crop" not in cmd and "--seek" not in cmd
    assert plan.name == "Project Hail Mary (2026)"
    assert plan.output == cfg.work_dir / "Project Hail Mary (2026).mkv"
    assert plan.temp == cfg.work_dir / "Project Hail Mary (2026).encoding.mkv"
    assert cmd[cmd.index("-o") + 1] == str(plan.temp)
    assert "no forced en subtitles on the disc" in plan.notes
    assert plan.warnings == []


def test_phm_size_estimate(phm, cfg):
    plan = make_plan(phm, cfg, Options(bitrate=8200))
    assert plan.audio_kbps == 768 + 768
    # the real encode: 8.2 Mb/s, 10.9 GiB
    assert plan.size / 1024**3 == pytest.approx(10.9, abs=0.3)


# ---- audio ------------------------------------------------------------------------

def test_eac3_atmos_copied_before_truehd(cfg):
    plan = make_plan(source(audio(1, "MLP FBA", channels=8, commercial="Dolby TrueHD with Dolby Atmos"),
                            audio(2, "E-AC-3", commercial="Dolby Digital Plus with Dolby Atmos"),
                            audio(3, "E-AC-3", "fr", "FR", channels=8)), cfg)
    assert [(a.track.index, a.action) for a in plan.audio] == [(2, "copy"), (3, "copy")]


def test_truehd_only_is_converted_with_downmix_and_atmos_warning(cfg):
    plan = make_plan(source(audio(1, "MLP FBA", channels=8, commercial="Dolby TrueHD with Dolby Atmos")), cfg)
    a = plan.audio[0]
    assert (a.action, a.downmix, a.kbps) == ("convert", True, 768)
    cmd = plan.nvencc_args()
    assert args_after(cmd, "--audio-stream") == ["1?5.1"]
    assert any("Atmos is lost" in w for w in plan.warnings)
    assert any("no fr audio" in w for w in plan.warnings)


def test_lossless_preferred_to_lossy_dolby(cfg):
    plan = make_plan(source(audio(1, "AC-3", "fr", "FR"), audio(2, "DTS", "fr", "FR",
                                                               commercial="DTS-HD Master Audio"),
                            audio(3, "E-AC-3")), cfg, Options(vo="en"))
    assert [(a.track.index, a.action) for a in plan.audio] == [(2, "convert"), (3, "copy")]


def test_vff_preferred_and_vfq_only_used_with_a_warning(cfg):
    plan = make_plan(source(audio(1), audio(2, "AC-3", "fr", "CA"), audio(3, "AC-3", "fr", name="VFF")), cfg)
    assert [a.track.index for a in plan.audio] == [1, 3]
    plan = make_plan(source(audio(1), audio(2, "AC-3", "fr", name="VFQ")), cfg)
    assert [a.track.index for a in plan.audio] == [1, 2]
    assert any("Québec" in w for w in plan.warnings)


def test_commentary_and_audio_description_skipped(cfg):
    plan = make_plan(source(audio(1, "AC-3", commentary=True), audio(2, "AC-3", name="Commentary"),
                            audio(3, "AC-3", channels=2), audio(4, "E-AC-3", "fr", "FR", name="AD"),
                            audio(5, "AC-3", "fr", "FR", description=True), audio(6, "AC-3", "fr", "FR")), cfg)
    assert [a.track.index for a in plan.audio] == [3, 6]


def test_stereo_conversion_bitrate(cfg):
    plan = make_plan(source(audio(1, "FLAC", channels=2)), cfg)
    assert plan.audio[0].kbps == 224


def test_vo_from_first_main_audio_and_override(cfg):
    s = source(audio(1, "E-AC-3", "ja"), audio(2, "E-AC-3", "en"), audio(3, "E-AC-3", "fr", "FR"))
    assert [a.role for a in make_plan(s, cfg).audio] == ["VO", "fr"]
    assert [a.track.index for a in make_plan(s, cfg).audio] == [1, 3]
    assert [a.track.index for a in make_plan(s, cfg, Options(vo="en")).audio] == [2, 3]


def test_french_film_keeps_one_french_track(cfg):
    plan = make_plan(source(audio(1, "AC-3", "fr", "FR"), audio(2, "AC-3", "en"),
                            sub(1, "fr", "FR", 2000), sub(2, "fr", "FR", 30, forced=True), sub(3, "en")), cfg)
    assert [(a.track.index, a.role) for a in plan.audio] == [(1, "VO")]
    assert [(s.track.index, s.role) for s in plan.subtitles] == [(1, "VO"), (2, "VO forced")]


def test_no_wanted_audio_keeps_the_best(cfg):
    plan = make_plan(source(audio(1, "AC-3", "de"), audio(2, "DTS", "de", channels=8)), cfg, Options(vo="it"))
    assert [a.track.index for a in plan.audio] == [1]
    assert any("keeping the best" in w for w in plan.warnings)


# ---- subtitles ------------------------------------------------------------------------

def test_forced_detected_from_events_without_flag(cfg):
    plan = make_plan(source(audio(1), sub(1, "fr", "FR", 1500), sub(2, "fr", "FR", 40), sub(3, "en", events=1700)),
                     cfg)
    assert [(s.track.index, s.role) for s in plan.subtitles] == [(1, "fr"), (2, "fr forced"), (3, "VO")]


def test_pgs_preferred_to_srt_and_sdh_avoided(cfg):
    plan = make_plan(source(audio(1), sub(1, "en", events=3500, name="SDH"), sub(2, "en", events=3000),
                            sub(3, "en", events=3100, codec="SRT"), sub(4, "fr", "FR", 2900, codec="SRT")), cfg)
    assert [s.track.index for s in plan.subtitles] == [2, 4]


def test_vfq_subtitles_dropped(cfg):
    plan = make_plan(source(audio(1), sub(1, "fr", "CA"), sub(2, "fr", "CA", 100, forced=True), sub(3, "fr", "FR"),
                            sub(4, "fr", "FR", 90, forced=True)), cfg)
    assert [s.track.index for s in plan.subtitles] == [3, 4]


@pytest.mark.parametrize("commentary", [{"name": "[EN] : [PGS] [Commentary]"}, {"commentary": True}],
                         ids=["name", "flag"])
def test_commentary_subtitles_skipped_even_with_more_events(cfg, commentary):
    plan = make_plan(source(audio(1), sub(1, events=5112, **commentary), sub(2, events=4368, name="[FULL]")), cfg)
    assert [(s.track.index, s.role) for s in plan.subtitles] == [(2, "VO")]
    assert any(line.startswith("dropped 1: subtitles 1 (") for line in describe_plan(plan))


def test_commentary_subtitles_do_not_skew_forced_detection(cfg):
    # 900 events: under a quarter of the commentary's, but not of the full track's
    plan = make_plan(source(audio(1), sub(1, events=5000, commentary=True), sub(2, events=1000), sub(3, events=900)),
                     cfg)
    assert [(s.track.index, s.role) for s in plan.subtitles] == [(2, "VO")]


def test_language_with_only_commentary_subtitles_gets_none(cfg):
    plan = make_plan(source(audio(1), audio(2, "AC-3", "fr", "FR"), sub(1), sub(2, "fr", "FR", name="Commentaire"),
                            sub(3, "fr", "FR", 40, forced=True, commentary=True)), cfg)
    assert [(s.track.index, s.role) for s in plan.subtitles] == [(1, "VO")]


# ---- video ------------------------------------------------------------------------------

def test_dv_profile_8_copied_and_crop_resets_l5(cfg):
    s = source(audio(1), crop=CropResult("crop", (0, 42, 0, 42)))
    plan = make_plan(s, cfg)
    cmd = plan.nvencc_args()
    assert args_after(cmd, "--dolby-vision-profile") == ["copy"]
    assert args_after(cmd, "--crop") == ["0,42,0,42"]
    assert args_after(cmd, "--dolby-vision-rpu-prm") == ["crop=true"]
    assert plan.width_height == (3840, 2076)
    assert args_after(cmd, "--master-display") == ["G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)"
                                                   "L(40000000,50)"]


@pytest.mark.parametrize("verdict", ["variable", "none", "unsure"])
def test_no_crop_unless_detected(cfg, verdict):
    plan = make_plan(source(audio(1), crop=CropResult(verdict, None, (), "why")), cfg)
    assert plan.crop is None and "--crop" not in plan.nvencc_args()
    assert any(verdict in n for n in plan.notes)


def test_crop_given_or_disabled(cfg):
    s = source(audio(1), crop=CropResult("crop", (0, 42, 0, 42)))
    assert make_plan(s, cfg, Options(crop="none")).crop is None
    assert make_plan(s, cfg, Options(crop=(0, 140, 0, 140))).crop == (0, 140, 0, 140)
    with pytest.raises(ValueError):
        make_plan(s, cfg, Options(crop=(0, 41, 0, 41)))


def test_hdr10_only_and_sdr(cfg):
    cmd = make_plan(source(audio(1), hdr=HDR10), cfg).nvencc_args()
    assert "--dolby-vision-profile" not in cmd and "--dhdr10-info" not in cmd and "--master-display" in cmd
    cmd = make_plan(source(audio(1), hdr=Hdr(transfer="BT.709")), cfg).nvencc_args()
    assert "--master-display" not in cmd and "--max-cll" not in cmd


def test_dv_forced_off_and_profile_5_warning(cfg):
    assert "--dolby-vision-profile" not in make_plan(source(audio(1)), cfg, Options(dv="none")).nvencc_args()
    plan = make_plan(source(audio(1), hdr=Hdr(transfer="PQ", dv_profile=5)), cfg)
    assert plan.dv == "copy"
    assert any("profile 5" in w for w in plan.warnings)
    assert any("mastering display unknown" in w for w in plan.warnings)


def test_dv_7_note_says_what_is_lost(cfg):
    for el, words in (("MEL", "nothing is lost"), ("FEL", "a little detail is lost")):
        plan = make_plan(source(audio(1), hdr=Hdr(transfer="PQ", dv_profile=7, dv_el=el)), cfg)
        assert any(words in n for n in plan.notes)


# ---- bitrate, names, test ------------------------------------------------------------------

def test_bitrate_from_samples(cfg):
    s = source(audio(1), complexity=Complexity(21, (Sample("00:10:00", 9000), Sample("00:20:00", 11000))))
    assert make_plan(s, cfg).bitrate.kbps == 7900          # 10000 x 0.79


def test_test_encode(cfg):
    plan = make_plan(source(audio(1)), cfg, Options(test="00:35:00", bitrate=8000))
    cmd = plan.nvencc_args()
    assert plan.output == plan.temp == cfg.work_dir / "test-Movie_Name_2026_-8000.mkv"
    assert args_after(cmd, "--seek") == ["00:35:00"] and args_after(cmd, "--frames") == ["2880"]


def test_name_option(cfg):
    assert make_plan(source(audio(1)), cfg, Options(name="Michael (2026)")).output.name == "Michael (2026).mkv"


@pytest.mark.parametrize("file, name", [
    ("Michael.2026.MULTi.VFF.2160p.UHD.BluRay.REMUX.mkv", "Michael (2026)"),
    ("Blade.Runner.2049.2017.2160p.mkv", "Blade Runner 2049 (2017)"),
    ("1917.2019.MULTi.2160p.mkv", "1917 (2019)"),
    ("Some Movie (1999) [2160p].mkv", "Some Movie (1999)"),
    ("no_year_here.mkv", "no year here"),
])
def test_name_from_file(file, name):
    assert name_from_file(Path(file)) == name


def test_safe_name():
    assert safe_name("../../etc/passwd") == "-..-etc-passwd"
    assert safe_name("Mission: Impossible") == "Mission- Impossible"
    assert safe_name(" . ") == "encode"


def test_audio_alone_too_big_warning(cfg):
    plan = make_plan(source(audio(1, "E-AC-3", bitrate=100_000_000), minutes=120), cfg)
    assert any("audio alone" in w for w in plan.warnings)


def test_default_hdr_fixture_is_dv8():
    assert DV8.dv_profile == 8
