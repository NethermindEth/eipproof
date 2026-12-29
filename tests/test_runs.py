import json
import os
from datetime import datetime, timezone

from eipproof import build, cli, config, render, runstate

SNAP = os.path.join(cli.ROOT, "snapshots", "2026-11-03.json")
NOW = datetime(2026, 12, 29, tzinfo=timezone.utc)
RELEASE = "tests-hegota-devnet@v1.0.0"
NOTES = ("This is the first test release targeting **`hegota-devnet-1`**.\n"
         "Tracked in the **[test release tracker (#4191)](https://github.com/ethereum/execution-specs/issues/4191)**.")


def row(name, client, start, ntests=100, fails=0, **extra):
    return {"name": name, "clients": [f"{client}_default"], "start": start, "end": start, "ntests": ntests, "fails": fails,
            "fileName": f"{client}-{name[-3:]}-{start}.json", "simLog": f"{client}-{start}.log", **extra}


def test_simulator_runs_keep_the_newest_run_of_each_simulator(monkeypatch):
    monkeypatch.setattr(build, "run_release", lambda sim_log: RELEASE)
    listing = [row("eels/consume-engine", "reth", "2026-12-27", fails=1), row("eels/consume-engine", "reth", "2026-12-28", fails=7),
               row("eels/consume-rlp", "reth", "2026-12-28", ntests=0), row("eels/consume-engine", "erigon", "2026-12-28"),
               row("other/sim", "besu", "2026-12-28")]
    runs = build.simulator_runs(listing)
    assert [(r["simulator"], r["fails"], r["ntests"]) for r in runs["reth"]] == [("eels/consume-engine", 7, 100), ("eels/consume-rlp", 0, 0)]
    assert runs["reth"][0]["release"] == RELEASE and "suitename=eels%2Fconsume-engine" in runs["reth"][0]["url"]
    assert runs["besu"] == [] and "erigon" not in runs


def fake_meta_git(monkeypatch, texts):
    calls = []

    def git(repo, *args):
        calls.append(args)
        if args[0] == "log":
            return "".join(f"{c}\t2026-12-0{c[1]}T00:00:00Z\tUpdate EIP-8081: move {c}\n\n:100644 100644 {'0' * 40} {c}{'b' * 38} M\tEIPS/eip-8081.md\n"
                           for c in texts)
        return texts[args[-1][:2]] if args[0] == "cat-file" else ""
    monkeypatch.setattr(build.sources, "git", git)
    return calls


def test_stage_commit_is_the_newest_meta_commit_that_moved_the_eip(monkeypatch):
    texts = {"c3": "## Scheduled\n- EIP-1\n- EIP-2\n", "c2": "## Scheduled\n- EIP-1\n## Considered\n- EIP-2\n", "c1": "## Considered\n- EIP-1\n- EIP-2\n- EIP-3\n"}
    calls = fake_meta_git(monkeypatch, texts)
    found = build.stage_history("repo", NOW)[0]
    assert {eip: c["commit"] for eip, c in found.items()} == {"1": "c2", "2": "c3", "3": "c2"}
    assert found["2"]["url"] == f"{config.GITHUB}/{config.EIPS_REPO}/commit/c3"
    assert found["2"]["subject"] == "Update EIP-8081: move c3"
    assert [a for a in calls if "fetch" in a] == [calls[1]] and calls[1][-3:] == tuple(f"{c}{'b' * 38}" for c in ("c1", "c2", "c3"))


def test_stage_commit_skips_meta_versions_without_stages(monkeypatch):
    texts = {"c4": "## Scheduled\n- EIP-1\n- EIP-2\n", "c3": "Broken heading\n- EIP-1\n- EIP-2\n",
             "c2": "## Scheduled\n- EIP-1\n## Considered\n- EIP-2\n", "c1": "## Considered\n- EIP-1\n- EIP-2\n"}
    fake_meta_git(monkeypatch, texts)
    assert {eip: c["commit"] for eip, c in build.stage_history("repo", NOW)[0].items()} == {"1": "c2", "2": "c4"}


