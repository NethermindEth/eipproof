import io
import urllib.error

import pytest

from eipproof import digest, digestcheck

RUN = {"simulator": "eels/consume-engine", "release": "tests-hegota-devnet@v1.0.0", "ntests": 10, "fails": 2, "complete": True,
       "url": "https://hive.ethpandaops.io/hegota/suite.html?suiteid=r.json&suitename=eels%2Fconsume-engine"}
RESULTS = {"tests/bogota/eip8141_frames/test_a.py::test_bad[x]": False, "tests/bogota/eip8141_frames/test_a.py::test_bad[y]": False,
           "tests/bogota/eip8141_frames/test_a.py::test_ok[z]": True}
REPRODUCE = "<https://nethermindeth.github.io/eipproof/client-reth.html#reproduce|reproduce>"
TEXT = f"""*<https://nethermindeth.github.io/eipproof/client-reth.html|Reth>*: <https://hive.ethpandaops.io/hegota/suite.html?suiteid=r.json|2 engine> · {REPRODUCE}
_engine failures:_ EIP-8141 `test_bad` 2
"""


def fake_api():
    clients = {c: {"cells": [], "runs": []} for c in digest.config.CLIENTS}
    clients["reth"]["runs"] = [{**RUN, "reproduce": {"command": "./hive", "group": {}}}]
    return {"clients": clients, "eips": {"newest_release": RUN["release"]}}


def stub(monkeypatch, failed):
    monkeypatch.setattr(digestcheck, "result_doc", lambda run, cache: (RESULTS, "ethpandaops/reth:hegota-devnet-1-linux-amd64", (failed, 10)))
    monkeypatch.setattr(digestcheck, "run_simlog", lambda run: "r.log")
    monkeypatch.setattr(digestcheck.sources, "hive_simlog_head", lambda log: "fixtures release: tests-hegota-devnet@v1.0.0")


def test_counts_and_groups_that_match_hive_pass(monkeypatch, capsys):
    stub(monkeypatch, 2)
    report = digestcheck.Report()
    digestcheck.check_clients(TEXT, fake_api(), report, {})
    out = capsys.readouterr().out
    assert report.failures == 0
    assert "ok   reth engine: digest 2 failed, hive result JSON 2/10 (r.json)" in out
    assert "ok   reth engine link: https://hive.ethpandaops.io/hegota/suite.html?suiteid=r.json" in out
    assert "ok   reth group: EIP-8141 test_bad: digest 2, hive result JSON 2" in out
    assert "ok   reth reproduce: https://nethermindeth.github.io/eipproof/client-reth.html#reproduce, API command: True" in out


def test_a_reproduce_link_without_a_command_in_the_api_fails(monkeypatch, capsys):
    stub(monkeypatch, 2)
    api = fake_api()
    del api["clients"]["reth"]["runs"][0]["reproduce"]
    report = digestcheck.Report()
    digestcheck.check_clients(TEXT, api, report, {})
    assert report.failures == 1 and "FAIL reth reproduce: " in capsys.readouterr().out


def test_a_count_that_differs_from_hive_fails(monkeypatch, capsys):
    stub(monkeypatch, 3)
    report = digestcheck.Report()
    digestcheck.check_clients(TEXT, fake_api(), report, {})
    assert report.failures == 1
    assert "FAIL reth engine: digest 2 failed, hive result JSON 3/10" in capsys.readouterr().out


def test_more_groups_and_an_unknown_part_are_checked(monkeypatch, capsys):
    stub(monkeypatch, 2)
    report = digestcheck.Report()
    text = TEXT.replace("|2 engine>", "|2 engine> · 0 rlp · rlp maybe").replace("`test_bad` 2", "`test_bad` 2 · <https://x|0 more>")
    api = fake_api()
    api["clients"]["reth"]["runs"].append({**RUN, "simulator": "eels/consume-rlp", "fails": 0})
    digestcheck.check_clients(text, api, report, {})
    out = capsys.readouterr().out
    assert "ok   reth more groups: digest 0, hive result JSON 0" in out
    assert "FAIL reth result: unrecognised part 'rlp maybe'" in out
    assert report.failures == 2


