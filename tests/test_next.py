import copy
import html as htmllib
import re

from eipproof import build, cli, config, render

SNAP = build.load_snapshot(f"{cli.ROOT}/snapshots/2026-11-03.json")
NEWEST = SNAP["newest_release"]
OLDER = "tests-bogota-devnet@v1.1.1"


def sim_row(sim, ntests=100, fails=0, release=NEWEST, end="2026-11-03T03:00:00Z", timeout=False, file=None):
    return {"simulator": sim, "start": "2026-11-03T02:00:00Z", "end": end, "ntests": ntests, "fails": fails, "timeout": timeout,
            "release": release, "file": file or f"{sim[-5:]}.json", "url": f"https://hive/{sim[-5:]}"}


def snap_with(client, rows, results=None):
    snap = copy.deepcopy(SNAP)
    snap["simulator_runs"] = {c: [] for c in config.CLIENTS}
    snap["simulator_runs"][client] = rows
    if results is not None:
        run = snap["runs"][client]
        run.update({"results": results, "fails": sum(1 for p in results.values() if not p), "ntests": len(results), "release": NEWEST})
        rows[0].update({k: run[k] for k in ("file", "fails", "ntests")})
    return snap


def text(fragment):
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def next_text(client, snap, items=()):
    return text(render.next_html(client, snap, list(items)))


def test_failures_only_in_untracked_eips_are_grouped():
    results = {"tests/prague/eip9999_other/test_x.py::test_thing[fork_Bogota-a]": False,
               "tests/prague/eip9999_other/test_x.py::test_thing[fork_Bogota-b]": False,
               "tests/bogota/eip8141_frame_transactions/test_y.py::test_ok[fork_Bogota]": True}
    snap = snap_with("reth", [sim_row("eels/consume-engine")], results)
    out = next_text("reth", snap)
    assert "consume-engine 2 failed of 3" in out
    assert "EIP-9999 not tracked here test_thing 2 failed" in out
    assert "Nothing to fix" not in out


def test_failures_only_in_enginex_point_to_the_hive_run():
    snap = snap_with("reth", [sim_row("eels/consume-engine"), sim_row("eels/consume-enginex", fails=439, ntests=900)])
    html = render.next_html("reth", snap, [])
    out = text(html)
    assert "consume-enginex 439 failed of 900" in out
    assert "consume-enginex: the failed tests are listed in the hive run" in out
    assert 'href="https://hive/ginex"' in html
    assert "Nothing to fix" not in out
    card = text(render.landing_card(snap))
    assert "Reth consume-engine 0 failed of 100 · consume-enginex 439 failed of 900" in card


def test_clean_client_says_nothing_to_fix():
    snap = snap_with("nethermind", [sim_row("eels/consume-engine"), sim_row("eels/consume-rlp", ntests=50)])
    out = next_text("nethermind", snap)
    assert f"Nothing to fix: 0 failed in consume-engine, consume-rlp on {NEWEST}." in out
    assert "consume-wirex no run in hive" in out


def test_missing_run_is_said_in_words():
    snap = snap_with("besu", [])
    out = next_text("besu", snap)
    for sim in config.SIMULATORS:
        assert f"{render.sim_label(sim)} no run in hive" in out
    assert "0 failed" not in out and "Nothing to fix" not in out
    assert "Besu" not in text(render.landing_card(snap))


def test_older_release_and_incomplete_runs_are_said_in_words():
    snap = snap_with("go-ethereum",
                     [sim_row("eels/consume-engine", release=OLDER), sim_row("eels/consume-rlp", end=""),
                      sim_row("eels/consume-wirex", ntests=0), sim_row("eels/consume-enginex", timeout=True, fails=3)])
    out = next_text("go-ethereum", snap)
    assert "consume-engine on older tests v1.1.1, not v2.0.0 ·" in out
    assert "consume-rlp did not complete, 100 tests ran" in out
    assert "consume-wirex no tests ran" in out
    assert "consume-enginex did not complete, 3 failed of 100 before it stopped" in out
    assert "0 failed" not in out and "Nothing to fix" not in out


def test_old_snapshot_without_new_fields_renders(tmp_path):
    cli.write_site(build.load_snapshot(f"{cli.ROOT}/snapshots/2026-11-03.json"), str(tmp_path))
    page = (tmp_path / "client-reth.html").read_text()
    out = text(page.split('<section id="next">', 1)[1].split("</section>", 1)[0])
    assert "consume-engine 49 failed of 34141" in out and "This snapshot has the eels/consume-engine run only." in out
    page = (tmp_path / "index.html").read_text()
    card = text(page.split('data-mark="fork-card">', 1)[1].split('<div class="tools">', 1)[0])
    assert card.startswith(f"newest tests {NEWEST} 2026-10-27 Scheduled 8141 Nethermind")
    assert all(f'class="k">{k}' not in page for k in ("devnet", "tracker", "stage moves"))


def test_landing_card_names_devnet_tracker_and_recent_stage_moves():
    snap = copy.deepcopy(SNAP)
    snap["release_notes"] = {"devnet": "bogota-devnet-2", "devnet_url": "https://notes/bogota-devnet-2", "tracker_url": None}
    snap["eips"]["8141"]["stage_commit"] = {"commit": "abc", "date": "2026-10-20T00:00:00Z", "subject": "Move 8141", "url": "https://c/abc"}
    snap["eips"]["7906"]["stage_commit"] = {"commit": "old", "date": "2026-09-01T00:00:00Z", "subject": "Old move", "url": "https://c/old"}
    html = render.landing_card(snap)
    out = text(html)
    assert "devnet bogota-devnet-2 · spec" in out and "tracker" not in out
    assert "EIP-8141 now Scheduled, 2026-10-20 Move 8141" in out and "Old move" not in out
    assert 'href="https://notes/bogota-devnet-2"' in html


def test_test_author_work_moves_to_a_closed_details():
    cells = render.cells_for(SNAP, [])
    delta = next(c for c in cells if c["client"] == "nethermind" and c["links"]["test"]["deltas"])
    _, items, _ = render.queue_html(SNAP, cells)
    mine = [it for it in items if "nethermind" in it["clients"]]
    assert any(it["kind"] == "open-delta" for it in mine), delta["eip"]
    page = render.client_page_html("nethermind", SNAP, cells, items)
    todo = page.split("<h2>To do", 1)[1].split("</section>", 1)[0]
    assert "eipproof prove" not in todo and "write tests" not in todo
    authors = page.split('<details class="box" id="authors">', 1)[1].split("</details>", 1)[0]
    assert "For test authors" in authors and "open" not in page.split('id="authors"', 1)[0][-20:]
    check = text(page.split("Check your implementation against", 1)[1].split("</ul>", 1)[0])
    assert check.startswith("spec changes the tests do not cover yet EIP-") and "diff" in check
