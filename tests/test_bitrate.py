from pathlib import Path

import pytest

from mkvlight import bitrate
from mkvlight.bitrate import choose, sample_cmd, size_bytes, video_kbps_for
from mkvlight.config import GIB, Config
from mkvlight.model import Video
from mkvlight.tools import ToolError

TWO_HOURS = 7200.0


def test_size_and_bitrate_are_inverse():
    kbps = video_kbps_for(8 * GIB, 1536, TWO_HOURS)
    assert size_bytes(kbps, 1536, TWO_HOURS) == pytest.approx(8 * GIB, rel=1e-6)


def test_michael_numbers():
    # Michael (2026): 8.2 Mb/s video + 768 + 1024 kb/s audio over 2h07 -> 8.73 GiB
    assert size_bytes(8200, 1792, 7620) / GIB == pytest.approx(8.9, abs=0.2)


@pytest.mark.parametrize("needed, expected_words", [
    (3000, "raised to the 7 GiB minimum"),
    (20000, "capped at the 10 GiB maximum"),
    (7000, "what the film needs"),
])
def test_choose_keeps_the_size_range(needed, expected_words):
    cfg = Config(calibration=1.0)
    c = choose(cfg, TWO_HOURS, 1536, needed)
    assert expected_words in c.reason
    size = size_bytes(c.kbps, 1536, TWO_HOURS) / GIB
    assert 6.95 <= size <= 10.05
    if "needs" in c.reason and "raised" not in c.reason and "capped" not in c.reason:
        assert c.kbps == 7000


def test_choose_rounds_and_sets_the_peak():
    cfg = Config(calibration=1.0)
    assert choose(cfg, TWO_HOURS, 1536, 7049).kbps == 7000
    assert choose(cfg, TWO_HOURS, 1536, kbps=8000).max_kbps == 30000
    assert choose(cfg, TWO_HOURS, 1536, kbps=12000).max_kbps == 36000


def test_choose_given_size_and_no_samples():
    cfg = Config()
    c = choose(cfg, TWO_HOURS, 1536, size_gib=7)
    assert size_bytes(c.kbps, 1536, TWO_HOURS) / GIB == pytest.approx(7, abs=0.05)
    assert "middle" in choose(cfg, TWO_HOURS, 1536).reason


def test_calibration():
    cfg = Config(calibration=0.9, size_max_gib=100)
    assert choose(cfg, TWO_HOURS, 0, 10000).kbps == 9000


def test_default_calibration_matches_project_hail_mary():
    # QP 24 samples: 10.9 Mb/s; the real VBR encode at 8000 kb/s averaged QP 24.3
    cfg = Config(quality_qp=24, size_max_gib=100)
    assert choose(cfg, 9391.8, 1536, 10900 * 0.93).kbps == pytest.approx(8000, abs=100)


def test_sample_cmd():
    cmd = sample_cmd(Path("/src.mkv"), "00:10:00", 240, 21, (0, 42, 0, 42), Path("/tmp/s.hevc"))
    assert cmd[:3] == ["nvencc", "--avhw", "-i"]
    assert cmd[cmd.index("--cqp") + 1] == "21" and cmd[cmd.index("--crop") + 1] == "0,42,0,42"
    assert cmd[-2:] == ["-o", "/tmp/s.hevc"]
    assert "--crop" not in sample_cmd(Path("/s"), "00:00:01", 240, 21, None, Path("/o"))


def test_measure_with_a_fake_encoder(monkeypatch):
    video = Video(3840, 2160, 24.0, 24 * 1000, 1000.0)
    calls = []

    def fake_run(cmd):
        calls.append(cmd)
        out = Path(cmd[-1])
        if len(calls) == 2:
            raise ToolError("cuvid: out of memory")
        out.write_bytes(b"x" * 1_250_000)        # 10 Mb over 10 s = 1000 kb/s

    monkeypatch.setattr(bitrate, "run", fake_run)
    c = bitrate.measure(Path("/src.mkv"), video, None, Config(samples=4))
    assert len(calls) == 4 and len(c.samples) == 3
    assert c.kbps == pytest.approx(1000)
    assert [s.start for s in c.samples][0] == "00:02:36"      # credits and logos left out


def test_measure_fails_when_no_sample_works(monkeypatch):
    def fake_run(cmd):
        raise ToolError("busy")
    monkeypatch.setattr(bitrate, "run", fake_run)
    with pytest.raises(ToolError, match="GPU"):
        bitrate.measure(Path("/src.mkv"), Video(3840, 2160, 24.0, 24000, 1000.0), None, Config())