def test_a_line_with_an_unrecognised_number_fails():
    report = digestcheck.Report()
    text = TEXT + "*Devnet*: images under test: hegota-devnet-1\nHegotá weekly · 2026-12-28\n• Reth: 5 regressions since Monday\n_Left out to fit Slack: spec commits after 3; <https://x|see the site>._\n"
    digestcheck.check_unrecognised(text, report)
    assert report.failures == 1


def test_every_line_of_the_goldens_is_recognised():
    import glob
    import os
    report = digestcheck.Report()
    paths = glob.glob(os.path.join(os.path.dirname(__file__), "fixtures", "digest*.golden.txt"))
    assert len([p for p in paths if p.endswith(".blocks.golden.txt")]) >= 7
    for path in sorted(paths):
        digestcheck.check_unrecognised(open(path).read(), report)
    assert report.failures == 0


def test_stage_line_items_are_parsed(monkeypatch):
    seen = []
    monkeypatch.setattr(digestcheck, "check_stage_move", lambda repo, ref, eip, move, commit, report: seen.append((eip, move, commit)))
    line = "• Stage Considered → Scheduled, by EIP-8081 commit: <https://github.com/ethereum/EIPs/commit/c4f09a4f00|EIP-8483>, EIP-7851"
    m = digestcheck.STAGE.match(line)
    digestcheck.check_stage_line(None, "abc", m.group(1), m.group(2), digestcheck.Report())
    assert seen == [("8483", "Considered → Scheduled", "c4f09a4f00"), ("7851", "Considered → Scheduled", None)]


META = "## Scheduled for Inclusion\n- EIP-8141\n- EIP-8015\n## Considered for Inclusion\n- EIP-7906\n- EIP-8250\n## Declined for Inclusion\n- EIP-7851\n"
SNAP_API = {"eips": {"snapshot": "2026-12-28T23:51:04Z", "newest_release": RUN["release"], "eips": []}, "clients": {}}
RELEASE_URL = "https://github.com/ethereum/execution-specs/releases/tag/tests-hegota-devnet%40v1.0.0"


def stub_eips(monkeypatch, meta=META):
    monkeypatch.setattr(digestcheck.sources, "ensure_repo", lambda *a: "repo")
    monkeypatch.setattr(digestcheck.sources, "git", lambda repo, *args: meta if args[0] == "show" else "")


def test_scope_line_is_checked_against_the_meta_eip(monkeypatch, capsys):
    stub_eips(monkeypatch)
    report = digestcheck.Report()
    digestcheck.check_scope("*Scheduled*: EIP-8015, EIP-8141 · <https://x|2 Considered>\n", {"eips": {"meta": {"head": "abc"}}}, report)
    digestcheck.check_scope("*Scheduled*: EIP-8141 · <https://x|3 Considered>\n", {"eips": {"meta": {"head": "abc"}}}, report)
    out = capsys.readouterr().out
    assert "ok   scheduled EIPs: digest 8015, 8141, EIP-8081 at abc 8015, 8141" in out
    assert "FAIL scheduled EIPs: digest 8141" in out and "FAIL considered EIPs: digest 3, EIP-8081 at abc 2" in out
    assert report.failures == 2


def test_release_dates_are_checked_against_github_releases(monkeypatch, capsys):
    monkeypatch.setattr(digestcheck, "github_releases", lambda: {"tests-hegota-devnet@v1.0.0": {"created_at": "2026-12-21T23:56:22Z", "published_at": "2026-12-22T00:49:49Z"}})
    span = digest.window(SNAP_API)
    report = digestcheck.Report()
    shown = digestcheck.check_recent_releases("tests-hegota-devnet", f"<{RELEASE_URL}|v1.0.0> 2026-12-21 · v0.9.0 2026-12-20 · v1.0.0 2026-12-22", span, report)
    out = capsys.readouterr().out
    assert shown == {"tests-hegota-devnet@v1.0.0", "tests-hegota-devnet@v0.9.0"}
    assert "FAIL release tests-hegota-devnet@v1.0.0: digest 2026-12-21" in out and "ok   release tests-hegota-devnet@v1.0.0 link" in out
    assert "FAIL release tests-hegota-devnet@v0.9.0" in out and "ok   release tests-hegota-devnet@v1.0.0: digest 2026-12-22" in out
    assert report.failures == 2


