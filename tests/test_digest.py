import copy
import json
import os
import re
import shutil
from datetime import datetime, timezone

import pytest

from eipproof import cli, config, digest

API = os.path.join(os.path.dirname(__file__), "golden", "api")
FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"
SNAPSHOT = "2026-11-03T23:25:54Z"
NOW = datetime(2026, 11, 4, 9, 0, tzinfo=timezone.utc)
LIVE = {"fork": "bogota", "source": "live", "snapshot": SNAPSHOT, "newest_release": "tests-bogota-devnet@v2.0.0"}
PROBLEMS = [{"source": "hive", "problem": "results page returned HTTP 502", "url": "https://hive.ethpandaops.io/"},
            {"source": "EELS", "problem": "release list timed out", "url": "https://github.com/ethereum/execution-specs/releases"}]


def golden(name, text):
    path = os.path.join(FIXTURES, name)
    if UPDATE:
        with open(path, "w") as f:
            f.write(text)
    assert text == open(path).read()


def live_api(tmp_path, status=LIVE):
    api = tmp_path / "api"
    shutil.copytree(API, api)
    if status is not None:
        (api / "status.json").write_text(json.dumps(status))
    return api


def edit(path, change):
    doc = json.loads(path.read_text())
    change(doc)
    path.write_text(json.dumps(doc))


def no_test_results(text):
    assert not re.search(r"\d+/\d+ failed|\d+ → \d+ failed|0 failed|\|\d+ (engine|enginex|rlp|wirex)>", text)
    for word in ("*Failed tests*", "Tests behind spec", "Reproduce", "Devnet", "hive images", "New test release", "spec:"):
        assert word not in text


def assert_unavailable(api, now=NOW):
    kind, text, new_state = digest.digest(digest.load(str(api)), None, now)
    assert kind == "unavailable"
    assert new_state is None
    lines = text.splitlines()
    assert len(lines) <= 3
    assert lines[0].startswith("*Hegotá weekly*")
    assert "workflows/pages.yml" in lines[-1]
    no_test_results(text)
    assert "open spec PR" not in text and "Since" not in text and "reset" not in text
    assert not any(ch.isdigit() for ch in lines[-1].replace("eipproof", ""))
    return text


def week_before(state):
    prev = copy.deepcopy(state)
    prev["snapshot"] = "2026-10-27T09:00:00Z"
    prev["stages"]["8141"] = "Considered"
    prev["stages"]["9999"] = "Considered"
    del prev["stages"]["4758"]
    prev["behind"] = {"7906": prev["behind"]["7906"]}
    prev["pending"] = prev["pending"][2:] + ["ethereum/EIPs#1", "ethereum/EIPs#2", "ethereum/EIPs#3"]
    return prev


def test_digest_text_matches_golden():
    golden("digest.golden.txt", digest.render(digest.load(API)))


def test_week_over_week_matches_golden():
    api = digest.load(API)
    golden("digest-week.golden.txt", digest.render(api, week_before(digest.state(api))))


def test_same_input_gives_same_text_and_state():
    a, b = digest.load(API), digest.load(API)
    assert digest.render(a) == digest.render(b)
    assert json.dumps(digest.state(a), sort_keys=True) == json.dumps(digest.state(b), sort_keys=True)


def test_unchanged_week_is_quiet():
    api = digest.load(API)
    prev = digest.state(api)
    prev["snapshot"] = "2026-10-27T23:25:54Z"
    assert digest.render(api, prev).splitlines()[1] == "No changes since 2026-10-27."


def test_heading_names_the_date_of_the_saved_state():
    api = digest.load(API)
    prev = week_before(digest.state(api))
    prev["snapshot"] = "2026-10-13T23:25:54Z"
    assert "*Since 2026-10-13*:" in digest.render(api, prev).splitlines()


def test_reads_the_api_over_a_url():
    assert digest.render(digest.load("file://" + API)) == digest.render(digest.load(API))


def test_status_names_a_snapshot_fallback(tmp_path):
    api = live_api(tmp_path, {**LIVE, "source": "snapshot"})
    text = assert_unavailable(api, datetime(2026, 12, 28, 9, 0, tzinfo=timezone.utc))
    assert "site shows the 2026-11-03 23:25 UTC snapshot, live data failed; data is 54 days old" in text


def test_slack_control_characters_are_escaped():
    assert digest.escape("a<b> & c") == "a&lt;b&gt; &amp; c"


