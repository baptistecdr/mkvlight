from dataclasses import replace

import pytest

from mkvlight import apply as apply_mod
from mkvlight.apply import apply, check
from mkvlight.model import Hdr
from mkvlight.plan import Options, make_plan
from mkvlight.tools import ToolError
from tests.conftest import audio, source, sub


def good_output(plan):
    """What a correct encode of `plan` reads like."""
    s = plan.source
    w, h = plan.width_height
    hdr = Hdr(transfer="PQ", primaries=s.video.hdr.primaries, min_nits=s.video.hdr.min_nits,
              max_nits=s.video.hdr.max_nits, max_cll=s.video.hdr.max_cll, max_fall=s.video.hdr.max_fall,
              dv_profile=8 if plan.dv != "none" else None, hdr10plus=plan.hdr10plus)
    return replace(s, path=plan.temp, video=replace(s.video, width=w, height=h, hdr=hdr),
                   audio=tuple(a.track for a in plan.audio), subtitles=tuple(x.track for x in plan.subtitles))


@pytest.fixture
def plan(cfg):
    return make_plan(source(audio(1), audio(2, "AC-3", "fr", "FR"), sub(1), sub(2, "fr", "FR"),
                            sub(3, "fr", "FR", 50, forced=True)), cfg, Options(bitrate=8000))


def test_check_passes(plan):
    assert check(plan, good_output(plan)) == []


def test_phm_check_passes(phm, cfg):
    p = make_plan(phm, cfg, Options(bitrate=8000))
    assert check(p, good_output(p)) == []


@pytest.mark.parametrize("change, words", [
    (lambda o: replace(o.video.hdr, primaries="R: x=0.000000 y=0.000000"), "primaries"),
    (lambda o: replace(o.video.hdr, max_cll=None), "MaxCLL"),
    (lambda o: replace(o.video.hdr, dv_profile=7), "profile is 7"),
    (lambda o: replace(o.video.hdr, dv_profile=None), "profile is None"),
    (lambda o: replace(o.video.hdr, hdr10plus=False), "HDR10+"),
])
def test_check_catches_hdr_problems(plan, change, words):
    out = good_output(plan)
    out = replace(out, video=replace(out.video, hdr=change(out)))
    assert any(words in p for p in check(plan, out))


def test_check_catches_track_frame_size_and_chapter_problems(plan):
    out = good_output(plan)
    problems = check(plan, replace(out, audio=out.audio[:1], subtitles=(), chapters=0,
                                   video=replace(out.video, frames=out.video.frames - 100, height=2076)))
    assert len(problems) == 5


def test_test_encodes_skip_frame_and_chapter_checks(cfg):
    p = make_plan(source(audio(1)), cfg, Options(bitrate=8000, test="00:35:00"))
    out = good_output(p)
    assert check(p, replace(out, chapters=0, video=replace(out.video, frames=2880))) == []


class FakeTools:
    """Stands in for nvencc, mediainfo/mkvmerge (probe.read) and mkvpropre."""

    def __init__(self, monkeypatch, plan, output=None, nvencc_code=0):
        self.calls = []
        self.plan = plan

        def run_live(cmd):
            self.calls.append(cmd)
            if cmd[0] == "nvencc":
                plan.temp.parent.mkdir(parents=True, exist_ok=True)
                plan.temp.write_bytes(b"encoded")
                return nvencc_code
            return 0

        monkeypatch.setattr(apply_mod, "run_live", run_live)
        monkeypatch.setattr(apply_mod.probe, "read", lambda path: output or good_output(plan))
        monkeypatch.setattr(apply_mod.shutil, "which", lambda name: "/usr/local/bin/" + name)


def test_apply_encodes_renames_and_runs_mkvpropre(monkeypatch, plan, tmp_path):
    tools = FakeTools(monkeypatch, plan)
    out = apply(plan, library=tmp_path)
    assert out == plan.output and out.read_bytes() == b"encoded" and not plan.temp.exists()
    assert tools.calls[0][0] == "nvencc"
    assert tools.calls[1] == ["mkvpropre", "--library", str(tmp_path), str(plan.output)]


def test_apply_keeps_a_bad_encode_and_skips_mkvpropre(monkeypatch, plan):
    out = good_output(plan)
    tools = FakeTools(monkeypatch, plan, output=replace(out, audio=()))
    with pytest.raises(ToolError, match="doesn't match the plan"):
        apply(plan)
    assert plan.temp.exists() and not plan.output.exists()
    assert [c[0] for c in tools.calls] == ["nvencc"]


def test_apply_nvencc_failure_removes_the_temp_file(monkeypatch, plan):
    FakeTools(monkeypatch, plan, nvencc_code=139)
    with pytest.raises(ToolError, match="exit 139"):
        apply(plan)
    assert not plan.temp.exists()


def test_apply_never_overwrites(monkeypatch, plan):
    tools = FakeTools(monkeypatch, plan)
    plan.output.parent.mkdir(parents=True)
    plan.output.write_bytes(b"old")
    with pytest.raises(ToolError, match="already exists"):
        apply(plan)
    assert plan.output.read_bytes() == b"old" and tools.calls == []


def test_apply_test_encode_stays_put(monkeypatch, cfg):
    p = make_plan(source(audio(1)), cfg, Options(bitrate=8000, test="00:35:00"))
    out = good_output(p)
    tools = FakeTools(monkeypatch, p, output=replace(out, video=replace(out.video, frames=2880)))
    assert apply(p) == p.output and p.output.exists()
    assert len(tools.calls) == 1


def test_apply_without_mkvpropre(monkeypatch, plan):
    tools = FakeTools(monkeypatch, plan)
    apply(plan, run_mkvpropre=False)
    assert len(tools.calls) == 1 and plan.output.exists()
