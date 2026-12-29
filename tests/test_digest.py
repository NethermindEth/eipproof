import copy
import json
import os
import re
import shutil
from datetime import datetime, timedelta, timezone

import pytest

from eipproof import cli, config, digest, health, upstream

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


def test_unknown_stage_history_is_not_quiet():
    api = digest.load(API)
    prev = digest.state(api)
    prev["snapshot"] = "2026-10-27T23:25:54Z"
    assert "stage moves could not be read" in digest.render(api, prev) and "No changes" not in digest.render(api, prev)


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
    golden("digest-week.blocks.golden.txt", capsys.readouterr().out)
    assert json.loads(out.read_text()) == digest.state(digest.load(API))
    assert mode.read_text() == "partial\n"


def test_cli_ignores_a_missing_prev_file(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(digest, "clock", lambda: NOW)
    cli.main(["digest", "--api", str(live_api(tmp_path)), "--prev", str(tmp_path / "none.json")])
    golden("digest.blocks.golden.txt", capsys.readouterr().out)


def test_legacy_api_without_runs_is_partial(tmp_path):
    api = digest.load(str(live_api(tmp_path)))
    assert digest.mode(api, NOW) == "partial"
    kind, text, new_state = digest.digest(api, None, NOW)
    assert kind == "partial" and new_state == {**digest.state(api), "results": {}}
    assert text == open(os.path.join(FIXTURES, "digest.golden.txt")).read()


@pytest.mark.parametrize("now, kind", [
    (datetime(2026, 11, 4, 23, 25, 54, tzinfo=timezone.utc), "partial"),
    (datetime(2026, 11, 4, 23, 25, 55, tzinfo=timezone.utc), "unavailable"),
    (datetime(2026, 11, 3, 22, 25, 54, tzinfo=timezone.utc), "partial"),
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
    assert lines[-1] == "<https://nethermindeth.github.io/eipproof/|eipproof> · <https://nethermindeth.github.io/eipproof/changes.html|21 open spec PRs in ethereum/EIPs>"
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
    api = live(tmp_path)
    api["status"]["source_problems"] = []
    assert digest.mode(api, NOW_LIVE) == "normal"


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
    expected = open(os.path.join(FIXTURES, "digest.blocks.golden.txt")).read().replace(digest.reset_line(digest.NO_STATE, True), digest.reset_line(reason, True))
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
    assert kind == "partial"
    assert text == open(os.path.join(FIXTURES, "digest-week.golden.txt")).read()
    assert new_state == digest.state(api)


SNAP_LIVE = "2026-12-28T23:04:22Z"
NOW_LIVE = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
RELEASE = "tests-hegota-devnet@v1.0.0"
HIVE = "https://hive.ethpandaops.io/hegota"
EIPS = "https://github.com/ethereum/EIPs"
OUTSIDE = "2026-09-14T19:46:48Z"
EDGE = "2026-11-30T23:04:22Z"
UNCONFIRMED_TAG = ":warning: The newest test release could not be confirmed: the tests-hegota-devnet@v1.0.1 tag lookup failed."
UNCONFIRMED_LINES = ":warning: The newest test release could not be confirmed: the check for newer test release lines could not run."
RELEASES = [{"tag": RELEASE, "date": "2026-12-21T23:56:22Z", "published": "2026-12-22T00:49:49Z"}, {"tag": "tests-hegota-devnet@v0.1.0", "date": "2026-12-11T14:00:23-06:00", "published": "2026-12-11T14:00:23-06:00"},
            {"tag": "tests-bogota-devnet@v2.0.0", "date": "2026-10-27T19:22:26Z", "published": "2026-10-27T19:22:26Z"}]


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
    docs["eips.json"]["stage_moves"] = [{**r["stage_commit"], "eip": r["eip"], "from": None if r["stage"] else "Considered",
                                      "to": (r["stage"] or [None])[0]} for r in docs["eips.json"]["eips"] if r.get("stage_commit")]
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
    assert not any("• Stage " in line for line in lines)


def test_quiet_week_matches_golden(tmp_path):
    api = live(tmp_path)
    kind, text, _ = run_digest(api, last_week(api))
    golden("digest-quiet.golden.txt", text)
    assert text.splitlines()[:2] == ["*Hegotá weekly* · 2026-12-28 23:04 UTC", "No changes since 2026-12-21."]
    assert all(f"|{digest.label(client)}>*:" in text for client in config.CLIENTS)


def test_first_post_without_state_matches_golden(tmp_path):
    kind, text, new_state = run_digest(live(tmp_path), None, digest.NO_STATE)
    golden("digest-first.golden.txt", text)
    assert "_First post in this format: client results are compared from the next post._" in text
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
    api["eips"]["stage_moves"][0].update({"from": "Considered", "date": SNAP_LIVE})
    prev["stages"]["8141"] = "Considered"
    kind, text, _ = run_digest(api, prev)
    golden("digest-stage-move.golden.txt", text)
    assert text.splitlines()[2:4] == ["*Since 2026-12-21*:", f"• 2026-12-28 <{EIPS}/commit/e400af2800|EIP-8081 commit>: EIP-8141 Considered → Scheduled"]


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


def test_old_run_prevents_quiet_week(tmp_path):
    text = run_digest(live(tmp_path, old_release_runs), last_week(live(tmp_path / "prev")))[1]
    assert "No changes" not in text and "|0/38733 rlp (v0.1.0)>" in text


def test_client_on_an_old_release_gets_no_pass_claim(tmp_path):
    text = run_digest(live(tmp_path, old_release_runs), None, digest.NO_STATE)[1]
    golden("digest-old-release.golden.txt", text)
    lines = text.splitlines()
    assert any("|Nethermind>*: 0/41628 engine · 0/41628 enginex · " in line and "|0/38733 rlp (v0.1.0)> · 0/82558 wirex" in line for line in lines)
    assert any("|ethrex>*: 0/41628 engine" in line for line in lines)


def incomplete_runs(docs):
    docs["client/ethrex.json"]["runs"][3] = hive_run("wirex", 0, 0, complete=False)
    docs["client/reth.json"]["runs"][2] = hive_run("rlp", 0, 12000, complete=False)


def test_incomplete_run_is_no_complete_run(tmp_path):
    api = live(tmp_path, incomplete_runs)
    text = run_digest(api, last_week(live(tmp_path / "prev")))[1]
    golden("digest-incomplete.golden.txt", text)
    assert "|ethrex>*: 0/41628 engine · 0/41628 enginex · 0/41579 rlp · no complete wirex run (age unknown)\n" in text and " · no complete rlp run (age unknown) · " in text
    assert "|Nethermind>*: 0/41628 engine" in text
    assert "• Reth rlp: no complete run (was 6 failed)" in text


def test_client_is_not_clean_when_another_simulator_fails(tmp_path):
    def wirex_fails(docs):
        docs["client/nethermind.json"]["runs"][3] = hive_run("wirex", 4, 41279)
    text = run_digest(live(tmp_path, wirex_fails), None, digest.NO_STATE)[1]
    assert "|Nethermind>*: 0/41628 engine · 0/41628 enginex · 0/41579 rlp · <https://hive.ethpandaops.io/hegota/suite.html?suiteid=wirex-4.json|4/41279 wirex (41279 of 82558 tests)>\n" in text
    assert "_engine failures:_" not in text.split("|Nethermind>*")[1].split("\n")[1]
    assert "|ethrex>*: 0/41628 engine" in text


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
    assert new_state["results_snapshot"] == prev["snapshot"]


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
    del api["eips"]["stage_moves"]
    prev = busy_prev(live(tmp_path / "prev"))
    kind, text, _ = run_digest(api, prev)
    assert kind == "partial"
    assert ":warning: No Hive runs match the configured simulators." in text
    assert text.count("no engine run") == len(config.CLIENTS) and "reproduce" not in text
    assert "• Stage Considered → Scheduled: EIP-8483\n" in text
    assert f"• EIP-8141 spec: <{EIPS}/commit/ab15ef2300|commit ab15ef23>" in text
    assert "notes.ethereum.org" not in text and "*Devnet*: images under test: hegota-devnet-1\n" in text
    assert len(text) < len(run_digest(live(tmp_path / "full"), prev)[1])


def test_devnet_line_names_a_client_with_another_image(tmp_path):
    def other_tag(docs):
        docs["client/reth.json"] = client_doc("reth", docs["client/reth.json"]["runs"], tag="hegota-devnet-0")
    text = run_digest(live(tmp_path, other_tag), None, digest.NO_STATE)[1]
    assert " · images under test: hegota-devnet-1 · <https://github.com/ethereum/execution-specs/issues/4191|test release tracker>\n• Reth image: hegota-devnet-0\n" in text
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
    assert digest.FIRST_POST in text and "Comparison reset" not in text
    assert "• Stage " not in text and "*Last 28 days*:" in text
    assert json.loads(out.read_text())["format"] == digest.FORMAT


def test_cli_without_prev_says_there_is_no_state(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(digest, "clock", lambda: NOW_LIVE)
    cli.main(["digest", "--api", write_api(tmp_path)])
    golden("digest-first.blocks.golden.txt", capsys.readouterr().out)


def test_lines_are_short_for_a_phone(tmp_path):
    api = live(tmp_path)
    text = run_digest(api, busy_prev(api))[1]
    visible = [digest.visible(line) for line in text.splitlines() if "failures:_" not in line]
    assert max(len(line) for line in visible) <= 90


def test_reproduce_link_ends_the_result_line_of_a_failing_client_with_a_command(tmp_path):
    lines = run_digest(live(tmp_path, with_commands), None, digest.NO_STATE)[1].splitlines()
    page = "https://nethermindeth.github.io/eipproof/client-{}.html#reproduce"
    geth = next(line for line in lines if line.startswith("*<https://nethermindeth.github.io/eipproof/client-go-ethereum.html|Geth>*: "))
    reth = next(line for line in lines if line.startswith("*<https://nethermindeth.github.io/eipproof/client-reth.html|Reth>*: "))
    assert geth.endswith(f" · 0/82558 wirex · <{page.format('go-ethereum')}|reproduce>")
    assert "#reproduce" not in reth
    assert not any(line.startswith("*Reproduce*") for line in lines)
    assert not any("reproduce" in line for line in run_digest(live(tmp_path / "plain"), None, digest.NO_STATE)[1].splitlines())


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
    del api["eips"]["stage_moves"]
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
    full = [line for line, _, _ in digest.body(api, prev, None, 0)]
    protected = protected_lines(api, prev, None, len(digest.DROPS))
    assert sum(line.count(", EIP-") + 1 for line in protected if line.startswith("• Stage ") and "→" in line) == 10
    assert sum(line.startswith("*<") and "*: " in line for line in protected) == 5
    assert all(digest.visible(line) in digest.visible(text) for line in protected)
    assert "*Devnet*: images under test: hegota-devnet-1" in lines
    assert any(line.startswith("_Left out to fit Slack: ") and "failure groups" in line for line in lines)
    assert "*Scheduled*: EIP-8141, EIP-8483, EIP-9100, EIP-9101, EIP-9102, EIP-9103, EIP-9104, EIP-9105, EIP-9106 · <https://nethermindeth.github.io/eipproof/|1 Considered>" in protected
    assert len(digest.LINK.findall(text)) == text.count("<") == text.count(">") == text.count("|")
    assert all(digest.visible(line) in digest.visible("\n".join(full)) or line.startswith(("_Left out", "*Tests behind spec*:", "_engine failures:_", "• <", "• Stage ", "*Devnet*: ", "EIP-8081 is ")) for line in lines[:-1])
    assert all(len(line) > 40 for line in lines[:-1] if line.startswith("• Stage "))
    assert lines[-1].startswith("<https://nethermindeth.github.io/eipproof/|eipproof> · ")
    found = assert_block_limits(api, prev, None)
    assert "*Devnet*: <https://notes.ethereum.org/@ethpandaops/hegota-devnet-1|hegota-devnet-1 spec> · images under test: hegota-devnet-1 · <https://github.com/ethereum/execution-specs/issues/4191|test release tracker>" in found
    assert sum("|reproduce>" in line for line in found) == 2


def protected_lines(api, prev, reason, level):
    return [line for line, what, _ in digest.body(api, prev, reason, level) if what is None and not line.startswith("_Left out")]


def assert_block_limits(api, prev, reason):
    payload = digest.post(api, prev, NOW_LIVE, reason)["payload"]
    found = payload["blocks"]
    preview = digest.preview(found)
    assert len(found) <= digest.MAX_BLOCKS and found[0]["type"] == "header" and len(found[0]["text"]["text"]) <= digest.MAX_HEADER
    sections = [b for b in found if b["type"] == "section"]
    assert sections and all(b["expand"] is True and b["text"]["type"] == "mrkdwn" and 0 < len(b["text"]["text"]) <= digest.MAX_SECTION for b in sections)
    contexts = [b for b in found if b["type"] == "context"]
    assert all(len(b["elements"]) <= digest.MAX_CONTEXT_ELEMENTS and all(len(e["text"]) <= digest.MAX_SECTION for e in b["elements"]) for b in contexts)
    assert len(digest.visible(preview)) <= digest.MAX_VISIBLE
    block_level = len(digest.DROPS) - digest.LINK_DROPS
    whole = set(protected_lines(api, prev, reason, 0)) | {line for line, _, _ in digest.body(api, prev, reason, block_level)}
    for text in digest.block_texts(found)[1:]:
        assert len(digest.LINK.findall(text)) == text.count("<") == text.count(">") == text.count("|")
        assert all(line in whole or line.startswith(("EIP-8081 is ", "_Left out", "<https://nethermindeth.github.io/eipproof/|eipproof> · ", "_engine failures:_", "• <")) for line in text.splitlines())
    lines = preview.splitlines()
    protected = [line for line, what, topic in digest.body(api, prev, reason, block_level) if what is None and topic != "title" and not line.startswith("_Left out")]
    assert protected and all(line in lines for line in protected)
    assert "http" not in payload["text"] and "<" not in payload["text"]
    assert payload["unfurl_links"] is False and payload["unfurl_media"] is False
    return lines


def recent_worst_case(docs):
    worst_case(docs)
    for n, row in enumerate(docs["eips.json"]["eips"][:10]):
        if row["stage_commit"] is None:
            row["stage_commit"] = {"commit": f"{n:02x}" + "d" * 38, "url": f"{EIPS}/commit/{n:02x}", "subject": "s"}
        row["stage_commit"]["date"] = f"2026-12-{10 + n:02d}T12:00:00Z"
        for c in row["spec_commits"]:
            c["date"] = f"2026-12-{10 + n:02d}T13:00:00Z"
    docs["releases.json"]["releases"] = [{"tag": "tests-hegota-devnet@v0.0.0", "date": "2026-12-02T09:00:00Z", "published": "2026-12-02T09:00:00Z"}] + RELEASES


def test_worst_case_reset_keeps_releases_and_stage_moves_within_both_limits(tmp_path):
    api = live(tmp_path, recent_worst_case)
    text = run_digest(api, None, digest.NO_STATE)[1]
    lines = text.splitlines()
    protected = protected_lines(api, None, digest.NO_STATE, len(digest.DROPS))
    full = [(line, what) for line, what, _ in digest.body(api, None, digest.NO_STATE, 0)]
    stage_lines = [line for line in protected if re.match(r"• 2026-12-.. [0-9a-f]{10}: ", line)]
    assert sum(line.count("EIP-") for line in stage_lines) == 10
    assert sum("|EIP-8081 commit>: " in line for line, _ in full) == 10
    assert sum(line.startswith("• Test releases ") for line in protected) == 1
    assert sum(line.count("|v") for line, _ in full if line.startswith("• Test releases ")) == 3
    assert sum(line.startswith("*<") and "*: " in line for line in protected) == 5
    assert all(digest.visible(line) in digest.visible(text) for line in protected)
    assert any(line.startswith("*Scheduled*: ") for line in lines)
    assert any(line.startswith("_Left out to fit Slack: ") and "spec commits" in line for line in lines)
    assert len(digest.LINK.findall(text)) == text.count("<") == text.count(">") == text.count("|")
    assert sum(1 for line, what in full if what == "spec commits") == digest.MAX_SPEC_COMMITS + 1
    found = assert_block_limits(api, None, digest.NO_STATE)
    assert sum("|EIP-8081 commit>: " in line for line in found) == 10
    assert sum(line.count("|v") for line in found if line.startswith("• Test releases ")) == 3
    assert found[-2:] == [digest.FIRST_POST, found[-1]] or digest.FIRST_POST in found


def window_row(eip, stamp, stage="Scheduled"):
    row = eip_row(eip, stage, f"{eip}" + "c" * (40 - len(eip)), [f"{eip}" + "b" * (40 - len(eip))], [f"Update EIP-{eip}: x"], stamp, [stamp])
    row["eels_todo"] = None
    return row


def test_reset_lists_dated_facts_inside_and_at_the_window_edge_only(tmp_path):
    def dated(docs):
        docs["eips.json"]["eips"] = [window_row("9001", "2026-12-20T00:00:00Z"), window_row("9002", EDGE),
                                     window_row("9003", "2026-11-30T23:04:21Z"), window_row("9004", "2026-12-28T23:04:23Z")]
        docs["releases.json"]["releases"] = [{"tag": "tests-hegota-devnet@v0.3.0", "date": EDGE, "published": EDGE},
                                             {"tag": "tests-hegota-devnet@v0.2.0", "date": "2026-11-30T23:04:21Z", "published": "2026-11-30T23:04:21Z"},
                                             {"tag": "tests-hegota-devnet@v0.4.0", "date": "2026-12-29T00:00:00Z", "published": "2026-12-29T00:00:00Z"}]
    text = run_digest(live(tmp_path, dated), None, digest.NO_STATE)[1]
    lines = text.splitlines()
    at = lines.index("*Last 28 days*:")
    assert lines[at + 1] == "• Test releases tests-hegota-devnet: <https://github.com/ethereum/execution-specs/releases/tag/tests-hegota-devnet%40v0.3.0|v0.3.0> 2026-11-30"
    assert lines[at + 2] == f"• 2026-12-20 <{EIPS}/commit/9001cccccc|EIP-8081 commit>: EIP-9001 → Scheduled"
    assert lines[at + 3] == f"• 2026-11-30 <{EIPS}/commit/9002cccccc|EIP-8081 commit>: EIP-9002 → Scheduled"
    assert lines[at + 4] == "*Spec commits not in tests v1.0.0*: EIP-9001, EIP-9002, EIP-9003, EIP-9004"
    assert lines[at + 5] == f"• 2026-12-28 EIP-9004 spec: <{EIPS}/commit/9004bbbbbb|Update EIP-9004: x>"
    assert lines[at + 8] == f"• 2026-11-30 EIP-9003 spec: <{EIPS}/commit/9003bbbbbb|Update EIP-9003: x>"
    assert lines[at + 9].startswith("*Failed tests*")
    assert "9003" not in "\n".join(lines[at:at + 4]) and "9004" not in "\n".join(lines[at:at + 4])
    assert "v0.2.0" not in text and "v0.4.0" not in text


def test_reset_without_dated_facts_says_so(tmp_path):
    def none(docs):
        docs["eips.json"]["eips"] = [window_row("9003", "2026-11-01T00:00:00Z")]
        docs["releases.json"]["releases"] = [{"tag": RELEASE, "date": "2026-11-01T00:00:00Z", "published": "2026-11-01T00:00:00Z"}]
    lines = run_digest(live(tmp_path, none), None, digest.NO_STATE)[1].splitlines()
    at = lines.index("*Last 28 days*:")
    assert lines[at + 1] == "• no dated changes"
    assert lines[at - 1] == digest.FIRST_POST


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
    assert f"• 2026-12-27 <{EIPS}/commit/dddddddddd|EIP-8081 commit>: EIP-8565 Considered removed" in lines
    assert "*Scheduled*: EIP-8141, EIP-8483 · <https://nethermindeth.github.io/eipproof/|1 Considered>" in lines


def test_scope_line_is_in_a_normal_post_but_not_the_quiet_form(tmp_path):
    api = live(tmp_path)
    busy = run_digest(api, busy_prev(api))[1].splitlines()
    quiet = run_digest(api, last_week(api))[1]
    assert busy[busy.index("*Scheduled*: EIP-8141, EIP-8483 · <https://nethermindeth.github.io/eipproof/|1 Considered>") + 1].startswith("*Devnet*: ")
    assert "*Scheduled*" not in quiet and "Last 28 days" not in quiet


def post_of(api, prev, reason=None):
    found = digest.post(api, prev, NOW_LIVE, reason)
    payload = found["payload"]
    assert set(payload) == {"text", "blocks", "unfurl_links", "unfurl_media"}
    assert payload["unfurl_links"] is False and payload["unfurl_media"] is False
    assert found["fallback"] == {"text": digest.digest(api, prev, NOW_LIVE, reason)[1], "unfurl_links": False, "unfurl_media": False}
    assert len(found["fallback"]["text"]) <= digest.MAX_RAW and len(digest.visible(found["preview"])) <= digest.MAX_VISIBLE
    assert "://" not in payload["text"] and "<" not in payload["text"]
    return found


def block_types(found):
    return [b["type"] for b in found["payload"]["blocks"]]


def test_first_post_block_payload_matches_golden(tmp_path):
    found = post_of(live(tmp_path), None, digest.NO_STATE)
    golden("digest-first.payload.golden.json", json.dumps(found["payload"], indent=1, ensure_ascii=False) + "\n")
    golden("digest-first.blocks.golden.txt", found["preview"])
    header = found["payload"]["blocks"][0]
    assert header == {"type": "header", "text": {"type": "plain_text", "text": "Hegotá weekly · 2026-12-28", "emoji": True}}
    assert block_types(found) == ["header"] + ["section"] * 8 + ["context"]
    sections = [b["text"]["text"] for b in found["payload"]["blocks"] if b["type"] == "section"]
    assert sections[0].startswith("Tests <") and "*Last 28 days*:" in sections[0]
    assert sections[1].startswith("*Failed tests*, newest hive run of each simulator, on v1.0.0:\n*<https://nethermindeth.github.io/eipproof/client-go-ethereum.html|Geth>*")
    assert sections[2].startswith("*<https://nethermindeth.github.io/eipproof/client-reth.html|Reth>*") and "|Nethermind>*:" in sections[4] and "|ethrex>*:" in sections[5]
    assert sections[6].startswith("*Tests behind spec*") and sections[7].startswith("*Scheduled*: ") and "\n*Devnet*: " in sections[7]
    context = found["payload"]["blocks"][-1]["elements"]
    assert len(context) == 1 and context[0]["text"].startswith(digest.FIRST_POST + "\n")
    assert context[0]["text"].endswith("|3 open spec PRs in ethereum/EIPs>")


def test_block_form_drops_no_links_and_keeps_more_detail_than_the_text_form(tmp_path):
    api = live(tmp_path, worst_case)
    prev = worst_prev(api)
    found = post_of(api, prev)
    assert "Stage commits: <" not in found["preview"] and "|EIP-9100>" in found["preview"]
    assert "|reproduce>" in found["preview"] and "|reproduce>" not in found["fallback"]["text"]
    assert "notes.ethereum.org" in found["preview"] and "notes.ethereum.org" not in found["fallback"]["text"]
    assert not any(link in found["preview"].split("_Left out to fit Slack: ")[1] for link in digest.DROPS[-digest.LINK_DROPS:])


def test_busy_week_block_form_matches_golden(tmp_path):
    api = live(tmp_path)
    found = post_of(api, busy_prev(api))
    golden("digest-busy.blocks.golden.txt", found["preview"])
    assert found["payload"]["text"] == "Hegotá weekly · 2026-12-28 · tests-hegota-devnet@v1.0.0 · failing: Geth 2 engine, Reth 439 wirex, Besu 170 wirex"


def test_notification_names_failing_clients_with_their_most_failing_simulator(tmp_path):
    def wirex_only(docs):
        docs["client/nethermind.json"]["runs"][3]["fails"] = 5
    found = post_of(live(tmp_path, wirex_only), None, digest.NO_STATE)
    assert found["payload"]["text"].endswith("failing: Nethermind 5 wirex, Geth 2 engine, Reth 439 wirex, Besu 170 wirex")


def test_notification_says_all_clients_clean(tmp_path):
    def all_clean(docs):
        for client in config.CLIENTS:
            docs[f"client/{client}.json"] = client_doc(client, clean_runs())
    found = post_of(live(tmp_path, all_clean), None, digest.NO_STATE)
    assert found["payload"]["text"] == "Hegotá weekly · 2026-12-28 · tests-hegota-devnet@v1.0.0 · all clients clean"


def test_notification_does_not_call_missing_runs_clean(tmp_path):
    def missing(docs):
        for client in config.CLIENTS:
            docs[f"client/{client}.json"] = client_doc(client, clean_runs())
        docs["client/reth.json"]["runs"][2]["complete"] = False
    found = post_of(live(tmp_path, missing), None, digest.NO_STATE)
    assert found["payload"]["text"].endswith(" · no failures in complete runs, some runs missing")


def test_quiet_week_block_form_and_notification(tmp_path):
    api = live(tmp_path)
    found = post_of(api, last_week(api))
    golden("digest-quiet.blocks.golden.txt", found["preview"])
    assert block_types(found) == ["header"] + ["section"] * 6
    assert found["payload"]["text"] == ("Hegotá weekly · 2026-12-28 · tests-hegota-devnet@v1.0.0 · no changes since 2026-12-21 · "
                                        "failing: Geth 2 engine, Reth 439 wirex, Besu 170 wirex")


def test_partial_block_form_shows_the_warning_in_blocks_and_notification(tmp_path):
    def problems(docs):
        docs["status.json"]["source_problems"] = PROBLEMS
    api = live(tmp_path, problems)
    found = post_of(api, busy_prev(live(tmp_path / "prev")))
    golden("digest-partial.blocks.golden.txt", found["preview"])
    assert found["kind"] == "partial"
    warning = found["payload"]["blocks"][1]["text"]["text"]
    assert warning.startswith(":warning: test results left out, a source failed:\n• <https://hive.ethpandaops.io/|hive>: ")
    assert found["payload"]["text"] == "Hegotá weekly · 2026-12-28 · tests-hegota-devnet@v1.0.0 · :warning: test results left out, a source failed: hive, EELS"
    no_test_results(found["preview"])


def test_spec_prs_only_partial_block_form_warns_in_footer_and_notification(tmp_path):
    def problems(docs):
        docs["status.json"]["source_problems"] = [SPEC_PRS]
    found = post_of(live(tmp_path, problems), None, digest.NO_STATE)
    assert found["kind"] == "partial"
    assert found["payload"]["blocks"][-1]["elements"][-1]["text"].endswith(f"<{SPEC_PRS_URL}|open spec PR list could not be read>")
    assert found["payload"]["text"].endswith(" · :warning: open spec PR list could not be read")
    assert "*Failed tests*" in found["preview"]


def test_unavailable_block_form_shows_the_warning_in_blocks_and_notification(tmp_path):
    def fallback(docs):
        docs["status.json"]["source"] = "snapshot"
    found = post_of(live(tmp_path, fallback), None)
    golden("digest-unavailable.blocks.golden.txt", found["preview"])
    assert (found["kind"], found["state"]) == ("unavailable", None)
    assert block_types(found) == ["header", "section", "context"]
    assert found["payload"]["blocks"][0]["text"]["text"] == "Hegotá weekly · no current data"
    assert found["payload"]["blocks"][1]["text"]["text"].startswith(":warning: site shows the 2026-12-28 23:04 UTC snapshot")
    assert found["payload"]["text"] == "Hegotá weekly · no current data · :warning: site shows the 2026-12-28 23:04 UTC snapshot, live data failed; data is 9 hours old"


def test_unavailable_notification_leaves_urls_out(tmp_path):
    api = live(tmp_path)
    api["errors"] = ["eips.json could not be read (URLError: <urlopen error https://example.org/api/eips.json>)"]
    text = digest.post(api, None, NOW_LIVE)["payload"]["text"]
    assert "://" not in text and "(URL left out)" in text


def test_a_long_section_is_split_at_a_line_boundary():
    lines = [f"• line {n} " + "x" * 290 for n in range(25)]
    found = digest.blocks("h", [(line, None, "changes") for line in lines])
    texts = [b["text"]["text"] for b in found[1:]]
    assert len(texts) == 3 and all(len(t) <= digest.MAX_SECTION for t in texts)
    assert [line for t in texts for line in t.split("\n")] == lines


def test_blocks_stay_at_most_fifty_and_keep_every_line():
    lines = [(f"line {n}", None, f"topic {n}") for n in range(80)] + [("note", None, "notes")]
    found = digest.blocks("h", lines)
    assert len(found) <= digest.MAX_BLOCKS
    assert digest.block_texts(found)[1:] == ["\n".join(f"line {n}" for n in range(80)), "note"]


def test_header_is_cut_to_the_slack_limit(tmp_path):
    def long_name(docs):
        docs["eips.json"]["meta"]["name"] = "H" * 200
    api = live(tmp_path, long_name)
    header = digest.post(api, None, NOW_LIVE, digest.NO_STATE)["payload"]["blocks"][0]["text"]["text"]
    assert len(header) == digest.MAX_HEADER and header.endswith("… weekly · 2026-12-28")


def test_cli_writes_the_block_payload_and_the_text_fallback(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(digest, "clock", lambda: NOW_LIVE)
    payload, fallback = tmp_path / "payload.json", tmp_path / "fallback.json"
    cli.main(["digest", "--api", write_api(tmp_path), "--payload-out", str(payload), "--fallback-out", str(fallback)])
    out = capsys.readouterr().out
    assert json.loads(payload.read_text()) == json.loads(open(os.path.join(FIXTURES, "digest-first.payload.golden.json")).read())
    assert out == digest.preview(json.loads(payload.read_text())["blocks"])
    assert json.loads(fallback.read_text())["text"] == open(os.path.join(FIXTURES, "digest-first.golden.txt")).read()


def test_scope_history_includes_untracked_reverted_moves_once_per_commit(tmp_path):
    api = live(tmp_path)
    prev = last_week(api)
    move = {**api["eips"]["stage_moves"][1], "eip": "7805", "from": "Scheduled", "to": "Declined", "date": "2026-12-25T10:12:48Z"}
    api["eips"]["stage_moves"] = [move, {**move, "eip": "8365", "from": "Proposed", "to": "Scheduled"}, move,
                                  {**move, "from": "Declined", "to": "Scheduled", "date": SNAP_LIVE, "commit": "a" * 40},
                                  {**move, "date": prev["snapshot"], "eip": "9001", "commit": "b" * 40}]
    for previous in (None, prev):
        text = run_digest(api, previous)[1]
        assert text.count("EIP-7805") == 2
        assert "EIP-7805 Scheduled → Declined; EIP-8365 Proposed → Scheduled" in text
        assert "EIP-7805 Declined → Scheduled" in text
        assert ("EIP-9001" in text) == (previous is None)
    del api["eips"]["stage_moves"]
    for previous in (None, prev):
        text = run_digest(api, previous)[1]
        assert "stage moves could not be read" in text and "no changes" not in text.lower()


def test_old_failures_are_reported_for_a_second_week(tmp_path):
    api = live(tmp_path)
    api["eips"]["newest_release"] = "tests-hegota-devnet@v1.0.1"
    found = post_of(api, last_week(api))
    assert "|53/41628 engine (v1.0.0)>" in found["preview"] and "Failing clients: none" not in found["preview"]
    assert "Besu 170 wirex" in found["payload"]["text"] and "older release" in found["payload"]["text"]
    assert "*0 failed*" not in found["preview"]


@pytest.mark.parametrize("keep", [0, 1])
def test_disappearing_runs_are_worse_and_stay_named(tmp_path, keep):
    api = live(tmp_path)
    prev = last_week(api)
    doc = api["clients"]["besu"]
    doc["runs"], doc["simulators"] = doc["runs"][:keep], doc["simulators"][:keep]
    worse = digest.result_changes(prev, digest.state(api))["worse"]
    assert len(worse) == 4 - keep and "• Besu wirex: run missing" in worse
    for previous in (prev, last_week(api)):
        text = run_digest(api, previous)[1]
        assert "|Besu>*:" in text and "no wirex run" in text and "No changes" not in text


@pytest.mark.parametrize("field", ["fails", "ntests"])
def test_unknown_counts_do_not_pass_or_break_comparisons(tmp_path, field):
    api = live(tmp_path)
    prev = last_week(api)
    api["clients"]["ethrex"]["runs"][0][field] = None
    for previous in (prev, last_week(api)):
        text = run_digest(api, previous)[1]
        assert "unknown result engine" in text and "None" not in text and "No changes" not in text
        assert not any("ethrex" in line for line in text.splitlines() if line.startswith("*0 failed*"))


def test_fewer_tests_compares_same_simulator_and_release_only(tmp_path):
    api = live(tmp_path)
    run = api["clients"]["nethermind"]["runs"][-1]
    run["ntests"] = 41279
    text = run_digest(api, last_week(api))[1]
    assert "|Nethermind>*: 0/41628 engine" in text and "|0/41279 wirex (41279 of 82558 tests)>" in text
    assert "|ethrex>*: 0/41628 engine" in text and "No changes" not in text
    run["release"] = "tests-hegota-devnet@v0.1.0"
    assert not digest.fewer_tests(api, run)
    run.update(release=RELEASE, ntests=74203)
    assert digest.fewer_tests(api, run) == 82558
    run["ntests"] = 74303
    assert not digest.fewer_tests(api, run)


@pytest.mark.parametrize("break_field", [
    lambda api: api["clients"]["besu"]["runs"][0].update(url=None),
    lambda api: api["clients"]["besu"].update(cells=None),
    lambda api: api["clients"]["besu"]["cells"][0].update(links=None),
    lambda api: api["eips"]["eips"][0]["eels_todo"].update(behind=None),
    lambda api: api["eips"]["eips"][0]["eels_todo"].update(changes=None, head=None),
    lambda api: api["eips"]["stage_moves"][0].update(date=None),
])
def test_malformed_nested_fields_prevent_state_write(tmp_path, break_field):
    api = live(tmp_path)
    prev = last_week(api)
    break_field(api)
    assert "API data is malformed" in digest.unavailable_reason(api, NOW_LIVE)
    found = digest.post(api, prev, NOW_LIVE)
    assert found["kind"] == "unavailable" and found["state"] is None


@pytest.mark.parametrize("component", ["compose", "notification", "blocks"])
def test_cli_composition_exception_logs_trace_and_still_writes_notice(tmp_path, monkeypatch, capsys, component):
    def fail(*args):
        raise RuntimeError("unexpected detail")
    monkeypatch.setattr(digest, component, fail)
    monkeypatch.setattr(digest, "clock", lambda: NOW_LIVE)
    state, mode, payload = (tmp_path / name for name in ("state", "mode", "payload"))
    cli.main(["digest", "--api", str(write_api(tmp_path)), "--state-out", str(state), "--mode-out", str(mode), "--payload-out", str(payload)])
    captured = capsys.readouterr()
    assert "Traceback" in captured.err and "RuntimeError: unexpected detail" in captured.err
    assert "unexpected detail" not in payload.read_text() and "digest could not be built from the site data" in captured.out
    assert not state.exists() and mode.read_text() == "unavailable\n"


def test_unreadable_releases_are_distinct_from_an_older_schema(tmp_path):
    path = write_api(tmp_path)
    (tmp_path / "live-api" / "releases.json").write_text("{")
    found = digest.post(digest.load(str(path)), None, NOW_LIVE)
    assert found["kind"] == "normal" and "releases.json could not be read" in found["preview"]
    assert "Not in the site API" not in found["preview"]
    api = digest.load(str(path))
    assert "releases.json could not be read" in digest.post(api, last_week(api), NOW_LIVE)["preview"]


@pytest.mark.parametrize("url", [None, "file:///x", "http://", "https:///", "https://bad|<!channel>", "https://x>a", "http://a b", "https://x\ny"])
def test_bad_link_renders_only_escaped_label(url):
    assert digest.link(url, "<!here>&") == "&lt;!here&gt;&amp;"
    assert digest.link("http://example.org", "a") == "<http://example.org|a>"


def test_unsafe_failure_labels_and_urls_never_become_slack_syntax(tmp_path):
    api = live(tmp_path)
    api["clients"]["besu"]["runs"][0]["failure_groups"][0].update(eip="<!channel>", test="a`b")
    api["eips"]["eips"][0]["eels_todo"]["diff_url"] = "https://example.org/x|<!channel>"
    found = digest.post(api, None, NOW_LIVE)
    assert "<!channel>" not in json.dumps(found) and "EIP-&lt;!channel&gt; `aʼb`" in found["preview"]
    api["status"]["source_problems"] = [{"source": "hive", "url": "https://x.example/a>b|<!here>", "problem": "failed"}]
    assert "<!here>" not in json.dumps(digest.post(api, None, NOW_LIVE))


@pytest.mark.parametrize("code", [404, 403, 500, None])
def test_release_tag_preflight_only_blocks_definite_404(tmp_path, monkeypatch, capsys, code):
    monkeypatch.setattr(digest.sources.time, "sleep", lambda seconds: None)

    def lookup(request, timeout):
        url = request.full_url
        assert url.endswith("/ethereum/execution-specs/git/ref/tags/tests-hegota-devnet%40v1.0.1")
        if code:
            raise digest.urllib.error.HTTPError(url, code, "error", None, None)
        raise TimeoutError()
    api = live(tmp_path)
    api["eips"]["newest_release"] = "tests-hegota-devnet@v1.0.1"
    monkeypatch.setattr(digest.urllib.request, "urlopen", lookup)
    found = digest.post(api, last_week(api), NOW_LIVE, check_release=True)
    if code == 404:
        assert found["kind"] == "unavailable" and found["state"] is None
        assert "tests-hegota-devnet@v1.0.1 not found (HTTP 404)" in found["preview"]
    else:
        assert found["kind"] == "normal" and "::warning" in capsys.readouterr().err
        assert UNCONFIRMED_TAG in found["preview"].splitlines() and UNCONFIRMED_TAG in found["fallback"]["text"].splitlines()
        assert "2/41628 engine" in found["preview"]


def test_protected_lines_shorten_worse_results_before_losing_moves(tmp_path):
    api = live(tmp_path)
    prev = last_week(api)
    for doc in api["clients"].values():
        for run in doc["runs"]:
            run["complete"] = None
    move = {**api["eips"]["stage_moves"][0], "date": SNAP_LIVE, "from": "Scheduled", "to": "Declined"}
    for n, expected in [(1, "• Besu no complete run: engine, enginex, rlp, wirex"), (75, "20 runs: no complete run"), (400, "400 Scheduled → Declined")]:
        api["eips"]["stage_moves"] = [{**move, "eip": str(7805 + i)} for i in range(n)]
        found = digest.post(api, prev, NOW_LIVE)
        for text in [found["preview"], found["fallback"]["text"]]:
            assert len(digest.visible(text)) <= 1800 and max(map(len, text.splitlines())) <= 3000
            assert "Scheduled → Declined" in text and expected in text


def test_single_overlong_line_does_not_make_an_oversized_section():
    parts = digest.chunks(["a", "x" * 6020, "b"])
    assert all(len("\n".join(part)) <= 3000 for part in parts)
    assert "".join("".join(part) for part in parts) == "a" + "x" * 6020 + "b"


def test_oversized_source_errors_do_not_bypass_slack_limits(tmp_path):
    api = live(tmp_path)
    api["status"]["source_problems"] = [{**PROBLEMS[0], "problem": "X" * 4000}]
    found = digest.post(api, last_week(api), NOW_LIVE)
    assert found["kind"] == "unavailable" and not found["state"]
    assert all(len(digest.visible(text)) <= 1800 for text in [found["preview"], found["fallback"]["text"]])


def test_frozen_posted_snapshot_warns_after_a_week(tmp_path):
    api = live(tmp_path)
    prev = digest.state(api)
    snapshot = digest.parse_time(prev["snapshot"])
    assert digest.post(api, prev, snapshot + timedelta(hours=1))["kind"] == "already-posted"
    found = digest.post(api, prev, snapshot + timedelta(days=7))
    assert found["kind"] == "unavailable" and found["state"] is None
    assert "no current data" in found["preview"] and "7 days old" in found["preview"]


@pytest.mark.parametrize("snapshot", [SNAP_LIVE, "2026-12-29T00:00:00Z"])
def test_cli_skips_delivered_snapshots_but_allows_preview(tmp_path, monkeypatch, capsys, snapshot):
    monkeypatch.setattr(digest, "clock", lambda: NOW_LIVE)
    path = write_api(tmp_path)
    prev, state, mode, payload = (tmp_path / name for name in ("prev", "state", "mode", "payload"))
    digest.write_json(prev, {**digest.state(digest.load(path)), "snapshot": snapshot})
    args = ["digest", "--api", path, "--prev", str(prev), "--mode-out", str(mode), "--state-out", str(state), "--payload-out", str(payload)]
    cli.main(args)
    assert mode.read_text().strip() == "already-posted"
    assert not state.exists() and not payload.exists()
    capsys.readouterr()
    cli.main(args + ["--dry-run"])
    assert "Hegotá weekly" in capsys.readouterr().out and payload.exists() and not state.exists()


def test_failed_state_fetch_stops_before_build(tmp_path):
    import subprocess
    import yaml
    with open(".github/workflows/hegota-digest.yml") as f:
        steps = yaml.safe_load(f)["jobs"]["digest"]["steps"]
    build = next(s["run"] for s in steps if "-m eipproof.cli digest" in s.get("run", ""))
    script = 'git() { if [ "$1" = fetch ]; then echo fetch; return 1; fi; }\nsleep() { :; }\n'
    result = subprocess.run(["bash", "-e", "-c", script + build.split(".venv/bin/python")[0]],
                            env={**os.environ, "RUNNER_TEMP": str(tmp_path), "DATA_BRANCH": "data"}, capture_output=True, text=True)
    assert result.returncode != 0 and result.stdout.splitlines().count("fetch") == 3


def test_changed_test_counts_are_not_improvements_or_regressions(tmp_path):
    api = live(tmp_path)
    prev = last_week(api)
    run = api["clients"]["reth"]["runs"][-1]
    run.update(ntests=41279, fails=200)
    now = digest.state(api)
    assert now["results"]["reth"][run["simulator"]]["ntests"] == 41279
    for old, new in [(prev, now), (now, prev)]:
        changes = digest.result_changes(old, new)
        assert not changes["better"] and not changes["worse"]
    assert "439 → 200 failed, 82518 → 41279 tests" in digest.post(api, prev, NOW_LIVE)["preview"]
    del prev["results"]["reth"][run["simulator"]]["ntests"]
    assert digest.post(api, prev, NOW_LIVE)["kind"] == "normal"


def test_compact_changes_distinguish_missing_runs_from_more_failures():
    lines = ["• Geth engine: 0 → 2 failed", "• Geth wirex: run missing"]
    for level in (1, 2):
        more, missing = digest.compact_results(lines, level)
        assert "more failures" in more and "run missing" in missing


def test_old_or_undated_runs_never_look_fresh(tmp_path):
    api = live(tmp_path)
    prev = last_week(api)
    first = api["clients"]["ethrex"]["runs"][0]
    first["end"] = "2026-12-25T23:04:22Z"
    assert "No changes" in digest.post(api, prev, NOW_LIVE)["preview"]
    for stamp, age in [("2026-12-25T23:04:21Z", "3 days old"), (None, "age unknown"), ("bad", "age unknown")]:
        first["end"] = stamp
        text = digest.visible(digest.post(api, prev, NOW_LIVE)["preview"])
        assert "No changes" not in text and age in next(line for line in text.splitlines() if "*ethrex*:" in line)
    for doc in api["clients"].values():
        for run in doc["runs"]:
            run["end"] = "2026-12-07T23:04:22Z"
    found = digest.post(api, prev, NOW_LIVE)
    assert found["kind"] == "partial" and ":warning:" in found["payload"]["text"]
    assert "21 days old" in found["preview"] and "*0 failed*" not in found["preview"]


def test_renamed_simulators_warn_instead_of_claiming_no_failures(tmp_path):
    api = live(tmp_path)
    prev = last_week(api)
    for doc in api["clients"].values():
        for run in doc["runs"]:
            run["simulator"] = run["simulator"].replace("consume-", "consume-v2-")
    for earlier in (prev, None):
        found = digest.post(api, earlier, NOW_LIVE)
        assert found["kind"] == "partial" and ":warning:" in found["preview"]
        assert "no failures" not in found["payload"]["text"] and "no engine run" in found["preview"]
        assert found["state"]["results"] == (prev["results"] if earlier else {})


def test_every_client_shows_each_simulator_even_with_partial_coverage(tmp_path):
    api = live(tmp_path)
    api["clients"]["nethermind"]["runs"][-1]["ntests"] = 41279
    found = digest.post(api, None, NOW_LIVE)
    for text in (found["preview"], found["fallback"]["text"]):
        for client in config.CLIENTS:
            line = next(line for line in digest.visible(text).splitlines() if line.startswith(f"*{digest.label(client)}*:"))
            assert all(re.search(rf"\b{sim}\b", line) for sim in SIMS)


def advance_week(api, fails, age):
    snapshot = digest.parse_time(api["eips"]["snapshot"]) + timedelta(days=7)
    api["eips"]["snapshot"] = api["status"]["snapshot"] = snapshot.isoformat()
    for run in digest.configured_runs(api):
        run["end"] = (snapshot - timedelta(days=age)).isoformat()
    api["clients"]["besu"]["runs"][0]["fails"] = fails
    return snapshot


@pytest.mark.parametrize("stale, fresh", [(20, 20), (60, 53)])
def test_hive_warning_defers_result_changes_until_fresh_runs(tmp_path, stale, fresh):
    api = live(tmp_path)
    baseline = digest.post(api, None, NOW_LIVE)["state"]
    now = advance_week(api, stale, 4)
    warning = digest.post(api, baseline, now)
    assert warning["kind"] == "partial"
    for text in (warning["preview"], warning["fallback"]["text"]):
        assert "All Hive runs" in text and "• Besu engine:" not in text
    carried = warning["state"]
    assert carried["results"] == baseline["results"] and carried["results_snapshot"] == SNAP_LIVE
    assert carried["snapshot"] == api["eips"]["snapshot"]
    now = advance_week(api, fresh, 1)
    recovered = digest.post(api, carried, now)
    assert recovered["kind"] == "normal" and recovered["state"] == digest.state(api)
    for text in (recovered["preview"], recovered["fallback"]["text"]):
        assert "*Since 2027-01-04* (client results since 2026-12-28):" in text
        assert ("• Besu engine: 53 → 20 failed" in text) == (fresh == 20)
        assert "60 → 53" not in text


def test_busy_coverage_week_compacts_by_client_then_run_count(tmp_path, monkeypatch):
    api = live(tmp_path)
    prev = last_week(api)
    for run in digest.configured_runs(api):
        run["ntests"] *= 2
    for limit, expected in [(1300, "• Besu test count changed: engine, enginex, rlp, wirex"), (1000, "• 20 runs: test count changed")]:
        monkeypatch.setattr(digest, "MAX_VISIBLE", limit)
        found = digest.post(api, prev, NOW_LIVE)
        for text in (found["preview"], found["fallback"]["text"]):
            assert expected in text and "more failures" not in text
            assert len(digest.visible(text)) <= limit


def test_omitted_changes_count_the_original_lines(tmp_path):
    api = live(tmp_path)
    prev = last_week(api)
    for run in digest.configured_runs(api):
        run["ntests"] *= 2
    move = api["eips"]["stage_moves"][0]
    api["eips"]["stage_moves"] = [{**move, "date": SNAP_LIVE, "commit": f"{i:040x}"} for i in range(40)]
    found = digest.post(api, prev, NOW_LIVE)
    for text in (found["preview"], found["fallback"]["text"]):
        assert "_Changes since 2026-12-21 left out to fit Slack (60 lines)._" in text
        assert "*Failed tests*" in text and "*Since" not in text


def test_old_format_and_hive_warning_start_without_a_result_baseline(tmp_path):
    path = tmp_path / "prev.json"
    digest.write_json(path, {"snapshot": SNAPSHOT, "cells": {}})
    prev, reason = digest.saved_state(path)
    assert reason == digest.OLD_FORMAT
    api = live(tmp_path)
    now = advance_week(api, 60, 4)
    warning = digest.post(api, prev, now, reason)
    assert warning["kind"] == "partial" and "waiting for fresh Hive results" in warning["preview"]
    assert warning["state"] == {**digest.state(api), "results": {}}
    digest.write_json(path, warning["state"])
    now = advance_week(api, 53, 1)
    recovered = digest.post(api, digest.read_state(path), now)
    assert "*Since 2027-01-04*:" in recovered["preview"] and "Last 28 days" not in recovered["preview"]
    assert "• Besu engine:" not in recovered["preview"] and recovered["state"] == digest.state(api)
    for text in (recovered["preview"], recovered["fallback"]["text"]):
        assert digest.NO_RESULT_BASELINE in text and "See current results below" not in text
    now = advance_week(api, 20, 1)
    compared = digest.post(api, recovered["state"], now)["preview"]
    assert "• Besu engine: 53 → 20 failed" in compared and digest.NO_RESULT_BASELINE not in compared


@pytest.mark.parametrize("limit, missing", [(1404, "Geth/Reth"), (1474, "Geth")])
def test_group_trimming_keeps_most_engine_failures_and_names_missing_clients(tmp_path, monkeypatch, limit, missing):
    api = live(tmp_path)
    monkeypatch.setattr(digest, "MAX_VISIBLE", limit)
    found = digest.post(api, None, NOW_LIVE)
    for text in (found["preview"], found["fallback"]["text"]):
        assert "test_fork_transition_excess_blob_gas_post_blob_genesis" in text
        assert ("test_bal_invalid_ordering" in text) == (missing == "Geth")
        assert "test_invalid_tx_fields" not in text
        assert f"failure groups for {missing};" in text
        assert len(digest.visible(text)) <= limit


def skipped_release_line_check(docs):
    docs["status.json"]["source_checks_skipped"] = [
        {"source": "eels", "problem": "check could not run: RuntimeError: git ls-remote failed", "url": upstream.RELEASE_LINES_URL}]


@pytest.mark.parametrize("prev", [None, "last week", "busy"])
def test_a_skipped_release_line_check_says_the_newest_release_is_not_confirmed(tmp_path, prev):
    api = live(tmp_path, skipped_release_line_check)
    saved = {None: None, "last week": last_week(api), "busy": busy_prev(api)}[prev]
    found = post_of(api, saved, digest.NO_STATE if saved is None else None)
    assert found["kind"] == "normal"
    assert found["preview"].splitlines().count(UNCONFIRMED_LINES) == 1 and UNCONFIRMED_LINES in found["fallback"]["text"].splitlines()
    assert "newest test release not confirmed" in found["payload"]["text"]
    assert "*Failed tests*" in found["preview"] or "|Geth>*:" in found["preview"]


def test_other_skipped_checks_do_not_question_the_release(tmp_path):
    def skipped_hive(docs):
        docs["status.json"]["source_checks_skipped"] = [{"source": "hive", "problem": "check could not run", "url": upstream.DISCOVERY}]
    found = post_of(live(tmp_path, skipped_hive), None, digest.NO_STATE)
    assert "could not be confirmed" not in found["preview"] and "not confirmed" not in found["payload"]["text"]


@pytest.mark.parametrize("limit", [1200, 900])
def test_the_unconfirmed_release_line_survives_the_length_limit(tmp_path, monkeypatch, limit):
    api = live(tmp_path, skipped_release_line_check)
    monkeypatch.setattr(digest, "MAX_VISIBLE", limit)
    found = digest.post(api, busy_prev(api), NOW_LIVE)
    assert found["kind"] == "normal"
    assert UNCONFIRMED_LINES in found["preview"].splitlines() and UNCONFIRMED_LINES in found["fallback"]["text"].splitlines()


def test_a_skipped_release_line_check_is_named_beside_failed_sources(tmp_path):
    def failed_and_skipped(docs):
        skipped_release_line_check(docs)
        docs["status.json"]["source_problems"] = PROBLEMS
    found = digest.post(live(tmp_path, failed_and_skipped), None, NOW_LIVE, digest.NO_STATE)
    assert found["kind"] == "partial" and UNCONFIRMED_LINES in found["preview"].splitlines()


def test_an_unconfigured_newer_release_line_from_the_build_keeps_results_out_of_the_digest(tmp_path, monkeypatch):
    snap = cli.build.load_snapshot(os.path.join(cli.ROOT, "snapshots", "2026-11-03.json"))
    old_tag = snap["newest_release"]

    def git(repo, *args):
        if args[0] == "log":
            return "2026-11-02T08:00:00Z\n"
        return "tests/bogota/eip8141_frame_transactions\n" if args[0] == "ls-tree" else ""

    monkeypatch.setattr(upstream.sources, "remote_tags", lambda slug: [old_tag, "tests-heze-devnet@v0.1.0"])
    monkeypatch.setattr(upstream.sources, "git", git)
    monkeypatch.setattr(upstream, "discovery_groups", lambda: [{"address": config.HIVE}])
    listing = [{"name": config.SIMULATOR, "start": "2026-11-03T20:00:00Z"}]
    checks = upstream.collect("repo", old_tag, snap["release_date"], {"8141": "tests/bogota/eip8141"}, listing, NOW)
    fresh = {c: [{"simulator": sim, "start": "2026-11-03T10:00:00Z", "end": "2026-11-03T12:00:00Z", "ntests": 100, "fails": 0, "timeout": False,
                  "release": old_tag, "file": f"{c}-{n}.json", "url": f"{HIVE}/suite.html?suiteid={c}-{n}.json"} for n, sim in enumerate(config.SIMULATORS)]
             for c in config.CLIENTS}
    snap.update(source="live", simulator_runs=fresh, **checks)
    site = tmp_path / "site"
    cells, _ = cli.write_site(snap, str(site))
    (site / "api" / "status.json").write_text(json.dumps(health.status_doc(snap, len(cells), 0, "c0ffee")))
    status = json.loads((site / "api" / "status.json").read_text())
    assert [p["source"] for p in status["source_problems"]] == ["eels"]
    assert "tag line tests-heze-devnet@ is not configured" in status["source_problems"][0]["problem"]

    def tag_lookup(request, timeout):
        assert request.full_url.endswith("/git/ref/tags/" + old_tag.replace("@", "%40"))
        return __import__("io").BytesIO(json.dumps({"ref": f"refs/tags/{old_tag}"}).encode())

    monkeypatch.setattr(digest.urllib.request, "urlopen", tag_lookup)
    found = digest.post(digest.load(str(site / "api")), None, NOW, digest.NO_STATE, check_release=True)
    assert found["kind"] != "normal"
    assert "test results left out" in found["preview"] and "tests-heze-devnet@" in found["preview"]
    no_test_results(found["preview"])
    no_test_results(found["fallback"]["text"])
    edit(site / "api" / "status.json", lambda doc: doc.update(source_problems=[]))
    assert digest.post(digest.load(str(site / "api")), None, NOW, digest.NO_STATE, check_release=True)["kind"] == "normal"


def test_release_dates_are_the_github_publish_dates(tmp_path):
    text = run_digest(live(tmp_path), None, digest.NO_STATE)[1]
    line = next(line for line in text.splitlines() if line.startswith("• Test releases "))
    assert "|v1.0.0> 2026-12-22" in line and "2026-12-21" not in line


def test_an_api_without_publish_dates_shows_no_release_dates(tmp_path):
    def old_api(docs):
        for release in docs["releases.json"]["releases"]:
            del release["published"]
    lines = run_digest(live(tmp_path, old_api), None, digest.NO_STATE)[1].splitlines()
    assert "_Not in the site API: test release publish dates_" in lines
    assert not any(line.startswith("• Test releases") for line in lines)


def many_spec_commits(docs):
    row = docs["eips.json"]["eips"][0]
    commits = [f"{n:x}" * 40 for n in range(1, 8)]
    row["eels_todo"] = todo("8141", commits, "a" * 40)
    row["spec_commits"] = [{"commit": c[:40], "subject": f"Update EIP-8141: change {n}", "date": f"2026-{10 + n // 4:02d}-1{n}T00:00:00Z",
                            "url": f"{EIPS}/commit/{c[:40]}"} for n, c in enumerate(commits)]


def test_spec_commits_not_in_the_newest_tests_are_counted_under_their_own_heading(tmp_path):
    lines = run_digest(live(tmp_path, many_spec_commits), None, digest.NO_STATE)[1].splitlines()
    at, heading = lines.index("*Last 28 days*:"), lines.index("*Spec commits not in tests v1.0.0*: EIP-8141, EIP-8483")
    assert at < heading and not any(" spec: " in line for line in lines[at:heading])
    shown = [line for line in lines[heading + 1:] if " spec: " in line]
    more = next(int(m[1]) for line in lines if (m := re.search(r"\|(\d+) more spec commits?>", line)))
    assert len(shown) + more == 8
    assert not any("spec commit" in line for line in lines[at:heading])


def test_weekly_spec_commits_are_labelled_as_new_and_not_in_the_newest_tests(tmp_path):
    api = live(tmp_path, many_spec_commits)
    prev = last_week(api)
    prev["behind"]["8141"] = prev["behind"]["8141"][:5]
    lines = run_digest(api, prev)[1].splitlines()
    heading = lines.index("*New spec commits not in tests v1.0.0*: EIP-8141")
    assert lines.index("*Since 2026-12-21*:") < heading
    assert [line for line in lines if " spec: " in line] == lines[heading + 1:heading + 3]


def declined_and_unlisted(docs):
    eips = docs["eips.json"]["eips"]
    eips[2] = eip_row("7851", "Declined", "aad37d71" + "0" * 32, ["7463adec" + "0" * 32], ["Update EIP-7851: note a delegate"], dates=["2026-12-28T10:00:00Z"])
    eips[3] = eip_row("8565", None, None, ["1465ee1f" + "0" * 32], ["Update EIP-8565: x"], dates=["2026-12-27T10:00:00Z"])


def test_a_spec_commit_of_an_eip_outside_the_fork_names_its_stage(tmp_path):
    api = live(tmp_path, declined_and_unlisted)
    lines = run_digest(api, None, digest.NO_STATE)[1].splitlines()
    assert "*Spec commits not in tests v1.0.0*: EIP-7851 (Declined), EIP-8141, EIP-8483, EIP-8565" in lines
    assert f"• 2026-12-28 EIP-7851 (Declined) spec: <{EIPS}/commit/7463adec00|Update EIP-7851: note a delegate>" in lines
    assert f"• 2026-12-27 EIP-8565 spec: <{EIPS}/commit/1465ee1f00|Update EIP-8565: x>" in lines
    prev = last_week(api)
    del prev["behind"]["7851"], prev["behind"]["8565"]
    weekly = run_digest(api, prev)[1].splitlines()
    assert "*New spec commits not in tests v1.0.0*: EIP-7851 (Declined), EIP-8565" in weekly
    assert f"• EIP-7851 (Declined) spec: <{EIPS}/commit/7463adec00|Update EIP-7851: note a delegate>" in weekly
    assert f"• EIP-8565 spec: <{EIPS}/commit/1465ee1f00|Update EIP-8565: x>" in weekly
