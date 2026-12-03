from pathlib import Path

import pytest

from mkvlight import crop
from mkvlight.crop import measure, verdict
from mkvlight.model import Bars, Video

W, H = 384, 216      # a small frame: the logic doesn't depend on the size


def frame(top: int = 0, bottom: int = 0, left: int = 0, right: int = 0, picture: int = 120,
          dark_rows: int = 0) -> bytes:
    """Luma plane: black (16) bars around a grey picture; `dark_rows` black rows inside the picture's top."""
    rows = []
    for r in range(H):
        if r < top or r >= H - bottom:
            rows.append(bytes([16]) * W)
        elif r < top + dark_rows:
            rows.append(bytes([18]) * W)
        else:
            rows.append(bytes([16]) * left + bytes([picture]) * (W - left - right) + bytes([16]) * right)
    return b"".join(rows)


def test_measure_letterbox():
    assert measure(frame(top=20, bottom=20), W, H) == Bars(20, 20, 0, 0)


def test_measure_pillarbox_and_full_frame():
    assert measure(frame(left=48, right=48), W, H) == Bars(0, 0, 48, 48)
    assert measure(frame(), W, H) == Bars(0, 0, 0, 0)


def test_measure_black_frame():
    assert measure(frame(picture=16), W, H).black


def s(bars: Bars, ts: str = "00:10:00") -> tuple[str, Bars]:
    return ts, bars


def test_uniform_bars_are_cropped_to_even_values():
    r = verdict([s(Bars(139, 139, 0, 0)), s(Bars(139, 140, 0, 0)), s(Bars(139, 139, 2, 2))])
    assert (r.verdict, r.crop) == ("crop", (0, 138, 0, 138))


def test_dark_scene_can_only_make_bars_look_bigger():
    r = verdict([s(Bars(42, 42, 0, 0)), s(Bars(300, 42, 119, 562)), s(Bars(42, 42, 0, 0))])
    assert r.crop == (0, 42, 0, 42)


def test_variable_aspect_ratio_is_not_cropped():
    r = verdict([s(Bars(0, 0, 0, 0)), s(Bars(276, 276, 0, 0)), s(Bars(276, 276, 0, 0)), s(Bars(0, 0, 0, 0))])
    assert r.verdict == "variable" and r.crop is None
    assert "variable aspect ratio" in r.detail


def test_full_frame_and_noise():
    assert verdict([s(Bars(0, 0, 0, 0)), s(Bars(4, 4, 0, 0)), s(Bars(0, 2, 6, 0))]).verdict == "none"


def test_black_frames_are_ignored_and_too_few_is_unsure():
    black = Bars(-1, -1, -1, -1)
    r = verdict([s(black), s(Bars(42, 42, 0, 0)), s(black), s(Bars(42, 42, 0, 0))])
    assert r.verdict == "unsure" and r.crop is None
    assert verdict([]).verdict == "unsure"


def test_detect_with_a_fake_decoder(monkeypatch):
    video = Video(W, H, 24.0, 24000, 1000.0)
    frames = iter([frame(20, 20), frame(picture=16), frame(20, 20, dark_rows=30), frame(20, 20)])

    def fake_decode(src, start, v, tmp):
        return next(frames)

    monkeypatch.setattr(crop, "decode_luma", fake_decode)
    r = crop.detect(Path("/src.mkv"), video, samples=4)
    assert (r.verdict, r.crop) == ("crop", (0, 20, 0, 20))
    assert [ts for ts, _ in r.samples] == ["00:02:05", "00:06:15", "00:10:25", "00:14:35"]


def test_decode_luma_reads_the_first_frame(monkeypatch, tmp_path):
    video = Video(W, H, 24.0, 24000, 1000.0)

    def fake_run(cmd):
        Path(cmd[cmd.index("-o") + 1]).write_bytes(frame(10, 10) + frame())

    monkeypatch.setattr(crop, "run", fake_run)
    assert measure(crop.decode_luma(Path("/s"), "00:01:00", video, tmp_path), W, H) == Bars(10, 10, 0, 0)

    monkeypatch.setattr(crop, "run", lambda cmd: Path(cmd[cmd.index("-o") + 1]).write_bytes(b"short"))
    with pytest.raises(crop.ToolError):
        crop.decode_luma(Path("/s"), "00:01:00", video, tmp_path)