def test_dated_section_compares_with_primary_sources_and_rejects_unknown_lines(monkeypatch, capsys):
    stub_eips(monkeypatch)
    monkeypatch.setattr(digestcheck, "github_releases", lambda: {"tests-hegota-devnet@v1.0.0": {"created_at": "x", "published_at": "2026-12-22T00:49:49Z"},
                                                                 "tests-hegota-devnet@v0.1.0": {"created_at": "x", "published_at": "2026-12-11T20:56:49Z"}})
    monkeypatch.setattr(digestcheck, "stage_history", lambda repo, ref: [("c4f09a4fa8", "2026-12-11T10:12:48Z", {"8141": ["Scheduled"], "8015": ["Scheduled"]})])
    api = {**SNAP_API, "eips": {**SNAP_API["eips"], "eips": [{"eip": "8141"}, {"eip": "8015"}]}}
    text = ("*Last 28 days*:\n"
            f"• Test releases tests-hegota-devnet: <{RELEASE_URL}|v1.0.0> 2026-12-22\n"
            "• 2026-12-11 <https://github.com/ethereum/EIPs/commit/c4f09a4fa8|EIP-8081 commit>: EIP-8015, EIP-8141 → Scheduled\n"
            "• Reth fixed 5 tests\n"
            "*Failed tests*, newest hive run of each simulator, on v1.0.0:\n")
    report = digestcheck.Report()
    digestcheck.check_recent(text, api, report)
    out = capsys.readouterr().out
    assert "ok   EIP-8015 stage move" in out and "ok   EIP-8141 stage move" in out and "ok   stage moves in window" in out
    assert "FAIL dated change: unrecognised line '• Reth fixed 5 tests'" in out
    assert "FAIL test releases in window: digest ['tests-hegota-devnet@v1.0.0'], GitHub releases ['tests-hegota-devnet@v0.1.0', 'tests-hegota-devnet@v1.0.0']" in out
    assert report.failures == 2


def test_new_line_types_are_recognised_and_a_stray_number_is_not():
    report = digestcheck.Report()
    lines = ["*Last 28 days*:", "• 2026-12-26 EIP-8483 spec: <https://github.com/ethereum/EIPs/commit/7107043e22|Update EIP-8483: x>",
             "• 20 runs: test count changed", "_Changes since 2026-12-21 left out to fit Slack (60 lines)._",
             "• EIP-8565 dropped from the fork by EIP-8081, 2026-12-13", "• Test releases tests-hegota-devnet: v1.0.0 2026-12-21",
             "*Scheduled*: EIP-8141 · <https://x|19 Considered>", "• Stage commits: <https://github.com/ethereum/EIPs/commits/master/EIPS/eip-8081.md|EIP-8081 log>"]
    digestcheck.check_unrecognised("\n".join(lines) + "\n*Scheduled*: EIP-8141 and 3 more\n", report)
    assert report.failures == 1


PAYLOAD = __import__("os").path.join(__import__("os").path.dirname(__file__), "fixtures", "digest-first.payload.golden.json")


def test_the_golden_payload_keeps_every_slack_limit(capsys):
    import json
    report = digestcheck.Report()
    digestcheck.check_payload(json.load(open(PAYLOAD)), report)
    out = capsys.readouterr().out
    assert report.failures == 0
    assert "ok   block count: 10 of at most 50" in out and "ok   visible length: " in out and "ok   section 1: " in out


def test_a_payload_over_a_slack_limit_fails(capsys):
    import json
    payload = json.load(open(PAYLOAD))
    payload["blocks"][0]["text"]["text"] = "H" * 151
    payload["blocks"][1]["text"]["text"] = "x" * 3001
    payload["blocks"][2]["expand"] = False
    payload["text"] += " <https://x|y>"
    report = digestcheck.Report()
    digestcheck.check_payload(payload, report)
    out = capsys.readouterr().out
    assert "FAIL header block: 151 of at most 150" in out and "FAIL section 1: 3001 of at most 3000" in out
    assert "FAIL section 2: " in out and "FAIL notification without URLs" in out and "FAIL visible length" in out
    assert report.failures == 5


def test_read_digest_takes_a_payload_or_a_text(tmp_path):
    text, payload = digestcheck.read_digest(PAYLOAD)
    assert payload["text"].startswith("Hegotá weekly · ") and text == digest.preview(payload["blocks"])
    (tmp_path / "d.txt").write_text("Hegotá weekly · 2026-12-28\n")
    assert digestcheck.read_digest(str(tmp_path / "d.txt")) == ("Hegotá weekly · 2026-12-28\n", None)


