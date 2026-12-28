from eipproof import digest, digestcheck

RUN = {"simulator": "eels/consume-engine", "release": "tests-hegota-devnet@v1.0.0", "ntests": 10, "fails": 2, "complete": True,
       "url": "https://hive.ethpandaops.io/hegota/suite.html?suiteid=r.json&suitename=eels%2Fconsume-engine"}
RESULTS = {"tests/bogota/eip8141_frames/test_a.py::test_bad[x]": False, "tests/bogota/eip8141_frames/test_a.py::test_bad[y]": False,
           "tests/bogota/eip8141_frames/test_a.py::test_ok[z]": True}
TEXT = """*<https://nethermindeth.github.io/eipproof/client-reth.html|Reth>*
• engine: <https://hive.ethpandaops.io/hegota/suite.html?suiteid=r.json&amp;suitename=eels%2Fconsume-engine|2/10 failed>
_engine failures:_
• EIP-8141 `test_bad`: 2
*Reproduce*: no verified command yet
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
    assert "ok   reth engine: digest 2/10 failed, hive result JSON 2/10 (r.json)" in out
    assert "ok   reth group: EIP-8141 test_bad: digest 2, hive result JSON 2" in out


def test_a_count_that_differs_from_hive_fails(monkeypatch, capsys):
    stub(monkeypatch, 3)
    report = digestcheck.Report()
    digestcheck.check_clients(TEXT, fake_api(), report, {})
    assert report.failures == 1
    assert "FAIL reth engine: digest 2/10 failed, hive result JSON 3/10" in capsys.readouterr().out
