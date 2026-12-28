import copy
import json
import os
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
    for c in config.CLIENTS:
        assert f"• {config.CLIENT_LABEL[c]}:" not in text
    for word in ("pass", "fails", "old tests", "Old test release", "Spec newer than tests", "Clients vs", "with tests", "newest tests"):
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
    assert "tracked" not in text and "Open spec PRs" not in text and "Since" not in text
    assert not any(ch.isdigit() for ch in lines[-1].replace("eipproof", ""))
    return text


def week_before(state):
    prev = copy.deepcopy(state)
    prev["snapshot"] = "2026-10-27T09:00:00Z"
    prev["newest_release"] = "tests-bogota-devnet@v1.1.1"
    prev["stages"]["8141"] = "Considered"
    prev["stages"]["9999"] = "Considered"
    del prev["stages"]["4758"]
    prev["cells"]["reth"]["8253"] = "pass"
    prev["cells"]["besu"]["8141"] = "pass"
    prev["behind"] = {"7906": prev["behind"]["7906"], "8298": "0123456789abcdef"}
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


def test_unchanged_week_says_so():
    api = digest.load(API)
    prev = digest.state(api)
    prev["snapshot"] = "2026-10-27T23:25:54Z"
    text = digest.render(api, prev)
    assert "*Since last week* (2026-10-27): no changes" in text


@pytest.mark.parametrize("prev_snapshot, head", [
    ("2026-10-29T23:25:54Z", "*Since last week* (2026-10-29)"),
    ("2026-10-25T23:25:54Z", "*Since last week* (2026-10-25)"),
    ("2026-10-29T23:25:55Z", "*Since 2026-10-29*"),
    ("2026-10-25T23:25:53Z", "*Since 2026-10-25*"),
    ("2026-10-13T23:25:54Z", "*Since 2026-10-13*"),
    (SNAPSHOT, "*Since 2026-11-03*"),
])
def test_heading_says_last_week_only_for_five_to_nine_days(prev_snapshot, head):
    api = digest.load(API)
    prev = digest.state(api)
    prev["snapshot"] = prev_snapshot
    assert f"{head}: no changes" in digest.render(api, prev)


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
    assert "*EIPs*: 8 tracked: 1 Scheduled, 7 Considered" in text
    assert "*Open spec PRs*: 21" in text
    assert "• EIP-8141 Considered → Scheduled" in text
    assert "• open spec PRs 22 → 21" in text
    assert "spec moved past tests" not in text and "caught up" not in text and "Reth EIP-8253" not in text
    now = digest.state(api)
    assert new_state == {**now, "cells": prev["cells"], "newest_release": prev["newest_release"], "behind": prev["behind"]}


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
    assert written["cells"] == prev_state["cells"]
    assert written["newest_release"] == prev_state["newest_release"]
    assert written["behind"] == prev_state["behind"]


def test_empty_source_problems_is_normal(tmp_path):
    assert digest.mode(digest.load(str(live_api(tmp_path, {**LIVE, "source_problems": []}))), NOW) == "normal"


@pytest.mark.parametrize("content", ["{broken", "[]", json.dumps({"snapshot": SNAPSHOT}), json.dumps({"snapshot": 5})])
def test_corrupt_prev_is_no_prev(tmp_path, capsys, monkeypatch, content):
    monkeypatch.setattr(digest, "clock", lambda: NOW)
    prev = tmp_path / "prev.json"
    prev.write_text(content)
    assert digest.read_state(str(prev)) is None
    cli.main(["digest", "--api", str(live_api(tmp_path)), "--prev", str(prev)])
    assert capsys.readouterr().out == open(os.path.join(FIXTURES, "digest.golden.txt")).read()


def test_state_says_it_is_live():
    assert digest.state(digest.load(API))["source"] == "live"