def test_notification_counts_are_checked_and_a_stray_number_fails(monkeypatch, capsys):
    stub(monkeypatch, 2)
    monkeypatch.setattr(digestcheck.sources, "remote_tags", lambda repo: ["tests-hegota-devnet@v1.0.0"])
    monkeypatch.setattr(digestcheck.index, "newest_release", lambda tags: tags[0])
    api = fake_api()
    api["eips"]["snapshot"] = "2026-12-28T23:51:04Z"
    report = digestcheck.Report()
    digestcheck.check_notification("Hegotá weekly · 2026-12-28 · tests-hegota-devnet@v1.0.0 · failing: Reth 2 engine · 4 things", api, report, {})
    out = capsys.readouterr().out
    assert "ok   notification day" in out and "ok   notification release" in out and "ok   reth engine: digest 2 failed" in out
    assert "FAIL notification: unrecognised part '4 things'" in out
    assert report.failures == 1


def test_header_day_and_devnet_links_are_checked(monkeypatch, capsys):
    monkeypatch.setattr(digestcheck, "github_releases", lambda: {RUN["release"]: {"body": "devnet hegota-devnet-1, tracker https://github.com/ethereum/execution-specs/issues/4191"}})
    api = {"eips": {"snapshot": "2026-12-28T23:51:04Z", "newest_release": RUN["release"]}}
    text = ("Hegotá weekly · 2026-12-29\n*Devnet*: <https://notes.ethereum.org/@ethpandaops/hegota-devnet-1|hegota-devnet-1 spec> · images under test: hegota-devnet-1"
            " · <https://github.com/ethereum/execution-specs/issues/4192|test release tracker>\n")
    report = digestcheck.Report()
    digestcheck.check_header(text, api, report)
    digestcheck.check_devnet_links(text, api, report)
    out = capsys.readouterr().out
    assert "FAIL snapshot day: digest 2026-12-29" in out and "ok   devnet spec: hegota-devnet-1" in out
    assert "FAIL test release tracker: https://github.com/ethereum/execution-specs/issues/4192" in out
    assert digestcheck.IMAGES.match(text.splitlines()[1]).group(1) == "hegota-devnet-1"
    assert report.failures == 2


def test_checker_finds_missing_decline_even_without_a_tracked_row(monkeypatch, capsys):
    stub_eips(monkeypatch)
    before = "## Scheduled for Inclusion\n* EIP-7805\n## Proposed for Inclusion\n* EIP-8365"
    after = "## Scheduled for Inclusion\n* EIP-8365\n## Declined for Inclusion\n* EIP-7805"
    history = "c4f09a4fa8\t2026-12-11T10:12:48Z\n25b1952395\t2026-11-18T12:00:00Z"
    monkeypatch.setattr(digestcheck.sources, "git", lambda repo, op, ref, *args: history if op == "log" else after if ref.startswith("c4f") else before)
    prefix = "*Since 2026-12-08*:\n• 2026-12-11 <https://github.com/ethereum/EIPs/commit/c4f09a4fa8|EIP-8081 commit>: "
    report = digestcheck.Report()
    digestcheck.check_weekly_moves(prefix + "EIP-8365 → Scheduled", SNAP_API, report, None)
    assert report.failures and "EIP-7805 Scheduled → Declined" in capsys.readouterr().out
    report = digestcheck.Report()
    digestcheck.check_weekly_moves(prefix + "EIP-7805 Scheduled → Declined; EIP-8365 Proposed → Scheduled", SNAP_API, report, None)
    assert not report.failures


def test_unavailable_notice_requires_explicit_opt_in(tmp_path, monkeypatch):
    payload = tmp_path / "payload.json"
    digest.write_json(payload, digest.failed_post("digest could not be built from the site data")["payload"])
    monkeypatch.setattr(digestcheck, "status_of", lambda url: 200)
    args = [str(payload), "--api", str(tmp_path)]
    assert digestcheck.main(args) == 1
    assert digestcheck.main(args + ["--allow-unavailable"]) == 0


