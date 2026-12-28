from eipproof import digest, digestcheck

RUN = {"simulator": "eels/consume-engine", "release": "tests-hegota-devnet@v1.0.0", "ntests": 10, "fails": 2, "complete": True,
       "url": "https://hive.ethpandaops.io/hegota/suite.html?suiteid=r.json&suitename=eels%2Fconsume-engine"}
RESULTS = {"tests/bogota/eip8141_frames/test_a.py::test_bad[x]": False, "tests/bogota/eip8141_frames/test_a.py::test_bad[y]": False,
           "tests/bogota/eip8141_frames/test_a.py::test_ok[z]": True}
TEXT = """*<https://nethermindeth.github.io/eipproof/client-reth.html|Reth>*: <https://hive.ethpandaops.io/hegota/suite.html?suiteid=r.json|2 engine>
_engine failures:_ EIP-8141 `test_bad` 2
*Reproduce*: hive command on the page of <https://nethermindeth.github.io/eipproof/client-reth.html#reproduce|Reth>
"""


def fake_api():
    clients = {c: {"cells": [], "runs": []} for c in digest.config.CLIENTS}
    clients["reth"]["runs"] = [RUN]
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
    text = TEXT + "*Devnet*: hive images under test: hegota-devnet-1\n• Reth: 5 regressions since Monday\n_Left out to fit Slack: spec commits after 3; <https://x|see the site>._\n"
    digestcheck.check_unrecognised(text, report)
    assert report.failures == 1


def test_every_line_of_the_goldens_is_recognised():
    import glob
    import os
    report = digestcheck.Report()
    for path in sorted(glob.glob(os.path.join(os.path.dirname(__file__), "fixtures", "digest*.golden.txt"))):
        digestcheck.check_unrecognised(open(path).read(), report)
    assert report.failures == 0


def test_stage_line_items_are_parsed(monkeypatch):
    seen = []
    monkeypatch.setattr(digestcheck, "check_stage_move", lambda repo, eip, move, commit, report: seen.append((eip, move, commit)))
    line = "• Stage Considered → Scheduled, by EIP-8081 commit: <https://github.com/ethereum/EIPs/commit/c4f09a4f00|EIP-8483>, EIP-7851"
    m = digestcheck.STAGE.match(line)
    digestcheck.check_stage_line(None, m.group(1), m.group(2), digestcheck.Report())
    assert seen == [("8483", "Considered → Scheduled", "c4f09a4f00"), ("7851", "Considered → Scheduled", None)]