def test_new_release_line_names_both_tags_and_skips_test_comparison():
    api = digest.load(API)
    prev = week_before(digest.state(api))
    prev["newest_release"] = "tests-hegota-devnet@v1.0.0"
    text = digest.render(api, prev)
    assert "test release line changed: tests-hegota-devnet@v1.0.0 → tests-bogota-devnet@v2.0.0" in text
    assert "newest tests" not in text
    week = text.split("*Since last week*", 1)[1]
    for c in config.CLIENTS:
        assert f"{config.CLIENT_LABEL[c]} EIP-" not in week
    assert "spec moved past tests" not in week and "tests caught up with spec" not in week
    assert "EIP-9999 dropped (was Considered)" in week
    assert "EIP-8141 Considered →" in week
    assert "open spec PRs" in week


def test_same_release_line_still_compares_tests():
    api = digest.load(API)
    text = digest.render(api, week_before(digest.state(api)))
    assert "newest tests v1.1.1 → v2.0.0" in text
    assert "release line changed" not in text
    assert "spec moved past tests" in text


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
    assert out == open(os.path.join(FIXTURES, "digest.golden.txt")).read()
    assert "Since" not in out and "added as" not in out and "dropped" not in out


def test_live_prev_state_is_read(tmp_path):
    prev = tmp_path / "prev.json"
    prev.write_text(json.dumps(week_before(digest.state(digest.load(API)))))
    assert digest.read_state(str(prev))["source"] == "live"


SPEC_PRS_URL = "https://github.com/ethereum/EIPs/pulls"
SPEC_PRS = {"source": "spec-prs", "problem": "pull request list returned HTTP 502", "url": SPEC_PRS_URL}
UNREADABLE_PRS_LINE = f"*Open spec PRs*: <{SPEC_PRS_URL}|the open spec PR list could not be read>"


def spec_prs_api(tmp_path, problems=(SPEC_PRS,)):
    return digest.load(str(live_api(tmp_path, {**LIVE, "source_problems": list(problems)})))


def test_spec_prs_only_shows_full_text_with_unreadable_pr_line(tmp_path):
    api = spec_prs_api(tmp_path)
    prev = week_before(digest.state(api))
    kind, text, new_state = digest.digest(api, prev, NOW)
    assert kind == "partial"
    expected = open(os.path.join(FIXTURES, "digest-week.golden.txt")).read().splitlines()
    expected = [UNREADABLE_PRS_LINE if line.startswith("*Open spec PRs*") else line
                for line in expected if not line.startswith("• open spec PRs")]
    assert text.splitlines() == expected
    assert new_state == {**digest.state(api), "pending": prev["pending"]}


def test_spec_prs_only_without_prev_shows_full_text_and_saves_no_state(tmp_path):
    kind, text, new_state = digest.digest(spec_prs_api(tmp_path), None, NOW)
    assert kind == "partial"
    expected = [UNREADABLE_PRS_LINE if line.startswith("*Open spec PRs*") else line
                for line in open(os.path.join(FIXTURES, "digest.golden.txt")).read().splitlines()]
    assert text.splitlines() == expected
    assert new_state is None


def test_cli_spec_prs_only_writes_partial_mode_and_state(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(digest, "clock", lambda: NOW)
    api = live_api(tmp_path, {**LIVE, "source_problems": [SPEC_PRS]})
    prev_state = week_before(digest.state(digest.load(API)))
    prev, out, mode = tmp_path / "prev.json", tmp_path / "state.json", tmp_path / "mode.txt"
    prev.write_text(json.dumps(prev_state))
    cli.main(["digest", "--api", str(api), "--prev", str(prev), "--state-out", str(out), "--mode-out", str(mode)])
    assert "*Clients vs" in capsys.readouterr().out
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
    assert "*Open spec PRs*: 21" not in text and "open spec PRs 22 → 21" not in text
    assert "• EIP-8141 Considered → Scheduled" in text
    assert new_state == {**digest.state(api), "cells": prev["cells"], "newest_release": prev["newest_release"],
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