def test_checker_compares_old_run_totals_against_hive(monkeypatch):
    stub(monkeypatch, 2)
    api = fake_api()
    api["eips"]["newest_release"] = "tests-hegota-devnet@v1.0.1"
    api["clients"]["besu"]["runs"] = [{**RUN, "ntests": 20}]
    monkeypatch.setattr(digestcheck, "result_doc", lambda r, cache: (None, None, (2, r["ntests"])))
    line = 'Reth ran fewer tests: <https://example.org/?suiteid=r.json|2 engine (v1.0.0) (10 of 20 tests)>'
    for value, expected in [(line, 0), (line.replace("20 tests", "21 tests"), 1), (line.replace("10 of", "9 of"), 1)]:
        report = digestcheck.Report()
        digestcheck.check_clients(value, api, report, {})
        assert report.failures == expected


def test_digestcheck_reads_public_releases_without_login(tmp_path, monkeypatch, capsys):
    import io
    for name in ("HOME", "GH_CONFIG_DIR"):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name, str(tmp_path / name))
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    calls = []

    def public_data(request, timeout):
        calls.append(request.full_url)
        assert not request.has_header("Authorization")
        if len(calls) == 1:
            raise TimeoutError()
        return io.BytesIO(b'[{"tag_name":"tests-hegota-devnet@v1.0.0","body":"hegota-devnet-1"}]')

    monkeypatch.setattr(digestcheck.urllib.request, "urlopen", public_data)
    monkeypatch.setattr(digestcheck.sources.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(digestcheck, "status_of", lambda url: 200)
    monkeypatch.setattr(digest, "load", lambda src: SNAP_API)
    text = tmp_path / "digest"
    text.write_text("*Devnet*: <https://notes.ethereum.org/@ethpandaops/hegota-devnet-1|hegota-devnet-1 spec>\n")
    digestcheck.github_releases.cache_clear()
    assert digestcheck.main([str(text), "--api", str(tmp_path)]) == 0
    assert calls == ["https://api.github.com/repos/ethereum/execution-specs/releases?per_page=100&page=1"] * 2
    assert "ok   devnet spec" in capsys.readouterr().out
    digestcheck.github_releases.cache_clear()


def test_rotated_listing_and_network_errors_are_not_failed_claims(monkeypatch, capsys):
    monkeypatch.setattr(digestcheck, "result_doc", lambda run, cache: (RESULTS, None, (2, 10)))
    monkeypatch.setattr(digestcheck, "listing_by_file", lambda: {})
    report = digestcheck.Report()
    digestcheck.check_count(fake_api(), "reth", "engine", 2, 10, report, {})
    monkeypatch.setattr(digestcheck.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(digestcheck, "status_of", lambda url: 503)
    digestcheck.check_links(TEXT, report)
    assert report.result() == 2
    out = capsys.readouterr().out
    assert "could not check reth engine release" in out and "could not check link" in out and "0 failed" in out


def test_link_checks_back_off_only_for_transient_failures(monkeypatch):
    for code, result, waits in [(503, 0, [1, 2]), (408, 0, [1, 2]), (429, 0, [1, 2]), ("timeout", 0, [1, 2]),
                                (403, 2, []), (404, 1, [])]:
        delays = []
        responses = iter([code, code, 200])
        monkeypatch.setattr(digestcheck.time, "sleep", delays.append)
        monkeypatch.setattr(digestcheck, "status_of", lambda url: next(responses))
        report = digestcheck.Report()
        digestcheck.check_links("<https://example.org|site>", report)
        assert delays == waits and report.result() == result


def test_recent_section_keeps_spec_commits_after_stage_warning():
    head = "*Last 28 days*:"
    spec = "• 2026-12-28 EIP-7851 spec: <https://github.com/ethereum/EIPs/commit/abc123|Update EIP-7851>"
    more = "• <https://example.org|4 more spec commits>"
    text = "\n".join([head, digest.NO_MOVES, spec, more, "*Failed tests*", "• other"])
    assert digestcheck.recent_section(text) == (head, [spec, more])


def test_a_site_link_with_an_anchor_needs_that_id_on_the_page(monkeypatch, capsys):
    monkeypatch.setattr(digestcheck, "status_of", lambda url: 200)
    pages = {"https://nethermindeth.github.io/eipproof/client-reth.html": frozenset({"next", "reproduce"}),
             "https://nethermindeth.github.io/eipproof/client-besu.html": frozenset({"next"})}
    monkeypatch.setattr(digestcheck, "page_ids", pages.__getitem__)
    report = digestcheck.Report()
    digestcheck.check_links(f"{REPRODUCE} <https://nethermindeth.github.io/eipproof/client-besu.html#reproduce|reproduce> "
                            "<https://github.com/ethereum/EIPs/pull/1#issuecomment-2|comment>", report)
    out = capsys.readouterr().out
    assert "ok   anchor: #reproduce on https://nethermindeth.github.io/eipproof/client-reth.html" in out
    assert "FAIL anchor: #reproduce on https://nethermindeth.github.io/eipproof/client-besu.html" in out
    assert report.failures == 1


def test_anchors_are_read_from_the_local_site_of_a_local_api(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(digestcheck, "status_of", lambda url: 200)
    (tmp_path / "api").mkdir()
    (tmp_path / "client-reth.html").write_text('<section id="reproduce"></section>')
    (tmp_path / "client-besu.html").write_text('<section id="next"></section>')
    report = digestcheck.Report()
    digestcheck.check_links(f"{REPRODUCE} <https://nethermindeth.github.io/eipproof/client-besu.html#reproduce|reproduce>",
                            report, digestcheck.local_site(str(tmp_path / "api")))
    out = capsys.readouterr().out
    assert f"ok   anchor: #reproduce on https://nethermindeth.github.io/eipproof/client-reth.html in {tmp_path}" in out
    assert "FAIL anchor: #reproduce on https://nethermindeth.github.io/eipproof/client-besu.html" in out
    assert report.failures == 1
    assert digestcheck.local_site("https://nethermindeth.github.io/eipproof/api") is None


class ServedPage(io.BytesIO):
    status = 200


@pytest.fixture
def pages(monkeypatch):
    reads, delays = {}, []

    def serve(responses):
        def urlopen(request, timeout):
            outcomes = responses[request.full_url]
            reads[request.full_url] = reads.get(request.full_url, 0) + 1
            outcome = outcomes[min(reads[request.full_url], len(outcomes)) - 1]
            if isinstance(outcome, Exception):
                raise outcome
            return ServedPage(outcome.encode())
        monkeypatch.setattr(digestcheck.urllib.request, "urlopen", urlopen)
        return delays

    monkeypatch.setattr(digestcheck, "status_of", lambda url: 200)
    monkeypatch.setattr(digestcheck.time, "sleep", delays.append)
    digestcheck.page_ids.cache_clear()
    yield serve
    digestcheck.page_ids.cache_clear()


RETH_PAGE = "https://nethermindeth.github.io/eipproof/client-reth.html"
BESU_PAGE = "https://nethermindeth.github.io/eipproof/client-besu.html"


def unavailable(url):
    return urllib.error.HTTPError(url, 503, "Service Unavailable", {}, None)


def test_an_anchor_page_is_read_again_after_a_transient_failure(pages, capsys):
    delays = pages({RETH_PAGE: [TimeoutError("timed out"), '<section id="reproduce"></section>']})
    report = digestcheck.Report()
    digestcheck.check_links(REPRODUCE, report)
    assert f"ok   anchor: #reproduce on {RETH_PAGE}" in capsys.readouterr().out
    assert (report.failures, report.unchecked, delays) == (0, 0, [1])


def test_an_unreadable_anchor_page_is_not_checked_and_later_links_are(pages, capsys):
    delays = pages({BESU_PAGE: [unavailable(BESU_PAGE)] * 3 + ['<section id="next"></section>'],
                    RETH_PAGE: ['<section id="reproduce"></section>']})
    text = f"<{BESU_PAGE}#next|next> {REPRODUCE}"
    report = digestcheck.Report()
    digestcheck.check_links(text, report)
    out = capsys.readouterr().out
    assert f"could not check anchor: #next on 503 {BESU_PAGE}" in out
    assert f"ok   anchor: #reproduce on {RETH_PAGE}" in out
    assert (report.failures, report.unchecked, delays) == (0, 1, [1, 2])
    digestcheck.check_links(text, report)
    assert f"ok   anchor: #next on {BESU_PAGE}" in capsys.readouterr().out


def test_a_read_page_without_the_anchor_is_a_failed_check(pages, capsys):
    pages({RETH_PAGE: ['<section id="next"></section>']})
    report = digestcheck.Report()
    digestcheck.check_links(REPRODUCE, report)
    assert f"FAIL anchor: #reproduce on {RETH_PAGE}" in capsys.readouterr().out
    assert (report.failures, report.unchecked) == (1, 0)


SPEC_PY = 'ref_spec_8141 = ReferenceSpec("EIPS/eip-8141.md", "' + "b" * 40 + '")\n'
EIP_LOG = "".join(f"\x00{sha}\t{date}\n\n:100644 100644 {'0' * 40} {blob} M\tEIPS/eip-8141.md\n" for sha, date, blob in [
    ("4" * 40, "2026-12-24T00:00:00Z", "d" * 40), ("3" * 40, "2026-12-22T00:00:00Z", "c" * 40),
    ("2" * 40, "2026-12-20T00:00:00Z", "b" * 40), ("1" * 40, "2026-12-10T00:00:00Z", "a" * 40)])


def fake_repos(monkeypatch, subjects=None):
    def git(repo, *args):
        if args[0] == "ls-tree":
            return "tests/bogota/eip8141_frame_transactions\ntests/bogota/__init__.py\n"
        if args[0] == "show":
            return SPEC_PY
        if args[:2] == ("log", "-1") and args[2] == "--format=%cI":
            return "2026-12-21T23:56:22Z\n"
        if args[:2] == ("log", "-1") and args[2] == "--format=%s%x09%cI":
            return f"{(subjects or {}).get(args[3], 'Update EIP-8141: x')}\t2026-12-24T00:00:00Z\n"
        if args[:2] == ("log", "-1"):
            return args[3] + "\n"
        return EIP_LOG
    monkeypatch.setattr(digestcheck.sources, "ensure_repo", lambda *a: "repo")
    monkeypatch.setattr(digestcheck.sources, "git", git)


def test_spec_commits_after_the_pinned_version_come_from_the_release_and_the_eip_history(monkeypatch):
    fake_repos(monkeypatch)
    assert digestcheck.commits_after_tested_versions("repo", "tests-hegota-devnet@v1.0.0") == {"8141": ["4" * 40, "3" * 40]}


@pytest.mark.parametrize("more, label, failures", [(1, "", 0), (2, "", 1), (1, " (Declined)", 2)])
def test_spec_commit_section_is_checked_against_the_release_pins(monkeypatch, capsys, more, label, failures):
    fake_repos(monkeypatch)
    monkeypatch.setattr(digestcheck, "meta_ref", lambda repo, api: "abc")
    monkeypatch.setattr(digestcheck, "meta_stage", lambda repo, ref, eip: "Scheduled")
    text = (f"*Spec commits not in tests v1.0.0*: EIP-8141{label}\n"
            f"• 2026-12-24 EIP-8141{label} spec: <https://github.com/ethereum/EIPs/commit/4444444444|Update EIP-8141: x>\n"
            f"• <https://nethermindeth.github.io/eipproof/changes.html|{more} more spec commit{'s' if more > 1 else ''}>\n")
    report = digestcheck.Report()
    digestcheck.check_untested(text, SNAP_API, report, None)
    out = capsys.readouterr().out
    assert "ok   EIP-8141 spec commit not in tests" in out and "spec commits not in tests: digest 1 shown + " in out
    assert report.failures == failures


@pytest.mark.parametrize("note, failures", [("_Not in the site API: test release publish dates_\n", 0), ("_releases.json could not be read._\n", 0), ("", 1)])
def test_releases_left_out_by_the_digest_are_only_accepted_when_it_says_so(monkeypatch, capsys, note, failures):
    stub_eips(monkeypatch)
    monkeypatch.setattr(digestcheck, "github_releases", lambda: {"tests-hegota-devnet@v1.0.0": {"published_at": "2026-12-22T00:49:49Z"}})
    monkeypatch.setattr(digestcheck, "stage_history", lambda repo, ref: [])
    report = digestcheck.Report()
    digestcheck.check_recent(f"*Last 28 days*:\n{note}*Failed tests*, newest hive run of each simulator, on v1.0.0:\n", SNAP_API, report)
    assert report.failures == failures
    assert ("note test releases in window: the digest says the site API lacks them" in capsys.readouterr().out) == (not failures)
