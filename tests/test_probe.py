from pathlib import Path

import pytest

from mkvlight.model import split_language, spread
from mkvlight.probe import number, parse, parse_dv_summary, parse_hdr
from mkvlight.tools import ToolError
from tests.conftest import load


def test_phm_video_and_hdr(phm):
    v = phm.video
    assert (v.width, v.height, v.frames) == (3840, 2160, 225177)
    assert v.fps == pytest.approx(23.976)
    assert v.duration_s == pytest.approx(9391.758)
    h = v.hdr
    assert (h.transfer, h.primaries, h.min_nits, h.max_nits) == ("PQ", "Display P3", 0.0001, 1000)
    assert (h.max_cll, h.max_fall) == (1445, 475)
    assert h.dv_profile == 7 and h.hdr10plus and h.is_hdr10


def test_phm_audio_numbered_like_nvencc(phm):
    got = [(a.index, a.id, a.format, a.language, a.region, a.channels) for a in phm.audio]
    assert got == [(1, 1, "MLP FBA", "en", "", 8), (2, 2, "DTS", "fr", "FR", 6),
                   (3, 3, "AC-3", "fr", "CA", 6), (4, 4, "E-AC-3", "en", "US", 6)]
    assert phm.audio[0].atmos and phm.audio[0].lossless
    assert phm.audio[1].lossless          # DTS-HD MA: "DTS" format, lossless commercial name
    assert phm.audio[2].quebec
    assert phm.audio[3].atmos and not phm.audio[3].lossless
    assert phm.audio[3].bitrate == 768000


def test_phm_subtitles(phm):
    got = [(s.index, s.codec, s.language, s.region, s.events, s.forced_flag) for s in phm.subtitles]
    assert got[:2] == [(1, "PGS", "fr", "FR", 3116, False), (2, "PGS", "fr", "FR", 88, True)]
    assert got[4] == (5, "SRT", "fr", "FR", 1601, False)
    assert got[6] == (7, "PGS", "en", "US", 3370, False)
    assert len(got) == 8
    assert phm.chapters == 24
    assert phm.title == "Project Hail Mary"


@pytest.mark.parametrize("fields, expected", [
    ({"HDR_Format": "Dolby Vision / SMPTE ST 2086", "HDR_Format_Profile": "dvhe.08 / "}, 8),
    ({"HDR_Format": "Dolby Vision", "HDR_Format_Profile": "dvhe.05"}, 5),
    ({"HDR_Format": "SMPTE ST 2086"}, None),
    ({"HDR_Format": "Dolby Vision"}, 0),
])
def test_dv_profile(fields, expected):
    assert parse_hdr(fields).dv_profile == expected


def test_hdr_from_luminance_string_and_sdr():
    h = parse_hdr({"transfer_characteristics": "PQ", "MasteringDisplay_ColorPrimaries": "BT.2020",
                   "MasteringDisplay_Luminance": "min: 0.0050 cd/m2, max: 4000 cd/m2", "MaxCLL": "1013 cd/m2"})
    assert (h.min_nits, h.max_nits, h.max_cll, h.max_fall) == (0.005, 4000, 1013, None)
    sdr = parse_hdr({"transfer_characteristics": "BT.709"})
    assert not sdr.is_hdr10 and sdr.dv_profile is None and not sdr.hdr10plus


def test_hdr10plus_from_compatibility():
    assert parse_hdr({"HDR_Format_Compatibility": "HDR10+ Profile B"}).hdr10plus


def test_no_video_track():
    mi = {"media": {"track": [{"@type": "General"}]}}
    with pytest.raises(ToolError):
        parse(Path("x.mkv"), mi, {"tracks": []})


def test_mkvmerge_only_fields_fill_in():
    mi = {"media": {"track": [{"@type": "General", "Duration": "60"},
                              {"@type": "Video", "Width": "1920", "Height": "1080", "StreamOrder": "0"}]}}
    mk = {"tracks": [{"id": 0, "type": "video", "properties": {}},
                     {"id": 1, "type": "audio", "codec": "AAC", "properties": {"language": "fre", "audio_channels": 2,
                                                                              "flag_commentary": True}},
                     {"id": 2, "type": "subtitles", "codec": "SubRip/SRT",
                      "properties": {"language": "eng", "num_index_entries": 40, "forced_track": True}}]}
    s = parse(Path("x.mkv"), mi, mk)
    a, t = s.audio[0], s.subtitles[0]
    assert (a.format, a.language, a.channels, a.main) == ("AAC", "fr", 2, False)
    assert (t.codec, t.language, t.events, t.forced_flag) == ("SRT", "en", 40, True)
    assert s.video.frames == round(60 * 23.976) and s.chapters == 0


def test_subtitle_commentary_from_flag_or_name():
    mi = {"media": {"track": [{"@type": "General"}, {"@type": "Video", "Width": "1920", "Height": "1080"}]}}
    mk = {"tracks": [{"id": i, "type": "subtitles", "codec": "HDMV PGS", "properties": p} for i, p in enumerate([
        {"flag_commentary": True}, {"track_name": "[EN] : [PGS] [Commentary]"}, {"track_name": "[EN] : [PGS] [FULL]"},
        {"flag_commentary": False}])]}
    got = [(t.commentary, t.main) for t in parse(Path("x.mkv"), mi, mk).subtitles]
    assert got == [(True, False), (False, False), (False, True), (False, True)]


def test_parse_dv_summary():
    assert parse_dv_summary("Summary:\n  Frames: 2000\n  Profile: 7 (MEL)\n  DM version: 1") == "MEL"
    assert parse_dv_summary("  Profile: 7 (FEL)") == "FEL"
    assert parse_dv_summary("  Profile: 8") is None


def test_helpers():
    assert number("1445 cd/m2", int) == 1445 and number(None) is None and number("n/a") is None
    assert split_language("fr-CA") == ("fr", "CA")
    assert split_language(None, "fre") == ("fr", "")
    assert split_language("und", "eng") == ("en", "")
    assert spread(800, 4) == ["00:01:40", "00:05:00", "00:08:20", "00:11:40"]
    assert spread(1000, 2, 0.1, 0.9) == ["00:05:00", "00:11:40"]


def test_fixture_is_real_mediainfo():
    assert load("phm-mediainfo.json")["media"]["track"][0]["@type"] == "General"