def test_release_notes_link_only_confirmed_pages(monkeypatch):
    monkeypatch.setattr(build.sources, "gh_api", lambda path: {"body": NOTES})
    monkeypatch.setattr(build.sources, "http_get", lambda url, timeout=0: b"ok")
    assert build.release_notes(RELEASE) == {"devnet": "hegota-devnet-1", "devnet_url": "https://notes.ethereum.org/@ethpandaops/hegota-devnet-1",
                                            "tracker_url": "https://github.com/ethereum/execution-specs/issues/4191"}

    def missing(url, timeout=0):
        raise OSError("404")
    monkeypatch.setattr(build.sources, "http_get", missing)
    assert build.release_notes(RELEASE) == {"devnet": "hegota-devnet-1", "devnet_url": None, "tracker_url": None}
    monkeypatch.setattr(build.sources, "gh_api", lambda path: {"body": "no devnet named"})
    assert build.release_notes(RELEASE) == {"devnet": None, "devnet_url": None, "tracker_url": None}


def test_failure_groups_count_tests_by_eip_and_function():
    results = {"tests/bogota/eip8565_vouch/test_a.py::test_reset[fork_Bogota-x]": False,
               "tests/bogota/eip8565_vouch/test_a.py::test_reset[fork_Bogota-y]": False,
               "tests/cancun/eip4844_blobs/test_b.py::test_blob[fork_Bogota]": False,
               "tests/frontier/test_c.py::test_plain": False,
               "tests/bogota/eip8565_vouch/test_a.py::test_ok[fork_Bogota]": True}
    assert render.failure_groups(results) == [{"eip": "8565", "test": "test_reset", "count": 2},
                                              {"eip": None, "test": "test_plain", "count": 1},
                                              {"eip": "4844", "test": "test_blob", "count": 1}]


def test_client_doc_lists_runs_of_each_simulator_with_groups_for_the_matrix_run(tmp_path):
    snap = build.load_snapshot(SNAP)
    matrix = snap["runs"]["reth"]
    snap["simulator_runs"] = {c: [] for c in config.CLIENTS}
    snap["simulator_runs"]["reth"] = [
        {"simulator": "eels/consume-engine", "start": matrix["start"], "end": matrix["end"], "ntests": matrix["ntests"], "fails": matrix["fails"],
         "timeout": False, "release": matrix["release"], "file": matrix["file"], "url": matrix["url"]},
        {"simulator": "eels/consume-rlp", "start": "2026-11-03T01:00:00Z", "end": "", "ntests": 50, "fails": 0,
         "timeout": False, "release": matrix["release"], "file": "rlp.json", "url": "https://hive/rlp"}]
    cli.write_site(snap, str(tmp_path))
    doc = json.loads((tmp_path / "api" / "client" / "reth.json").read_text())
    engine, rlp = doc["runs"]
    assert doc["simulators"] == config.SIMULATORS
    assert engine["complete"] and engine["image"] == matrix["image"]
    assert sum(g["count"] for g in engine["failure_groups"]) == sum(1 for passed in matrix["results"].values() if not passed)
    assert not rlp["complete"] and "failure_groups" not in rlp
    assert json.loads((tmp_path / "api" / "client" / "besu.json").read_text())["runs"] == []


def test_client_doc_without_simulator_runs_has_no_runs_field(tmp_path):
    cli.write_site(build.load_snapshot(SNAP), str(tmp_path))
    doc = json.loads((tmp_path / "api" / "client" / "reth.json").read_text())
    assert "runs" not in doc and "simulators" not in doc


def test_content_key_ignores_release_notes_and_stage_commits():
    snap = build.load_snapshot(SNAP)
    eip = next(iter(snap["eips"]))
    probed = {**snap, "release_notes": {"devnet": "hegota-devnet-1", "devnet_url": None, "tracker_url": None},
              "eips": {**snap["eips"], eip: {**snap["eips"][eip], "stage_commit": {"commit": "c1"}}}}
    assert build.content_key(probed) == build.content_key({**snap, "release_notes": None})
    assert probed["eips"][eip]["stage_commit"] == {"commit": "c1"} and "release_notes" in probed
    moved = {**snap, "eips": {**snap["eips"], eip: {**snap["eips"][eip], "stage": ["Declined"]}}}
    assert build.content_key(moved) != build.content_key(snap)