def test_cli_prints_text_and_writes_state(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(digest, "clock", lambda: NOW)
    api = live_api(tmp_path)
    prev = tmp_path / "prev.json"
    prev.write_text(json.dumps(week_before(digest.state(digest.load(API)))))
    out, mode = tmp_path / "state.json", tmp_path / "mode.txt"
    cli.main(["digest", "--api", str(api), "--prev", str(prev), "--state-out", str(out), "--mode-out", str(mode)])
    assert capsys.readouterr().out == open(os.path.join(FIXTURES, "digest-week.golden.txt")).read()
    assert json.loads(out.read_text()) == digest.state(digest.load(API))
    assert mode.read_text() == "normal\n"


def test_cli_ignores_a_missing_prev_file(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(digest, "clock", lambda: NOW)
    cli.main(["digest", "--api", str(live_api(tmp_path)), "--prev", str(tmp_path / "none.json")])
    assert capsys.readouterr().out == open(os.path.join(FIXTURES, "digest.golden.txt")).read()


def test_healthy_api_is_normal_and_unchanged(tmp_path):
    api = digest.load(str(live_api(tmp_path)))
    assert digest.mode(api, NOW) == "normal"
    kind, text, new_state = digest.digest(api, None, NOW)
    assert (kind, new_state) == ("normal", digest.state(api))
    assert text == open(os.path.join(FIXTURES, "digest.golden.txt")).read()


@pytest.mark.parametrize("now, kind", [
    (datetime(2026, 11, 4, 23, 25, 54, tzinfo=timezone.utc), "normal"),
    (datetime(2026, 11, 4, 23, 25, 55, tzinfo=timezone.utc), "unavailable"),
    (datetime(2026, 11, 3, 22, 25, 54, tzinfo=timezone.utc), "normal"),
    (datetime(2026, 11, 3, 22, 25, 53, tzinfo=timezone.utc), "unavailable"),
])
def test_age_boundaries(tmp_path, now, kind):
    assert digest.mode(digest.load(str(live_api(tmp_path))), now) == kind


def test_old_snapshot_is_unavailable(tmp_path):
    text = assert_unavailable(live_api(tmp_path), datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc))
    assert "data is from 2026-11-03 23:25 UTC, 6 days old" in text


def test_source_snapshot_is_unavailable(tmp_path):
    assert "live data failed" in assert_unavailable(live_api(tmp_path, {**LIVE, "source": "snapshot"}))


def test_missing_status_is_unavailable(tmp_path):
    assert "status.json could not be read" in assert_unavailable(live_api(tmp_path, None))


def test_snapshot_mismatch_is_unavailable(tmp_path):
    text = assert_unavailable(live_api(tmp_path, {**LIVE, "snapshot": "2026-11-03T20:00:00Z"}))
    assert "differs from eips.json snapshot" in text


def test_future_snapshot_is_unavailable(tmp_path):
    text = assert_unavailable(live_api(tmp_path), datetime(2026, 11, 3, 20, 0, tzinfo=timezone.utc))
    assert "in the future" in text


def test_empty_newest_release_is_unavailable(tmp_path):
    api = live_api(tmp_path)
    edit(api / "eips.json", lambda d: d.update(newest_release=""))
    assert "no newest test release" in assert_unavailable(api)


@pytest.mark.parametrize("rel", ["eips.json", "changes.json", "status.json"] + [f"client/{c}.json" for c in config.CLIENTS])
def test_each_unreachable_file_is_unavailable(tmp_path, rel):
    api = live_api(tmp_path)
    (api / rel).unlink()
    assert f"{rel} could not be read" in assert_unavailable(api)


def test_unreachable_url_is_unavailable(tmp_path):
    text = assert_unavailable("file://" + str(tmp_path / "nothing"))
    assert "eips.json could not be read" in text


def test_invalid_json_is_unavailable(tmp_path):
    api = live_api(tmp_path)
    (api / "client" / "reth.json").write_text("{not json")
    assert "client/reth.json could not be read (JSONDecodeError" in assert_unavailable(api)


@pytest.mark.parametrize("rel, key", [("eips.json", "snapshot"), ("eips.json", "eips"), ("changes.json", "pending"),
                                      ("status.json", "source"), ("client/besu.json", "cells")])
def test_missing_key_is_unavailable(tmp_path, rel, key):
    api = live_api(tmp_path)
    edit(api / rel, lambda d: d.pop(key))
    assert f"{rel} lacks {key}" in assert_unavailable(api)


def test_cli_unavailable_prints_short_message_and_writes_no_state(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(digest, "clock", lambda: NOW)
    api = live_api(tmp_path, {**LIVE, "source": "snapshot"})
    prev = tmp_path / "prev.json"
    prev.write_text(json.dumps(week_before(digest.state(digest.load(API)))))
    before = prev.read_text()
    out, mode = tmp_path / "state.json", tmp_path / "mode.txt"
    cli.main(["digest", "--api", str(api), "--prev", str(prev), "--state-out", str(out), "--mode-out", str(mode)])
    text = capsys.readouterr().out
    assert len(text.splitlines()) <= 3 and "dropped" not in text
    no_test_results(text)
    assert not out.exists()
    assert prev.read_text() == before
    assert mode.read_text() == "unavailable\n"


def test_partial_names_problems_and_leaves_out_test_results(tmp_path):
    api = digest.load(str(live_api(tmp_path, {**LIVE, "source_problems": PROBLEMS})))
    prev = week_before(digest.state(api))
    kind, text, new_state = digest.digest(api, prev, NOW)
    assert kind == "partial"
    lines = text.splitlines()
    assert lines[0].startswith("*Hegotá weekly*")
    assert lines[1].startswith(":warning:")
    assert lines[2] == "• <https://hive.ethpandaops.io/|hive>: results page returned HTTP 502"
    assert lines[3] == "• <https://github.com/ethereum/execution-specs/releases|EELS>: release list timed out"
    no_test_results(text)
    assert "• Stage Considered → Scheduled: EIP-8141" in lines
    assert lines[-1] == "<https://nethermindeth.github.io/eipproof/|eipproof> · <https://nethermindeth.github.io/eipproof/changes.html|21 open spec PRs>"
    now = digest.state(api)
    assert new_state == {**now, "results": prev["results"], "newest_release": prev["newest_release"], "behind": prev["behind"]}


def test_partial_without_prev_writes_no_state(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(digest, "clock", lambda: NOW)
    api = live_api(tmp_path, {**LIVE, "source_problems": PROBLEMS})
    out, mode = tmp_path / "state.json", tmp_path / "mode.txt"
    cli.main(["digest", "--api", str(api), "--state-out", str(out), "--mode-out", str(mode)])
    no_test_results(capsys.readouterr().out)
    assert not out.exists()
    assert mode.read_text() == "partial\n"


def test_partial_with_prev_writes_carried_state(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(digest, "clock", lambda: NOW)
    api = live_api(tmp_path, {**LIVE, "source_problems": PROBLEMS})
    prev_state = week_before(digest.state(digest.load(API)))
    prev = tmp_path / "prev.json"
    prev.write_text(json.dumps(prev_state))
    out = tmp_path / "state.json"
    cli.main(["digest", "--api", str(api), "--prev", str(prev), "--state-out", str(out)])
    written = json.loads(out.read_text())
    now = digest.state(digest.load(API))
    assert written["stages"] == now["stages"] and written["pending"] == now["pending"] and written["snapshot"] == SNAPSHOT
    assert written["results"] == prev_state["results"]
    assert written["newest_release"] == prev_state["newest_release"]
    assert written["behind"] == prev_state["behind"]


def test_empty_source_problems_is_normal(tmp_path):
    assert digest.mode(digest.load(str(live_api(tmp_path, {**LIVE, "source_problems": []}))), NOW) == "normal"


@pytest.mark.parametrize("content, reason", [
    ("{broken", "the saved state could not be read"),
    ("[]", "the saved state is from an older digest format"),
    (json.dumps({"snapshot": SNAPSHOT}), "the saved state is from an older digest format"),
    (json.dumps({"snapshot": 5}), "the saved state is from an older digest format")])
def test_corrupt_prev_is_no_prev(tmp_path, capsys, monkeypatch, content, reason):
    monkeypatch.setattr(digest, "clock", lambda: NOW)
    prev = tmp_path / "prev.json"
    prev.write_text(content)
    assert digest.saved_state(str(prev)) == (None, reason)
    cli.main(["digest", "--api", str(live_api(tmp_path)), "--prev", str(prev)])
    expected = open(os.path.join(FIXTURES, "digest.golden.txt")).read().replace(digest.NO_STATE, reason)
    assert capsys.readouterr().out == expected


def test_state_says_it_is_live_and_new_format():
    now = digest.state(digest.load(API))
    assert now["source"] == "live" and now["format"] == digest.FORMAT


def test_new_release_line_resets_the_comparison():
    api = digest.load(API)
    prev = week_before(digest.state(api))
    prev["newest_release"] = "tests-hegota-devnet@v1.0.0"
    text = digest.render(api, prev)
    assert "_Comparison reset: the test release line changed from tests-hegota-devnet@v1.0.0 to tests-bogota-devnet@v2.0.0;" in text
    assert "Since" not in text and "dropped" not in text and "New test release" not in text


def test_same_release_line_reports_the_new_release():
    api = digest.load(API)
    prev = week_before(digest.state(api))
    prev["newest_release"] = "tests-bogota-devnet@v1.1.1"
    text = digest.render(api, prev)
    assert "(was v1.1.1); client results are compared from the next post" in text
    assert "reset" not in text


@pytest.mark.parametrize("source", [None, "snapshot"])
def test_prev_state_not_from_live_data_is_no_prev(tmp_path, capsys, monkeypatch, source):
    monkeypatch.setattr(digest, "clock", lambda: NOW)
    old = week_before(digest.state(digest.load(API)))
    if source is None:
        del old["source"]
    else:
        old["source"] = source
    prev = tmp_path / "prev.json"
    prev.write_text(json.dumps(old))
    assert digest.read_state(str(prev)) is None
    cli.main(["digest", "--api", str(live_api(tmp_path)), "--prev", str(prev)])
    out = capsys.readouterr().out
    assert "_Comparison reset: the saved state was not taken from live data;" in out
    assert "Since" not in out and "added as" not in out and "dropped" not in out


def test_live_prev_state_is_read(tmp_path):
    prev = tmp_path / "prev.json"
    prev.write_text(json.dumps(week_before(digest.state(digest.load(API)))))
    assert digest.read_state(str(prev))["source"] == "live"


SPEC_PRS_URL = "https://github.com/ethereum/EIPs/pulls"
SPEC_PRS = {"source": "spec-prs", "problem": "pull request list returned HTTP 502", "url": SPEC_PRS_URL}
UNREADABLE_PRS_LINE = f"<https://nethermindeth.github.io/eipproof/|eipproof> · <{SPEC_PRS_URL}|open spec PR list could not be read>"


def spec_prs_api(tmp_path, problems=(SPEC_PRS,)):
    return digest.load(str(live_api(tmp_path, {**LIVE, "source_problems": list(problems)})))


def test_spec_prs_only_shows_full_text_with_unreadable_pr_line(tmp_path):
    api = spec_prs_api(tmp_path)
    prev = week_before(digest.state(api))
    kind, text, new_state = digest.digest(api, prev, NOW)
    assert kind == "partial"
    expected = open(os.path.join(FIXTURES, "digest-week.golden.txt")).read().splitlines()
    expected = expected[:-1] + [UNREADABLE_PRS_LINE]
    assert text.splitlines() == expected
    assert new_state == {**digest.state(api), "pending": prev["pending"]}


def test_spec_prs_only_without_prev_shows_full_text_and_saves_no_state(tmp_path):
    kind, text, new_state = digest.digest(spec_prs_api(tmp_path), None, NOW)
    assert kind == "partial"
    expected = open(os.path.join(FIXTURES, "digest.golden.txt")).read().splitlines()[:-1] + [UNREADABLE_PRS_LINE]
    assert text.splitlines() == expected
    assert new_state is None


def test_cli_spec_prs_only_writes_partial_mode_and_state(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(digest, "clock", lambda: NOW)
    api = live_api(tmp_path, {**LIVE, "source_problems": [SPEC_PRS]})
    prev_state = week_before(digest.state(digest.load(API)))
    prev, out, mode = tmp_path / "prev.json", tmp_path / "state.json", tmp_path / "mode.txt"
    prev.write_text(json.dumps(prev_state))
    cli.main(["digest", "--api", str(api), "--prev", str(prev), "--state-out", str(out), "--mode-out", str(mode)])
    assert "• Stage Considered → Scheduled: EIP-8141" in capsys.readouterr().out
    assert mode.read_text() == "partial\n"
    assert json.loads(out.read_text()) == {**digest.state(digest.load(API)), "pending": prev_state["pending"]}


def test_spec_prs_with_other_source_hides_tests_and_pr_count(tmp_path):
    api = spec_prs_api(tmp_path, PROBLEMS + [SPEC_PRS])
    prev = week_before(digest.state(api))
    kind, text, new_state = digest.digest(api, prev, NOW)
    assert kind == "partial"
    no_test_results(text)
    assert f"• <{SPEC_PRS_URL}|spec-prs>: pull request list returned HTTP 502" in text
    assert UNREADABLE_PRS_LINE in text.splitlines()
    assert "21 open spec PRs" not in text
    assert "• Stage Considered → Scheduled: EIP-8141" in text
    assert new_state == {**digest.state(api), "results": prev["results"], "newest_release": prev["newest_release"],
                         "behind": prev["behind"], "pending": prev["pending"]}


def test_spec_prs_with_other_source_without_prev_saves_no_state(tmp_path):
    kind, text, new_state = digest.digest(spec_prs_api(tmp_path, PROBLEMS + [SPEC_PRS]), None, NOW)
    assert kind == "partial" and new_state is None
    no_test_results(text)
    assert UNREADABLE_PRS_LINE in text.splitlines()


def test_no_problems_matches_golden_through_digest(tmp_path):
    api = digest.load(str(live_api(tmp_path)))
    prev = week_before(digest.state(api))
    kind, text, new_state = digest.digest(api, prev, NOW)
    assert kind == "normal"
    assert text == open(os.path.join(FIXTURES, "digest-week.golden.txt")).read()
    assert new_state == digest.state(api)


SNAP_LIVE = "2026-12-28T23:04:22Z"
NOW_LIVE = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
RELEASE = "tests-hegota-devnet@v1.0.0"
HIVE = "https://hive.ethpandaops.io/hegota"
EIPS = "https://github.com/ethereum/EIPs"
OUTSIDE = "2026-09-14T19:46:48Z"
EDGE = "2026-11-30T23:04:22Z"
RELEASES = [{"tag": RELEASE, "date": "2026-12-21T23:56:22Z"}, {"tag": "tests-hegota-devnet@v0.1.0", "date": "2026-12-11T14:00:23-06:00"},
            {"tag": "tests-bogota-devnet@v2.0.0", "date": "2026-10-27T19:22:26Z"}]


def hive_run(sim, fails, ntests=41628, release=RELEASE, complete=True, groups=None, image=None):
    run = {"simulator": f"eels/consume-{sim}", "release": release, "ntests": ntests, "fails": fails, "complete": complete,
           "start": "2026-12-28T04:48:51Z", "end": "2026-12-28T19:18:33Z" if complete else "",
           "url": f"{HIVE}/suite.html?suiteid={sim}-{fails}.json&suitename=eels%2Fconsume-{sim}"}
    if groups is not None:
        run.update(image=image, failure_groups=[{"eip": e, "test": t, "count": n} for e, t, n in groups])
    return run


def client_doc(client, runs, tag="hegota-devnet-1"):
    image = f"ethpandaops/{client}:{tag}-linux-amd64"
    for run in runs:
        if "failure_groups" in run:
            run["image"] = image
    cells = [{"eip": "8141", "client": client, "headline": "pass", "links": {"run": {"image": image, "release": RELEASE}}}]
    return {"fork": "bogota", "snapshot": SNAP_LIVE, "source": "live", "newest_release": RELEASE, "listing_url": f"{HIVE}/listing.jsonl",
            "cells": cells, "todo": [], "simulators": config.SIMULATORS, "runs": runs}


def clean_runs():
    return [hive_run("engine", 0, groups=[]), hive_run("enginex", 0), hive_run("rlp", 0, 41579), hive_run("wirex", 0, 82558)]


def todo(eip, commits, base):
    return {"kind": "eels-update", "eip": eip, "behind": len(commits), "changes": commits, "head": commits[-1],
            "head_date": "2026-12-24T13:36:27Z", "diff_url": f"{EIPS}/compare/{base}...{commits[-1]}"}


def eip_row(eip, stage, stage_commit=None, behind=(), subjects=(), stage_date=OUTSIDE, dates=None):
    row = {"eip": eip, "stage": [stage] if stage else [], "page": f"https://nethermindeth.github.io/eipproof/eip-{eip}.html",
           "eels_todo": todo(eip, list(behind), "a" * 40) if behind else None,
           "spec_commits": [{"commit": c, "subject": s, "date": d, "url": f"{EIPS}/commit/{c}"}
                            for c, s, d in zip(behind, subjects, dates or [OUTSIDE] * len(behind))]}
    row["stage_commit"] = {"commit": stage_commit, "date": stage_date, "url": f"{EIPS}/commit/{stage_commit}", "subject": "Update EIP-8081: decisions"} if stage_commit else None
    return row


def live_docs():
    eips = [eip_row("8141", "Scheduled", "e400af28" + "0" * 32, ["3c628d52" + "0" * 32, "ab15ef23" + "0" * 32],
                    ["Update EIP-8141: add forward compatibility section", "Update EIP-8141: allow <self> deploy & more"],
                    dates=["2026-12-22T07:41:53-07:00", "2026-12-24T13:36:27-07:00"]),
            eip_row("8483", "Scheduled", "c4f09a4f" + "0" * 32, ["7107043e" + "0" * 32], ["Update EIP-8483: hegota-devnet-2 updates"],
                    stage_date="2026-12-11T10:12:48Z", dates=["2026-12-26T15:24:48-07:00"]),
            eip_row("7851", "Considered", "aad37d71" + "0" * 32), eip_row("8565", None)]
    clients = {
        "nethermind": clean_runs(),
        "go-ethereum": [hive_run("engine", 2, groups=[("8141", "test_invalid_tx_fields", 2)]), hive_run("enginex", 2),
                        hive_run("rlp", 0, 41579), hive_run("wirex", 0, 82558)],
        "reth": [hive_run("engine", 7, groups=[("7928", "test_bal_invalid_ordering", 3), (None, "test_high_gas_price_paris", 1),
                                               ("1559", "test_invalid_chain_id", 1), ("7928", "test_bal_invalid_tx_order", 1),
                                               ("7928", "test_bal_invalid_complex_corruption", 1)]),
                 hive_run("enginex", 7), hive_run("rlp", 6, 41579), hive_run("wirex", 439, 82518)],
        "ethrex": clean_runs(),
        "besu": [hive_run("engine", 53, groups=[("4844", "test_fork_transition_excess_blob_gas_post_blob_genesis", 36),
                                                ("7918", "test_reserve_price_at_transition", 11), ("8565", "test_vouch_reset_around_system_call", 4),
                                                ("4844", "test_fork_transition_blob_count_above_new_max", 2)]),
                 hive_run("enginex", 53), hive_run("rlp", 52, 41579), hive_run("wirex", 170, 82558)],
    }
    pending = [{"eip": "8141", "number": n, "repo": "ethereum/EIPs", "title": "t", "url": f"{EIPS}/pull/{n}"} for n in (13016, 13055, 13054)]
    return {
        "eips.json": {"fork": "bogota", "snapshot": SNAP_LIVE, "source": "live", "newest_release": RELEASE, "eips": eips,
                      "meta": {"eip": "8081", "name": "Hegotá", "url": f"{EIPS}/blob/master/EIPS/eip-8081.md"}},
        "changes.json": {"fork": "bogota", "snapshot": SNAP_LIVE, "source": "live", "pending": pending, "changes": []},
        "status.json": {"fork": "bogota", "snapshot": SNAP_LIVE, "source": "live", "newest_release": RELEASE, "source_problems": []},
        "releases.json": {"fork": "bogota", "newest_release": RELEASE, "releases": copy.deepcopy(RELEASES), "notes": {
            "devnet": "hegota-devnet-1", "devnet_url": "https://notes.ethereum.org/@ethpandaops/hegota-devnet-1",
            "tracker_url": "https://github.com/ethereum/execution-specs/issues/4191"}},
        **{f"client/{c}.json": client_doc(c, runs) for c, runs in clients.items()},
    }


def with_commands(docs):
    for client in ("go-ethereum", "besu"):
        docs[f"client/{client}.json"]["runs"][0]["reproduce"] = {"command": "./hive --sim=x", "group": {}, "checked": {"client": "go-ethereum", "date": "2026-12-29"}}


def write_api(tmp_path, change=None):
    docs = live_docs()
    if change:
        change(docs)
    api = tmp_path / "live-api"
    for rel, doc in docs.items():
        (api / rel).parent.mkdir(parents=True, exist_ok=True)
        (api / rel).write_text(json.dumps(doc))
    return str(api)


def live(tmp_path, change=None):
    return digest.load(write_api(tmp_path, change))


def last_week(api):
    prev = copy.deepcopy(digest.state(api))
    prev["snapshot"] = "2026-12-21T23:04:22Z"
    return prev


def busy_prev(api):
    prev = last_week(api)
    prev["stages"]["8483"] = "Considered"
    prev["stages"]["7666"] = "Considered"
    prev["results"]["reth"]["eels/consume-engine"]["fails"] = 5
    prev["results"]["besu"]["eels/consume-wirex"]["fails"] = 180
    prev["behind"]["8141"] = prev["behind"]["8141"][:1]
    del prev["behind"]["8483"]
    return prev


def run_digest(api, prev, reason=None):
    kind, text, new_state = digest.digest(api, prev, NOW_LIVE, reason)
    assert len(text) <= digest.MAX_RAW and len(digest.visible(text)) <= digest.MAX_VISIBLE
    return kind, text, new_state


def test_busy_week_matches_golden(tmp_path):
    api = live(tmp_path)
    kind, text, new_state = run_digest(api, busy_prev(api))
    assert kind == "normal" and new_state == digest.state(api)
    golden("digest-busy.golden.txt", text)


def test_busy_week_lists_worse_before_better_and_new_spec_commits(tmp_path):
    api = live(tmp_path)
    lines = run_digest(api, busy_prev(api))[1].splitlines()
    worse, better = lines.index("• Reth engine: 5 → 7 failed"), lines.index("• Besu wirex: 180 → 170 failed")
    assert worse < better
    assert f"• EIP-8141 spec: <{EIPS}/commit/ab15ef2300|Update EIP-8141: allow &lt;self&gt; deploy &amp; more>" in lines
    assert not any("forward compatibility" in line for line in lines)
    assert f"• Stage Considered → Scheduled, by EIP-8081 commit: <{EIPS}/commit/c4f09a4f00|EIP-8483>" in lines
    assert "• Stage dropped, was Considered: EIP-7666" in lines


def test_quiet_week_matches_golden(tmp_path):
    api = live(tmp_path)
    kind, text, _ = run_digest(api, last_week(api))
    golden("digest-quiet.golden.txt", text)
    pages = ", ".join(f"<https://nethermindeth.github.io/eipproof/client-{c}.html|{n}>" for c, n in (("go-ethereum", "Geth"), ("reth", "Reth"), ("besu", "Besu")))
    assert text.splitlines() == ["*Hegotá weekly* · 2026-12-28 23:04 UTC", "No changes since 2026-12-21.", f"Failing clients: {pages}"]


def test_first_post_without_state_matches_golden(tmp_path):
    kind, text, new_state = run_digest(live(tmp_path), None, digest.NO_STATE)
    golden("digest-first.golden.txt", text)
    assert "_Comparison reset: no saved state from an earlier post; client results not compared._" in text
    assert new_state["format"] == digest.FORMAT


def test_release_line_change_resets_the_comparison(tmp_path):
    api = live(tmp_path)
    prev = busy_prev(api)
    prev["newest_release"] = "tests-bogota-devnet@v2.0.0"
    kind, text, _ = run_digest(api, prev)
    golden("digest-release-line.golden.txt", text)
    assert "the test release line changed from tests-bogota-devnet@v2.0.0 to tests-hegota-devnet@v1.0.0" in text
    assert "• Stage " not in text and "Since" not in text and "*Last 28 days*:" in text


def test_hive_group_change_resets_the_comparison(tmp_path):
    api = live(tmp_path)
    prev = busy_prev(api)
    prev["hive"] = "https://hive.ethpandaops.io/bogota"
    text = run_digest(api, prev)[1]
    assert "_Comparison reset: the hive group changed from https://hive.ethpandaops.io/bogota to https://hive.ethpandaops.io/hegota;" in text


def test_stage_move_alone_is_not_a_quiet_week(tmp_path):
    api = live(tmp_path)
    prev = last_week(api)
    prev["stages"]["8141"] = "Considered"
    kind, text, _ = run_digest(api, prev)
    golden("digest-stage-move.golden.txt", text)
    assert text.splitlines()[2:4] == ["*Since 2026-12-21*:", f"• Stage Considered → Scheduled, by EIP-8081 commit: <{EIPS}/commit/e400af2800|EIP-8141>"]


def test_new_release_on_the_same_line_skips_client_comparison(tmp_path):
    api = live(tmp_path)
    prev = busy_prev(api)
    prev["newest_release"] = "tests-hegota-devnet@v0.1.0"
    for runs in prev["results"].values():
        for run in runs.values():
            run["release"] = "tests-hegota-devnet@v0.1.0"
    text = run_digest(api, prev)[1]
    assert "• New test release <https://github.com/ethereum/execution-specs/releases/tag/tests-hegota-devnet%40v1.0.0|v1.0.0> (was v0.1.0); client results are compared from the next post" in text
    assert "Reth engine" not in text and "Besu wirex" not in text


def old_release_runs(docs):
    docs["client/nethermind.json"]["runs"][2] = hive_run("rlp", 0, 38733, release="tests-hegota-devnet@v0.1.0")


def test_quiet_week_ignores_a_run_that_moved_to_an_old_release(tmp_path):
    text = run_digest(live(tmp_path, old_release_runs), last_week(live(tmp_path / "prev")))[1]
    assert text.splitlines()[1] == "No changes since 2026-12-21."


def test_client_on_an_old_release_gets_no_pass_claim(tmp_path):
    text = run_digest(live(tmp_path, old_release_runs), None, digest.NO_STATE)[1]
    golden("digest-old-release.golden.txt", text)
    lines = text.splitlines()
    assert "*<https://nethermindeth.github.io/eipproof/client-nethermind.html|Nethermind>*: 0 engine · 0 enginex · rlp on v0.1.0 · 0 wirex" in lines
    assert any(line.endswith(": ethrex") and line.startswith("*0 failed*") for line in lines)


def incomplete_runs(docs):
    docs["client/ethrex.json"]["runs"][3] = hive_run("wirex", 0, 0, complete=False)
    docs["client/reth.json"]["runs"][2] = hive_run("rlp", 0, 12000, complete=False)


def test_incomplete_run_is_no_complete_run(tmp_path):
    api = live(tmp_path, incomplete_runs)
    text = run_digest(api, last_week(live(tmp_path / "prev")))[1]
    golden("digest-incomplete.golden.txt", text)
    assert "|ethrex>*: 0 engine · 0 enginex · 0 rlp · no complete wirex run\n" in text and " · no complete rlp run · " in text
    assert "*0 failed* in engine, enginex, rlp, wirex: Nethermind\n" in text
    assert "• Reth rlp: no complete run (was 6 failed)" in text


def test_client_is_not_clean_when_another_simulator_fails(tmp_path):
    def wirex_fails(docs):
        docs["client/nethermind.json"]["runs"][3] = hive_run("wirex", 4, 41279)
    text = run_digest(live(tmp_path, wirex_fails), None, digest.NO_STATE)[1]
    assert "|Nethermind>*: 0 engine · 0 enginex · 0 rlp · <https://hive.ethpandaops.io/hegota/suite.html?suiteid=wirex-4.json|4 wirex>\n" in text
    assert "_engine failures:_" not in text.split("|Nethermind>*")[1].split("\n")[1]
    assert "*0 failed* in engine, enginex, rlp, wirex: ethrex\n" in text


def test_partial_with_live_data_matches_golden(tmp_path):
    def problems(docs):
        docs["status.json"]["source_problems"] = PROBLEMS
    api = live(tmp_path, problems)
    prev = busy_prev(live(tmp_path / "prev"))
    kind, text, new_state = run_digest(api, prev)
    assert kind == "partial"
    golden("digest-partial.golden.txt", text)
    no_test_results(text)
    assert new_state["results"] == prev["results"] and new_state["behind"] == prev["behind"]


def test_unavailable_with_live_data_matches_golden(tmp_path):
    def fallback(docs):
        docs["status.json"]["source"] = "snapshot"
    kind, text, new_state = run_digest(live(tmp_path, fallback), None)
    assert (kind, new_state) == ("unavailable", None)
    golden("digest-unavailable.golden.txt", text)


def test_missing_new_fields_give_a_shorter_digest(tmp_path):
    def strip(docs):
        for rel, doc in docs.items():
            if rel.startswith("client/"):
                doc.pop("runs")
                doc.pop("simulators")
        for row in docs["eips.json"]["eips"]:
            row.pop("spec_commits")
            row.pop("stage_commit", None)
        del docs["releases.json"]
    api = live(tmp_path, strip)
    prev = busy_prev(live(tmp_path / "prev"))
    kind, text, _ = run_digest(api, prev)
    assert kind == "normal"
    assert "_Hive runs missing from the site API: Nethermind, Geth, Reth, ethrex, Besu_" in text
    assert "0 failed" not in text and "Failed tests" not in text and "Reproduce" not in text
    assert "• Stage Considered → Scheduled: EIP-8483\n" in text
    assert f"• EIP-8141 spec: <{EIPS}/commit/ab15ef2300|commit ab15ef23>" in text
    assert "notes.ethereum.org" not in text and "hive images under test: hegota-devnet-1" in text
    assert len(text) < len(run_digest(live(tmp_path / "full"), prev)[1])


def test_devnet_line_names_a_client_with_another_image(tmp_path):
    def other_tag(docs):
        docs["client/reth.json"] = client_doc("reth", docs["client/reth.json"]["runs"], tag="hegota-devnet-0")
    text = run_digest(live(tmp_path, other_tag), None, digest.NO_STATE)[1]
    assert "*Devnet*: hive images under test: hegota-devnet-1\n• Reth image: hegota-devnet-0\n" in text
    assert "live" not in text.lower().replace("deliver", "")


def test_long_text_is_cut_to_fit_slack(tmp_path):
    def many(docs):
        docs["eips.json"]["eips"] += [eip_row(str(9000 + i), "Considered", behind=[f"{i:08x}" + "0" * 32]) for i in range(40)]
    text = run_digest(live(tmp_path, many), None, digest.NO_STATE)[1]
    assert "*Tests behind spec*: 42 EIPs, 43 commits for test authors to cover, <https://nethermindeth.github.io/eipproof/queue.html|list>" in text
    assert ("_Left out to fit Slack: failure groups after the first, per-EIP tests behind spec; "
            "<https://nethermindeth.github.io/eipproof/|see the site>._") in text
    assert text.splitlines()[-1].startswith("<https://nethermindeth.github.io/eipproof/|eipproof> · ")


def test_saved_state_from_the_old_format_resets_the_comparison(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(digest, "clock", lambda: NOW_LIVE)
    old = {"behind": {}, "cells": {}, "newest_release": "tests-bogota-devnet@v2.0.0", "pending": [], "snapshot": SNAPSHOT,
           "source": "live", "stages": {"8141": "Scheduled"}}
    prev, out = tmp_path / "prev.json", tmp_path / "state.json"
    prev.write_text(json.dumps(old))
    cli.main(["digest", "--api", write_api(tmp_path), "--prev", str(prev), "--state-out", str(out)])
    text = capsys.readouterr().out
    assert "_Comparison reset: the saved state is from an older digest format; client results not compared._" in text
    assert "• Stage " not in text and "*Last 28 days*:" in text
    assert json.loads(out.read_text())["format"] == digest.FORMAT


def test_cli_without_prev_says_there_is_no_state(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(digest, "clock", lambda: NOW_LIVE)
    cli.main(["digest", "--api", write_api(tmp_path)])
    assert capsys.readouterr().out == open(os.path.join(FIXTURES, "digest-first.golden.txt")).read()


def test_lines_are_short_for_a_phone(tmp_path):
    api = live(tmp_path)
    text = run_digest(api, busy_prev(api))[1]
    visible = [digest.visible(line) for line in text.splitlines() if "failures:_" not in line]
    assert max(len(line) for line in visible) <= 90


def test_reproduce_line_links_only_pages_that_have_a_command(tmp_path):
    lines = run_digest(live(tmp_path, with_commands), None, digest.NO_STATE)[1].splitlines()
    page = "https://nethermindeth.github.io/eipproof/client-{}.html#reproduce"
    assert f"*Reproduce*: hive command on the page of <{page.format('go-ethereum')}|Geth>, <{page.format('besu')}|Besu>" in lines
    assert not any("Reproduce" in line for line in run_digest(live(tmp_path / "plain"), None, digest.NO_STATE)[1].splitlines())


LONG = "test_" + "very_long_parametrized_name_of_a_frame_transaction_case_" * 2
SIMS = ("engine", "enginex", "rlp", "wirex")


def worst_run(client, sim, n):
    run = hive_run(sim, 100 + n, groups=[(str(8000 + g), f"{LONG}{g}", 50 - g) for g in range(8)] if sim == "engine" else None)
    run["url"] = f"{HIVE}/suite.html?suiteid=1798437605-{client[:4]}{sim}{'0' * (32 - len(client[:4] + sim))}.json&suitename=eels%2Fconsume-{sim}"
    return run


def worst_case(docs):
    for n, client in enumerate(config.CLIENTS):
        docs[f"client/{client}.json"] = client_doc(client, [worst_run(client, sim, n) for sim in SIMS])
    docs["eips.json"]["eips"] += [eip_row(str(9100 + i), "Scheduled", f"{i:08x}" + "f" * 32,
                                          [f"{i:02x}{j:06x}" + "e" * 32 for j in range(2)],
                                          [f"Update EIP-{9100 + i}: {'rename every field of the frame transaction ' * 2}{j}" for j in range(2)])
                                  for i in range(6)] + [eip_row("9106", "Scheduled", "6" * 40)]
    with_commands(docs)


def worst_prev(api):
    prev = last_week(api)
    for eip in ("9100", "9101", "9102", "9103", "9104", "9105", "9106", "8141", "8483", "7851"):
        prev["stages"][eip] = "Considered" if eip.startswith("91") else "Proposed"
    prev["behind"] = {}
    return prev


def test_worst_case_keeps_both_limits_protected_lines_and_links(tmp_path):
    api = live(tmp_path, worst_case)
    prev = worst_prev(api)
    text = run_digest(api, prev)[1]
    lines = text.splitlines()
    assert len(text) <= digest.MAX_RAW and len(digest.visible(text)) <= digest.MAX_VISIBLE
    full = [line for line, _ in digest.body(api, prev, None, 0)]
    protected = [line for line, what in digest.body(api, prev, None, len(digest.DROPS)) if what is None and not line.startswith("_Left out")]
    assert sum(line.count(", EIP-") + 1 for line in protected if line.startswith("• Stage ") and "→" in line) == 10
    assert sum(line.startswith("*<") and "*: " in line for line in protected) == 5
    assert all(line in lines for line in protected)
    assert "*Devnet*: hive images under test: hegota-devnet-1" in lines
    assert any(line.startswith("_Left out to fit Slack: ") and "failure groups" in line for line in lines)
    assert "*Scheduled*: EIP-8141, EIP-8483, EIP-9100, EIP-9101, EIP-9102, EIP-9103, EIP-9104, EIP-9105, EIP-9106 · <https://nethermindeth.github.io/eipproof/|1 Considered>" in protected
    assert len(digest.LINK.findall(text)) == text.count("<") == text.count(">") == text.count("|")
    assert all(line in full or line.startswith(("_Left out", "*Tests behind spec*:", "_engine failures:_", "• <", "• Stage ")) for line in lines[:-1])
    assert all(len(line) > 40 for line in lines[:-1] if line.startswith("• Stage "))
    assert lines[-1].startswith("<https://nethermindeth.github.io/eipproof/|eipproof> · ")


def recent_worst_case(docs):
    worst_case(docs)
    for n, row in enumerate(docs["eips.json"]["eips"][:10]):
        if row["stage_commit"] is None:
            row["stage_commit"] = {"commit": f"{n:02x}" + "d" * 38, "url": f"{EIPS}/commit/{n:02x}", "subject": "s"}
        row["stage_commit"]["date"] = f"2026-12-{10 + n:02d}T12:00:00Z"
        for c in row["spec_commits"]:
            c["date"] = f"2026-12-{10 + n:02d}T13:00:00Z"
    docs["releases.json"]["releases"] = [{"tag": "tests-hegota-devnet@v0.0.0", "date": "2026-12-02T09:00:00Z"}] + RELEASES


def test_worst_case_reset_keeps_releases_and_stage_moves_within_both_limits(tmp_path):
    api = live(tmp_path, recent_worst_case)
    text = run_digest(api, None, digest.NO_STATE)[1]
    lines = text.splitlines()
    protected = [line for line, what in digest.body(api, None, digest.NO_STATE, len(digest.DROPS)) if what is None and not line.startswith("_Left out")]
    full = digest.body(api, None, digest.NO_STATE, 0)
    stage_lines = [line for line in protected if " by EIP-8081, 2026-12-" in line]
    assert sum(line.count("EIP-") - 1 for line in stage_lines) == 10
    assert sum("|EIP-8081 commit>: " in line for line, _ in full) == 10
    assert sum(line.startswith("• Test releases ") for line in protected) == 1
    assert sum(line.count("|v") for line, _ in full if line.startswith("• Test releases ")) == 3
    assert sum(line.startswith("*<") and "*: " in line for line in protected) == 5
    assert all(line in lines for line in protected)
    assert any(line.startswith("*Scheduled*: ") for line in lines)
    assert any(line.startswith("_Left out to fit Slack: ") and "spec commits" in line for line in lines)
    assert len(digest.LINK.findall(text)) == text.count("<") == text.count(">") == text.count("|")
    assert sum(1 for line, what in full if what == "spec commits") == digest.MAX_SPEC_COMMITS + 1


def window_row(eip, stamp, stage="Scheduled"):
    row = eip_row(eip, stage, f"{eip}" + "c" * (40 - len(eip)), [f"{eip}" + "b" * (40 - len(eip))], [f"Update EIP-{eip}: x"], stamp, [stamp])
    row["eels_todo"] = None
    return row


def test_reset_lists_dated_facts_inside_and_at_the_window_edge_only(tmp_path):
    def dated(docs):
        docs["eips.json"]["eips"] = [window_row("9001", "2026-12-20T00:00:00Z"), window_row("9002", EDGE),
                                     window_row("9003", "2026-11-30T23:04:21Z"), window_row("9004", "2026-12-28T23:04:23Z")]
        docs["releases.json"]["releases"] = [{"tag": "tests-hegota-devnet@v0.3.0", "date": EDGE},
                                             {"tag": "tests-hegota-devnet@v0.2.0", "date": "2026-11-30T23:04:21Z"},
                                             {"tag": "tests-hegota-devnet@v0.4.0", "date": "2026-12-29T00:00:00Z"}]
    text = run_digest(live(tmp_path, dated), None, digest.NO_STATE)[1]
    lines = text.splitlines()
    at = lines.index("*Last 28 days*:")
    assert lines[at + 1] == "• Test releases tests-hegota-devnet: <https://github.com/ethereum/execution-specs/releases/tag/tests-hegota-devnet%40v0.3.0|v0.3.0> 2026-11-30"
    assert lines[at + 2] == f"• 2026-12-20 <{EIPS}/commit/9001cccccc|EIP-8081 commit>: EIP-9001 → Scheduled"
    assert lines[at + 3] == f"• 2026-11-30 <{EIPS}/commit/9002cccccc|EIP-8081 commit>: EIP-9002 → Scheduled"
    assert lines[at + 4] == f"• 2026-12-20 EIP-9001 spec: <{EIPS}/commit/9001bbbbbb|Update EIP-9001: x>"
    assert lines[at + 5] == f"• 2026-11-30 EIP-9002 spec: <{EIPS}/commit/9002bbbbbb|Update EIP-9002: x>"
    assert lines[at + 6].startswith("*Failed tests*")
    assert "9003" not in "\n".join(lines[at:at + 6]) and "9004" not in "\n".join(lines[at:at + 6])
    assert "v0.2.0" not in text and "v0.4.0" not in text


def test_reset_without_dated_facts_says_so(tmp_path):
    def none(docs):
        docs["eips.json"]["eips"] = [window_row("9003", "2026-11-01T00:00:00Z")]
        docs["releases.json"]["releases"] = [{"tag": RELEASE, "date": "2026-11-01T00:00:00Z"}]
    lines = run_digest(live(tmp_path, none), None, digest.NO_STATE)[1].splitlines()
    at = lines.index("*Last 28 days*:")
    assert lines[at + 1] == "• no dated changes"
    assert lines[at - 1] == "_Comparison reset: no saved state from an earlier post; client results not compared._"


def test_reset_without_release_dates_in_the_api_says_they_are_missing(tmp_path):
    def old_api(docs):
        del docs["releases.json"]["releases"]
        docs["eips.json"]["eips"] = [window_row("9003", "2026-11-01T00:00:00Z")]
    lines = run_digest(live(tmp_path, old_api), None, digest.NO_STATE)[1].splitlines()
    assert lines[lines.index("*Last 28 days*:") + 1] == "_Not in the site API: test releases_"
    assert "• no dated changes" not in lines


def test_reset_is_never_the_quiet_form(tmp_path):
    def none(docs):
        docs["releases.json"]["releases"] = []
        for row in docs["eips.json"]["eips"]:
            row["spec_commits"], row["stage_commit"] = [], None
    api = live(tmp_path, none)
    text = run_digest(api, last_week(api), "the saved state is from an older digest format")[1]
    assert "No changes since" not in text and "• no dated changes" in text and "*Scheduled*: " in text


def test_eip_dropped_from_the_fork_is_a_dated_stage_move_and_leaves_the_scope(tmp_path):
    def dropped(docs):
        row = docs["eips.json"]["eips"][3]
        row["stage_commit"] = {"commit": "d" * 40, "date": "2026-12-27T10:00:00Z", "url": f"{EIPS}/commit/{'d' * 40}", "subject": "s"}
    lines = run_digest(live(tmp_path, dropped), None, digest.NO_STATE)[1].splitlines()
    assert f"• 2026-12-27 <{EIPS}/commit/dddddddddd|EIP-8081 commit>: EIP-8565 dropped from the fork" in lines
    assert "*Scheduled*: EIP-8141, EIP-8483 · <https://nethermindeth.github.io/eipproof/|1 Considered>" in lines


def test_scope_line_is_in_a_normal_post_but_not_the_quiet_form(tmp_path):
    api = live(tmp_path)
    busy = run_digest(api, busy_prev(api))[1].splitlines()
    quiet = run_digest(api, last_week(api))[1]
    assert busy[busy.index("*Scheduled*: EIP-8141, EIP-8483 · <https://nethermindeth.github.io/eipproof/|1 Considered>") + 1].startswith("*Devnet*: ")
    assert "*Scheduled*" not in quiet and "Last 28 days" not in quiet
