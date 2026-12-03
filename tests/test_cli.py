import argparse
import shlex
import sys
from pathlib import Path

import pytest

from mkvlight import cli
from mkvlight.cli import crop_value, detach_command, main, timestamp
from tests.conftest import audio, source, sub


def test_crop_value():
    assert crop_value("auto") == "auto" and crop_value("none") == "none"
    assert crop_value("0,42,0,42") == (0, 42, 0, 42)
    for bad in ("42", "0,42,0", "a,b,c,d", "-1,0,0,0"):
        with pytest.raises(argparse.ArgumentTypeError):
            crop_value(bad)


def test_timestamp():
    assert timestamp("00:35:00") == "00:35:00" and timestamp("1:05:00") == "1:05:00"
    with pytest.raises(argparse.ArgumentTypeError):
        timestamp("35:00")


def test_detach_command(tmp_path):
    session, log, cmd = detach_command(["--detach", "--size-max", "9", "/m/My Film.mkv"], tmp_path, now=0)
    assert session.startswith("mkvlight-") and log == tmp_path / f"{session}.log"
    assert cmd[:5] == ["tmux", "new-session", "-d", "-s", session]
    assert cmd[5:7] == ["sh", "-c"]
    inner = shlex.split(cmd[7])
    assert inner[:3] == [sys.executable, "-m", "mkvlight"]
    assert "--detach" not in inner
    assert inner[3:7] == ["--size-max", "9", "/m/My Film.mkv", "2>&1"]
    assert inner[-3:] == ["tee", "-a", str(log)]


@pytest.fixture
def fake_probe(monkeypatch):
    calls = []

    def probe(path, cfg, detect_crop=True, sample=True, forced_crop=None):
        calls.append(dict(path=path, cfg=cfg, detect_crop=detect_crop, sample=sample, forced_crop=forced_crop))
        return source(audio(1), audio(2, "AC-3", "fr", "FR"), sub(1), path=str(path))

    monkeypatch.setattr(cli, "missing_tools", lambda: [])
    monkeypatch.setattr(cli, "probe", probe)
    return calls


def test_dry_run_prints_the_plan(fake_probe, caplog, tmp_path):
    caplog.set_level("INFO")
    assert main(["--dry-run", "--bitrate", "9000", "--work-dir", str(tmp_path), "Movie.2026.mkv"]) == 0
    assert fake_probe[0]["sample"] is False and fake_probe[0]["detect_crop"] is True
    text = caplog.text
    assert "9000 kb/s" in text and "$ nvencc" in text and "Movie (2026).mkv" in text
    assert not any(tmp_path.iterdir())


def test_options_reach_probe(fake_probe, tmp_path):
    main(["--dry-run", "--crop", "0,20,0,20", "--quality", "19", "--samples", "4", "--size-min", "6",
          "--work-dir", str(tmp_path), "a.mkv"])
    call = fake_probe[0]
    assert call["detect_crop"] is False and call["sample"] is True and call["forced_crop"] == (0, 20, 0, 20)
    assert (call["cfg"].quality_qp, call["cfg"].samples, call["cfg"].size_min_gib) == (19, 4, 6)
    assert call["path"].is_absolute()


def test_failures_are_counted(monkeypatch, caplog):
    monkeypatch.setattr(cli, "missing_tools", lambda: [])

    def probe(path, *a, **kw):
        raise cli.ToolError("no GPU")

    monkeypatch.setattr(cli, "probe", probe)
    assert main(["--dry-run", "a.mkv", "b.mkv"]) == 1
    assert "FAILED no GPU" in caplog.text and "2 failed" in caplog.text


def test_missing_tools_and_bad_arguments(monkeypatch, caplog):
    monkeypatch.setattr(cli, "missing_tools", lambda: ["nvencc"])
    assert main(["a.mkv"]) == 2
    assert "nvencc" in caplog.text
    monkeypatch.setattr(cli, "missing_tools", lambda: [])
    assert main(["--size-min", "11", "a.mkv"]) == 2
    assert main(["--library", "/does/not/exist", "a.mkv"]) == 2


def test_apply_called_unless_dry_run(fake_probe, monkeypatch, tmp_path):
    applied = []
    monkeypatch.setattr(cli, "apply", lambda plan, library, run_mkvpropre: applied.append(
        (plan.test, library, run_mkvpropre)) or plan.output)
    assert main(["--bitrate", "8000", "--work-dir", str(tmp_path), "--test", "a.mkv"]) == 0
    assert main(["--bitrate", "8000", "--work-dir", str(tmp_path), "--library", str(tmp_path), "a.mkv"]) == 0
    assert applied == [("00:35:00", None, False), (None, tmp_path, True)]


def test_detach_starts_tmux(fake_probe, monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/tmux")
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, check: started.append(cmd))
    assert main(["--detach", "--work-dir", str(tmp_path), "a.mkv"]) == 0
    assert started[0][0] == "tmux" and fake_probe == []


def test_version(capsys):
    with pytest.raises(SystemExit):
        main(["--version"])
    assert capsys.readouterr().out.startswith("mkvlight ")


def test_module_entry_point():
    assert (Path(cli.__file__).parent / "__main__.py").exists()
