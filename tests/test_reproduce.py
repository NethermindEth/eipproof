import copy
import json
import os

import pytest

from eipproof import history, render, reproduce

FIXTURE = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "reproduce-geth.json")))
GROUP = {"eip": "8141", "test": "test_invalid_tx_fields", "count": 2}


def command(meta=None, release=FIXTURE["release"], results=None, group=GROUP):
    return reproduce.command(meta if meta is not None else FIXTURE["run_metadata"], release, results or FIXTURE["results"], group)


def test_command_is_the_one_a_real_hive_run_checked():
    assert command() == FIXTURE["verified_command"]


def test_command_keeps_the_recorded_simulator_client_and_test_limit():
    text = command()
    assert "--sim=ethereum/eels/consume-engine --client=go-ethereum --client.checktimelimit=300s" in text
    assert "fork_(AmsterdamToBogotaAtTime15k|Bogota)" in text
    assert "--sim.buildarg=tag=hegota-devnet-v1.0.0" in text and text.endswith("--sim.parallelism=1")
    assert "--sim.parallelism=8" not in text and "--results-root" not in text


def test_first_failure_group_comes_from_the_failed_cases():
    assert render.failure_groups(FIXTURE["results"]) == [GROUP]


@pytest.mark.parametrize("release, tag", [("tests-hegota-devnet@v1.0.0", "hegota-devnet-v1.0.0"), ("tests@v5.1.0", "v5.1.0"),
                                          ("tests-bogota-devnet@v2.0.0", "bogota-devnet-v2.0.0"), ("other@v1", None), ("tests-x", None), (None, None)])
def test_image_tag_follows_the_release_tag(release, tag):
    assert reproduce.image_tag(release) == tag


def test_flags_are_read_in_both_forms():
    pairs = reproduce.flag_pairs(["./hive", "--sim", "a/b", "--client=geth", "--docker.buildoutput", "--sim.limit", ".*x"])
    assert pairs == [("--sim", "a/b"), ("--client", "geth"), ("--docker.buildoutput", ""), ("--sim.limit", ".*x")]


def strip(key):
    meta = copy.deepcopy(FIXTURE["run_metadata"])
    meta.pop(key)
    return meta


@pytest.mark.parametrize("meta", [strip("hiveCommand"), strip("clientConfig"), {**FIXTURE["run_metadata"], "hiveCommand": []},
                                  {**FIXTURE["run_metadata"], "clientConfig": {"content": "clients: []"}},
                                  {**FIXTURE["run_metadata"], "clientConfig": {"content": {"clients": []}}}])
def test_no_command_without_recorded_values(meta):
    assert command(meta) is None


def test_no_command_without_a_release_tag_or_a_failed_case():
    assert command(release="other@v1") is None
    assert command(group={"eip": "1", "test": "test_none", "count": 1}) is None


def test_recorded_limit_absent_matches_every_case_of_the_test():
    meta = copy.deepcopy(FIXTURE["run_metadata"])
    meta["hiveCommand"] = [a for a in meta["hiveCommand"] if not a.startswith("--sim.limit=")]
    assert "::test_invalid_tx_fields\\[.*'" in command(meta)


def run_snap(meta):
    run = {"file": "f.json", "release": FIXTURE["release"], "results": FIXTURE["results"], "image": "i"}
    if meta:
        run["run_metadata"] = meta
    row = {"simulator": "eels/consume-engine", "release": FIXTURE["release"], "start": "s", "end": "e", "ntests": 17, "fails": 2, "file": "f.json", "url": "u"}
    return {"simulator_runs": {"go-ethereum": [row]}, "runs": {"go-ethereum": run}}


def test_client_api_and_page_carry_the_command_with_what_was_checked():
    snap = run_snap(FIXTURE["run_metadata"])
    entry = render.client_runs("go-ethereum", snap)["runs"][0]
    assert entry["reproduce"] == {"command": FIXTURE["verified_command"], "group": GROUP, "checked": {"client": "go-ethereum", "date": "2026-12-29"}}
    html = render.reproduce_html("go-ethereum", snap)
    assert "Built from the values recorded in the hive run; this site does not execute it." in html
    assert "--sim.buildarg=tag=hegota-devnet-v1.0.0" in html


def test_no_command_on_page_or_api_without_recorded_metadata():
    snap = run_snap(None)
    assert "reproduce" not in render.client_runs("go-ethereum", snap)["runs"][0]
    assert render.reproduce_html("go-ethereum", snap) == ""


def test_recorded_run_metadata_does_not_change_the_archive_key():
    snap = {"runs": {"go-ethereum": {"file": "f.json", "fails": 2}}, "eips": {}, "taken_at": "t"}
    with_meta = copy.deepcopy(snap)
    with_meta["runs"]["go-ethereum"]["run_metadata"] = FIXTURE["run_metadata"]
    assert history.archive_key(with_meta) == history.archive_key(snap)
    changed = copy.deepcopy(snap)
    changed["runs"]["go-ethereum"]["fails"] = 3
    assert history.archive_key(changed) != history.archive_key(snap)
