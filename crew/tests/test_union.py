"""crew.union on a small copy of the repo layout: what it may publish, and that a failed run changes nothing."""
from __future__ import annotations

import hashlib
import json
import os

import pytest

from crew import union
from crew.config import ROOT

from .fakes import FIXTURE, ScriptedReferee, offline_config

GAME = json.loads((ROOT / FIXTURE).read_text())["functions"]
A, B, C = [f["id"] for f in GAME if f["scope"] == "game"][:3]


class LabReferee(ScriptedReferee):
    kind = "lab"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A union of A and B whose own runs are gone (a fresh clone), plus one exported run that has only A."""
    cfg = offline_config(tmp_path / "runs")
    monkeypatch.setattr(union, "ROOT", tmp_path)
    monkeypatch.setattr(union, "OUT", tmp_path / "crew" / "exports" / "union")
    monkeypatch.setattr(union, "Config", lambda: cfg)
    put(union.OUT, A, "published")
    put(union.OUT, B, "published")
    rows = [{"fn": fn, "size": 20, "split": "train", "from": "runs/r01",
             "sha1": hashlib.sha1((union.OUT / "recovered" / f"{fn}.c").read_bytes()).hexdigest()} for fn in (A, B)]
    (union.OUT / "UNION.json").write_text(json.dumps({"v": 1, "functions": 2, "rows": rows}))
    put(tmp_path / "crew" / "exports" / "r02", A, "newer")
    return tmp_path


def put(run_dir, fn, tag, mtime=None):
    (run_dir / "recovered").mkdir(parents=True, exist_ok=True)
    p = run_dir / "recovered" / f"{fn}.c"
    p.write_text(f"/* header */\n\nint {fn}(void) {{ return 1; }} // {tag}\n")
    if mtime:
        os.utime(p, (mtime, mtime))
    return f"int {fn}(void) {{ return 1; }} // {tag}\n"


def publish(monkeypatch, referee, *argv) -> int:
    monkeypatch.setattr(union, "make_referee", lambda url: referee)
    return union.main(list(argv))


def snapshot() -> dict:
    return {str(p.relative_to(union.OUT.parent)): p.read_text() for p in union.OUT.parent.rglob("*") if p.is_file()}


def doc() -> dict:
    return json.loads((union.OUT / "UNION.json").read_text())


def test_fresh_clone_keeps_functions_whose_runs_are_missing(repo, monkeypatch):
    assert publish(monkeypatch, LabReferee(default="MATCH")) == 0
    rows = {r["fn"]: r for r in doc()["rows"]}
    assert set(rows) == {A, B} and doc()["reverified_by_referee"] is True
    assert rows[A]["from"] == "crew/exports/r02"  # a run's own source comes before the published copy
    assert rows[B]["from"] == "runs/r01"  # provenance survives
    assert "newer" in (union.OUT / "recovered" / f"{A}.c").read_text()
    assert not list(union.OUT.parent.glob(".union-*"))


def test_referee_dying_halfway_leaves_the_published_union_alone(repo, monkeypatch):
    class Dies(LabReferee):
        def check(self, fn, src):
            if self.checks:
                raise union.RefereeError("gone")
            return super().check(fn, src)

    before = snapshot()
    with pytest.raises(union.RefereeError):
        publish(monkeypatch, Dies(default="MATCH"))
    assert snapshot() == before


def test_failed_swap_restores_the_published_union(repo, monkeypatch):
    before, real = snapshot(), union.Path.rename

    def rename(self, target):
        if self.name == "new":
            raise OSError("disk full")
        return real(self, target)

    monkeypatch.setattr(union.Path, "rename", rename)
    with pytest.raises(OSError):
        publish(monkeypatch, LabReferee(default="MATCH"))
    assert snapshot() == before


def test_losing_a_published_function_needs_a_flag(repo, monkeypatch, capsys):
    before = snapshot()

    class NoB(LabReferee):
        def check(self, fn, src):
            self.default = "PARTIAL" if fn == B else "MATCH"
            return super().check(fn, src)

    assert publish(monkeypatch, NoB()) == 1
    assert B in capsys.readouterr().err and snapshot() == before
    assert publish(monkeypatch, NoB(), "--allow-shrink") == 0
    assert [r["fn"] for r in doc()["rows"]] == [A]
    assert [(r["fn"], r["status"]) for r in doc()["rejected_on_reverify"]] == [(B, "PARTIAL")]


def test_unreachable_referee_needs_a_flag(repo, monkeypatch):
    class Down(ScriptedReferee):
        @property
        def kind(self):
            raise union.RefereeError("unreachable")

    before = snapshot()
    assert publish(monkeypatch, Down()) == 1
    assert snapshot() == before
    assert publish(monkeypatch, Down(), "--allow-unverified") == 0
    assert doc()["reverified_by_referee"] is False and doc()["functions"] == 2


@pytest.mark.parametrize("argv", [(), ("--allow-unverified", "--allow-shrink")])
def test_mock_referee_is_always_refused(repo, monkeypatch, argv):
    before = snapshot()
    assert publish(monkeypatch, ScriptedReferee(default="MATCH"), *argv) == 1
    assert snapshot() == before


def test_an_older_source_that_matches_beats_a_newer_one_that_does_not(repo, monkeypatch):
    old = put(repo / "runs" / "r03", C, "old", mtime=1000)
    new = put(repo / "runs" / "r04", C, "new", mtime=2000)
    ref = LabReferee(default="MATCH", by_src={new: "PARTIAL", old: "MATCH"})
    assert publish(monkeypatch, ref) == 0
    assert {r["fn"]: r["from"] for r in doc()["rows"]}[C] == "runs/r03"
    assert doc()["rejected_on_reverify"] == []


def test_runs_marked_as_fixture_are_not_sources(repo, monkeypatch):
    put(repo / "runs" / "r05", C, "mock run")
    (repo / "runs" / "r05" / "metrics.json").write_text(json.dumps({"fixture": True}))
    assert publish(monkeypatch, LabReferee(default="MATCH")) == 0
    assert C not in {r["fn"] for r in doc()["rows"]}