def test_content_key_ignores_release_publish_dates():
    snap = build.load_snapshot(SNAP)
    rel = {"tag": RELEASE, "commit": "c1", "date": "2026-12-01T00:00:00Z", "url": build.release_url(RELEASE)}
    dated = {**snap, "release_published": "2026-12-02T00:00:00Z", "releases": [{**rel, "published": "2026-12-02T00:00:00Z"}]}
    nulled = {**snap, "release_published": None, "releases": [{**rel, "published": None}]}
    bare = {k: v for k, v in snap.items() if k not in ("release_published", "releases")}
    assert build.content_key(dated) == build.content_key(nulled) == build.content_key({**bare, "releases": [rel]})
    assert "releases" not in build.content_key(bare)
    assert dated["releases"][0]["published"] == "2026-12-02T00:00:00Z" and "release_published" in dated
    tagged = {**dated, "releases": dated["releases"] + [{**rel, "tag": "tests-hegota-devnet@v1.0.1", "published": None}]}
    assert build.content_key(tagged) != build.content_key(dated)

def test_stage_history_publishes_all_moves_in_one_read(monkeypatch):
    before = """### EIPs Scheduled for Inclusion
* [EIP-7805](./eip-7805.md): Fork-choice enforced Inclusion Lists (FOCIL)
### Considered for Inclusion
* [EIP-8015](./eip-8015.md): Remove `deposit` and `eth1data` fields
### Proposed for Inclusion
* [EIP-8365](./eip-8365.md): BLS withdrawal credential retirement
"""
    after = """### EIPs Scheduled for Inclusion
* [EIP-8015](./eip-8015.md): Remove `deposit` and `eth1data` fields
* [EIP-8365](./eip-8365.md): Disallow new 0x00 validators
* [EIP-8483](./eip-8483.md): Post-Quantum Material Registration
### Declined for Inclusion
* [EIP-7805](./eip-7805.md): Fork-choice enforced Inclusion Lists (FOCIL)
"""
    commit = {"commit": "c4f09a4fa8e12556072091e93746f3af99767eff", "date": "2026-12-11T10:12:48Z", "subject": "Update EIP-8081: CL updates post ACDC 193"}
    history = [(commit, build.index.meta_stages(after)), ({"commit": "25b1952395", "date": "2026-10-20T22:17:31Z"}, build.index.meta_stages(before))]
    monkeypatch.setattr(build, "meta_history", lambda repo: history)
    latest, moves = build.stage_history("repo", NOW)
    assert moves[0] == {**commit, "url": build.commit_url(commit["commit"]), "eip": "7805", "from": "Scheduled", "to": "Declined"}
    assert [(m["eip"], m["from"], m["to"]) for m in moves[1:]] == [("8015", "Considered", "Scheduled"), ("8365", "Proposed", "Scheduled"), ("8483", None, "Scheduled")]
    assert latest["7805"]["commit"] == commit["commit"]
    snap = {"runs": {}, "eips": {}, "stage_moves": moves, "taken_at": NOW.isoformat(), "newest_release": RELEASE}
    assert render.eips_doc(snap)["stage_moves"] == moves
    assert build.content_key(snap) == build.content_key({**snap, "stage_moves": None})


def test_stage_removal_and_failed_history_read(monkeypatch):
    calls = fake_meta_git(monkeypatch, {"c2": "## Proposed\n- EIP-2", "c1": "## Proposed\n- EIP-1\n- EIP-2"})
    _, moves = build.stage_history("repo", NOW)
    assert moves[0]["eip"] == "1" and moves[0]["from"] == "Proposed" and moves[0]["to"] is None
    assert sum("fetch" in call for call in calls) == 1
    warnings = []
    fake_meta_git(monkeypatch, {})
    assert build.guarded_extra("stage moves", lambda: build.stage_history("repo", NOW), warnings.append, ({}, None)) == ({}, None)
    assert warnings[0].startswith("::warning title=stage moves::")


def test_a_client_with_no_failures_on_an_older_release_is_not_clean():
    snapshot = "2026-12-29T03:05:12Z"
    run = {"release": "tests-hegota-devnet@v0.1.0", "complete": True, "fails": 0, "ntests": 41628, "end": "2026-12-28T19:18:33Z"}
    assert not runstate.clean(run, RELEASE, snapshot)
    assert runstate.clean({**run, "release": RELEASE}, RELEASE, snapshot)
