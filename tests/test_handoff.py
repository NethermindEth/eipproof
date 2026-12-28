import json
import os
import re
import subprocess
from datetime import datetime, timezone

import pytest

from eipproof import build, cli, codepr, config, handoff, impact, render

SNAP = os.path.join(cli.ROOT, "snapshots", "2026-11-03.json")


NOW = datetime(2026, 11, 5, tzinfo=timezone.utc)


def pull(number, title, state="open", merged_at=None, updated="2026-11-01T00:00:00Z"):
    return {"number": number, "title": title, "html_url": f"https://github.com/x/y/pull/{number}", "state": state, "draft": False,
            "created_at": "2026-10-01T00:00:00Z", "updated_at": updated, "merged_at": merged_at, "head": {"sha": f"{number:040d}"}}


def fake_pulls(repos):
    calls = []

    def fake(path):
        calls.append(path)
        m = re.match(r"repos/([^/]+/[^/]+)/pulls\?state=(\w+)&sort=updated&direction=desc&per_page=100&page=(\d+)$", path)
        assert m, path
        rows = repos.get(m.group(1))
        if isinstance(rows, Exception):
            raise rows
        rows = [r for r in rows or [] if (r["state"] == "open") == (m.group(2) == "open")]
        page = int(m.group(3))
        return rows[(page - 1) * 100:page * 100]

    return fake, calls


@pytest.fixture(autouse=True)
def fresh_listing(monkeypatch):
    monkeypatch.setattr(handoff, "LISTED", {})


def test_listing_is_fetched_once_per_day_across_forks(monkeypatch):
    fake, calls = fake_pulls({})
    monkeypatch.setattr(handoff.sources, "gh_api", fake)
    handoff.collect(["7906"], log=lambda *_: None, now=NOW)
    first = len(calls)
    handoff.collect(["8141"], log=lambda *_: None, now=NOW.replace(hour=5))
    assert len(calls) == first


def test_title_mention_needs_the_eip_word_and_exact_number():
    assert handoff.title_mentions("feat: implement EIP-7906 assertions", "7906")
    assert handoff.title_mentions("eip7906: opcodes", "7906")
    assert handoff.title_mentions("Bogota: EIP 7906 and EIP-8141", "8141")
    assert not handoff.title_mentions("EIP-79060 thing", "7906")
    assert not handoff.title_mentions("fix #7906 crash", "7906")
    assert not handoff.title_mentions("seip7906", "7906")


def test_collect_keeps_open_and_merged_client_prs_and_open_eels_prs(monkeypatch):
    fake, calls = fake_pulls({
        config.CLIENT_REPO["nethermind"]: [pull(3, "EIP-7906 opcodes"), pull(2, "EIP-7906 old", "closed", "2026-10-02T00:00:00Z"),
                                           pull(1, "EIP-7906 abandoned", "closed"), pull(4, "fix #7906 crash")],
        config.EELS_REPO: [pull(9, "feat(tests): EIP-8141 frames"), pull(8, "EIP-8141 merged", "closed", "2026-10-02T00:00:00Z")],
    })
    monkeypatch.setattr(handoff.sources, "gh_api", fake)
    out = handoff.collect(["7906", "8141"], log=lambda *_: None, now=NOW)
    nm = out["nethermind"]
    assert nm["state"] == "ok" and nm["repo"] == config.CLIENT_REPO["nethermind"]
    assert [(p["number"], p["state"]) for p in nm["eips"]["7906"]] == [(3, "open"), (2, "merged")]
    assert "8141" not in nm["eips"]
    assert [p["number"] for p in out["eels"]["eips"]["8141"]] == [9]
    assert not any(config.EELS_REPO in c and "state=closed" in c for c in calls)
    assert not any(c.startswith("search/") for c in calls)
    assert set(out) == {"eels", *config.CLIENTS}


def test_closed_listing_stops_at_the_merge_window(monkeypatch):
    recent = [pull(1000 + i, f"EIP-7906 r{i}", "closed", "2026-10-20T00:00:00Z", "2026-10-20T00:00:00Z") for i in range(150)]
    old = [pull(i, "EIP-7906 old", "closed", "2025-01-01T00:00:00Z", "2025-01-01T00:00:00Z") for i in range(300)]
    fake, calls = fake_pulls({config.CLIENT_REPO["reth"]: recent + old})
    monkeypatch.setattr(handoff.sources, "gh_api", fake)
    out = handoff.collect(["7906"], log=lambda *_: None, now=NOW)
    closed = [c for c in calls if config.CLIENT_REPO["reth"] in c and "state=closed" in c]
    assert len(closed) == 2
    assert len(out["reth"]["eips"]["7906"]) == 150 and out["reth"]["truncated"] is False
    assert out["reth"]["merged_since"] == "2026-09-06"


def test_failed_lookup_is_unreachable_not_empty(monkeypatch):
    fake, _ = fake_pulls({config.CLIENT_REPO["besu"]: subprocess.CalledProcessError(1, "gh")})
    monkeypatch.setattr(handoff.sources, "gh_api", fake)
    monkeypatch.setattr(handoff.sources.time, "sleep", lambda s: None)
    out = handoff.collect(["7906"], log=lambda *_: None, now=NOW)
    assert out["besu"]["state"] == "unreachable" and out["besu"]["eips"] == {}
    assert out["reth"]["state"] == "ok"


def test_listing_that_hits_the_page_cap_is_flagged(monkeypatch):
    def fake(path):
        return [pull(i, "EIP-7906 x") for i in range(100)]

    monkeypatch.setattr(handoff.sources, "gh_api", fake)
    out = handoff.collect(["7906"], log=lambda *_: None, now=NOW)
    assert out["go-ethereum"]["truncated"] is True


LINKED = {
    "eels": {"repo": config.EELS_REPO, "state": "ok", "truncated": False,
             "eips": {"7906": [{"number": 3999, "title": "feat(tests): EIP-7906 nonce changes", "url": "https://github.com/ethereum/execution-specs/pull/3999",
                                "state": "open", "draft": False, "created": "2026-11-01", "merged": None}]}},
    "nethermind": {"repo": config.CLIENT_REPO["nethermind"], "state": "ok", "truncated": False,
                   "eips": {"7906": [{"number": 14374, "title": "EIP-7906 refactor", "url": "https://github.com/NethermindEth/nethermind/pull/14374",
                                      "state": "merged", "draft": False, "created": "2026-10-20", "merged": "2026-10-27T00:00:00Z"}]}},
    "besu": {"repo": config.CLIENT_REPO["besu"], "state": "unreachable", "reason": "CalledProcessError", "eips": {}},
}


def snap_with(linked):
    snap = build.load_snapshot(SNAP)
    snap["source"] = "live"
    if linked is not None:
        snap["linked_prs"] = linked
    return snap


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    out = tmp_path_factory.mktemp("handoff")
    cells, _ = cli.write_site(snap_with(LINKED), str(out))
    return out, cells


def test_pending_prs_never_change_a_verdict():
    base = {(c["eip"], c["client"]): c["headline"] for c in render.cells_for(snap_with(None), cli.load_proofs())}
    linked = {(c["eip"], c["client"]): c["headline"] for c in render.cells_for(snap_with(LINKED), cli.load_proofs())}
    assert base == linked


def test_brief_json_exists_for_every_non_pass_cell_only(site):
    out, cells = site
    briefs = {p[:-5] for p in os.listdir(out / "api" / "brief")}
    assert briefs == {f'{c["eip"]}-{c["client"]}' for c in cells if c["headline"] != "pass"}
    assert briefs


def test_brief_carries_spec_diff_tests_and_client_prs(site):
    out, cells = site
    cell = next(c for c in cells if c["eip"] == "7906" and c["headline"] != "pass" and c["client"] == "besu")
    doc = json.loads((out / "api" / "brief" / "7906-besu.json").read_text())
    assert doc["eip"] == "7906" and doc["client"] == "besu" and doc["headline"] == cell["headline"]
    assert any(ch["url"].startswith("https://github.com/ethereum/EIPs/commit/9099f412") for ch in doc["spec"]["changes"])
    assert doc["tests"]["failed"] == cell["links"]["run"]["failed"]
    assert doc["client_prs"]["state"] == "unreachable"
    assert any(p["repo"] == config.EIPS_REPO and p["number"] == 12304 for p in doc["pending_spec"])
    assert any(p["repo"] == config.EELS_REPO and p["number"] == 3999 for p in doc["pending_spec"])
    assert doc["hints"]["state"] == "none"
    md = handoff.brief_markdown(doc)
    assert "EIP-7906" in md and "Besu" in md and "lookup failed" in md and "execution-specs/pull/3999" in md


def test_brief_never_links_to_an_action_that_opens_something(site):
    out, _ = site
    for name in os.listdir(out / "api" / "brief"):
        text = (out / "api" / "brief" / name).read_text()
        assert "/compare/" not in text and "/pull/new" not in text and "/issues/new" not in text


def test_drawer_has_brief_button_only_for_non_pass_cells(site):
    out, cells = site
    page = (out / "index.html").read_text()
    assert page.count("Copy implement brief") == sum(c["headline"] != "pass" for c in cells)
    assert page.count(">Copy as Markdown<") == len(cells)


def test_eip_page_lists_pending_spec_prs_and_client_prs_per_client(site):
    out, _ = site
    page = (out / "eip-7906.html").read_text()
    assert "EIPs#12304" in page
    assert "execution-specs/pull/3999" in page
    assert "nethermind/pull/14374" in page and "merged" in page
    assert re.search(r"Besu</[^>]+>.*?lookup failed", page, re.S)
    assert re.search(r"Geth</[^>]+>.*?not collected", page, re.S)


def test_old_snapshot_without_linked_prs_says_not_collected(tmp_path):
    cli.write_site(snap_with(None), str(tmp_path))
    page = (tmp_path / "eip-7906.html").read_text()
    assert "not collected in this snapshot" in page


def test_feed_shows_open_spec_prs_as_not_counted(site):
    out, _ = site
    page = (out / "changes.html").read_text()
    assert "EIPs#12304" in page and "execution-specs/pull/3999" in page and "not counted" in page
    doc = json.loads((out / "api" / "changes.json").read_text())
    assert all(r["commit"] for r in doc["changes"])
    assert any(p["number"] == 12304 for p in doc["pending"])


SPEC_NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
EARLIER = [{"number": 12304, "title": "Update EIP-7906", "url": "https://github.com/ethereum/EIPs/pull/12304", "merged": False}]
PULLS_URL = f"https://github.com/{config.EIPS_REPO}/pulls"


def specs_without_tests(monkeypatch, tmp_path, open_listing, eips=("7906",), data_dir=None):
    revision = {"commit": "a" * 40, "date": "2026-12-01T00:00:00Z", "subject": "Update EIP-7906", "blob": "b" * 40, "order": 0}
    monkeypatch.setattr(build.sources, "git", lambda repo, *args: "")
    monkeypatch.setattr(build.sources.time, "sleep", lambda s: None)
    monkeypatch.setattr(build, "eels_test_dirs", lambda repo, tag: {})
    monkeypatch.setattr(build.index, "meta_stages", lambda text: {eip: [config.TRACKED_STAGES[0]] for eip in eips})
    monkeypatch.setattr(build, "spec_revisions", lambda repo, eip: (f"EIPS/eip-{eip}.md", [revision]))
    monkeypatch.setattr(build.handoff, "list_prs", open_listing)
    logged = []
    specs = build.collect_specs("eips", "eels", "tests-x@v1", logged.append, str(tmp_path), data_dir, SPEC_NOW)
    return specs, logged


def failed_open_listing(repo, state):
    raise subprocess.CalledProcessError(1, ["gh", "api"], stderr="HTTP 502: Bad Gateway token ghp_leaked123")


def write_earlier(directory, name, taken_at, pending):
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, name), "w") as f:
        json.dump({"taken_at": taken_at, "eips": {"7906": {"pending": pending}}}, f)


def test_failed_open_spec_pr_list_keeps_the_live_build_with_the_previous_pending(monkeypatch, tmp_path):
    write_earlier(tmp_path, "2026-12-20.json", "2026-12-20T00:00:00Z", [])
    write_earlier(tmp_path, "2026-12-27.json", "2026-12-27T00:00:00Z", EARLIER)
    specs, logged = specs_without_tests(monkeypatch, tmp_path, failed_open_listing)
    assert specs["eips"]["7906"]["pending"] == EARLIER
    assert [(p["source"], p["url"]) for p in specs["source_problems"]] == [("spec-prs", PULLS_URL)]
    assert "HTTP 502: Bad Gateway" in specs["source_problems"][0]["problem"]
    assert "reused from the snapshot taken 2026-12-27T00:00:00Z" in specs["source_problems"][0]["problem"]
    assert any("HTTP 502: Bad Gateway token ***" in line for line in logged)
    assert not any("ghp_leaked123" in line for line in logged + [specs["source_problems"][0]["problem"]])


def test_failed_open_spec_pr_list_without_a_previous_snapshot_shows_no_pending(monkeypatch, tmp_path):
    specs, _ = specs_without_tests(monkeypatch, tmp_path, failed_open_listing)
    assert specs["eips"]["7906"]["pending"] == []
    assert "no pending PRs shown" in specs["source_problems"][0]["problem"]


def test_pending_list_older_than_seven_days_is_not_reused(monkeypatch, tmp_path):
    write_earlier(tmp_path, "2026-11-03.json", "2026-11-03T00:00:00Z", EARLIER)
    specs, _ = specs_without_tests(monkeypatch, tmp_path, failed_open_listing)
    assert specs["eips"]["7906"]["pending"] == []
    assert "no pending PRs shown" in specs["source_problems"][0]["problem"]


def test_pending_list_comes_from_the_newest_data_archive_of_the_fork(monkeypatch, tmp_path):
    committed, data = tmp_path / "committed", tmp_path / "data"
    write_earlier(committed, "2026-12-27.json", "2026-12-27T00:00:00Z", [])
    write_earlier(data / "snapshots", "20261227T100000Z.json", "2026-12-27T10:00:00Z", [])
    write_earlier(data / "snapshots", "20261228T090000Z.json", "2026-12-28T09:00:00Z", EARLIER)
    write_earlier(data / "snapshots" / "glamsterdam", "20261228T110000Z.json", "2026-12-28T11:00:00Z", [])
    specs, _ = specs_without_tests(monkeypatch, committed, failed_open_listing, data_dir=str(data))
    assert specs["eips"]["7906"]["pending"] == EARLIER
    assert "taken 2026-12-28T09:00:00Z" in specs["source_problems"][0]["problem"]


def test_glamsterdam_reads_its_own_data_archive(monkeypatch, tmp_path):
    write_earlier(tmp_path / "snapshots", "20261228T110000Z.json", "2026-12-28T11:00:00Z", [])
    write_earlier(tmp_path / "snapshots" / "glamsterdam", "20261228T090000Z.json", "2026-12-28T09:00:00Z", EARLIER)
    config.use("glamsterdam")
    try:
        specs, _ = specs_without_tests(monkeypatch, tmp_path / "committed", failed_open_listing, data_dir=str(tmp_path))
    finally:
        config.use(config.DEFAULT_FORK)
    assert specs["eips"]["7906"]["pending"] == EARLIER


def unreadable_pr_files(monkeypatch, failures_before_success=None):
    calls = []

    def fake(path):
        calls.append(path)
        if failures_before_success is None or len(calls) <= failures_before_success:
            raise subprocess.CalledProcessError(1, ["gh", "api"], stderr="HTTP 504: Gateway Timeout")
        return [{"filename": "EIPS/eip-7906.md"}]

    monkeypatch.setattr(build.sources, "gh_api", fake)
    return calls


def two_open_spec_prs(repo, state):
    return [pull(1, "Update EIP-7906"), pull(2, "Update EIP-7928")], False


def test_unreadable_spec_pr_files_keep_the_build_with_one_problem(monkeypatch, tmp_path):
    write_earlier(tmp_path, "2026-12-27.json", "2026-12-27T00:00:00Z", EARLIER)
    calls = unreadable_pr_files(monkeypatch)
    specs, logged = specs_without_tests(monkeypatch, tmp_path, two_open_spec_prs, eips=("7906", "7928"))
    assert len(calls) == handoff.TRIES
    assert specs["eips"]["7906"]["pending"] == EARLIER and specs["eips"]["7928"]["pending"] == []
    assert [(p["source"], p["url"]) for p in specs["source_problems"]] == [("spec-prs", PULLS_URL)]
    problem = specs["source_problems"][0]["problem"]
    assert "2 EIP(s)" in problem and "HTTP 504: Gateway Timeout" in problem and "taken 2026-12-27T00:00:00Z" in problem
    assert sum("open spec PRs" in line for line in logged) == 1


def test_files_are_not_fetched_again_after_the_first_unreadable_pr(monkeypatch, tmp_path):
    with open(tmp_path / "2026-12-27.json", "w") as f:
        json.dump({"taken_at": "2026-12-27T00:00:00Z", "eips": {"7906": {"pending": EARLIER}, "7928": {"pending": EARLIER}, "7999": {"pending": EARLIER}}}, f)
    calls = unreadable_pr_files(monkeypatch)
    listing = lambda repo, state: ([pull(1, "Update EIP-7906"), pull(2, "Update EIP-7928"), pull(3, "EIP-7928 typo"), pull(4, "Unrelated")], False)
    specs, _ = specs_without_tests(monkeypatch, tmp_path, listing, eips=("7906", "7928", "7999"))
    assert len(calls) <= handoff.TRIES
    assert all("/pulls/1/files" in c for c in calls)
    assert specs["eips"]["7906"]["pending"] == EARLIER and specs["eips"]["7928"]["pending"] == EARLIER
    assert specs["eips"]["7999"]["pending"] == []
    assert [p["source"] for p in specs["source_problems"]] == ["spec-prs"]
    problem = specs["source_problems"][0]["problem"]
    assert "for 2 EIP(s)" in problem and "HTTP 504: Gateway Timeout" in problem and "taken 2026-12-27T00:00:00Z" in problem


def test_unreadable_spec_pr_files_without_a_recent_list_show_no_pending(monkeypatch, tmp_path):
    write_earlier(tmp_path, "2026-11-03.json", "2026-11-03T00:00:00Z", EARLIER)
    unreadable_pr_files(monkeypatch)
    specs, _ = specs_without_tests(monkeypatch, tmp_path, two_open_spec_prs, eips=("7906",))
    assert specs["eips"]["7906"]["pending"] == []
    assert "no pending PRs shown" in specs["source_problems"][0]["problem"]


def test_spec_pr_files_are_retried(monkeypatch, tmp_path):
    calls = unreadable_pr_files(monkeypatch, failures_before_success=handoff.TRIES - 1)
    specs, _ = specs_without_tests(monkeypatch, tmp_path, two_open_spec_prs, eips=("7906",))
    assert len(calls) == handoff.TRIES
    assert [p["number"] for p in specs["eips"]["7906"]["pending"]] == [1] and specs["source_problems"] == []


def test_readable_open_spec_pr_list_adds_no_source_problem(monkeypatch, tmp_path):
    monkeypatch.setattr(build.sources, "gh_api", lambda path: [])
    specs, _ = specs_without_tests(monkeypatch, tmp_path, lambda repo, state: ([pull(1, "Unrelated")], False))
    assert specs["eips"]["7906"]["pending"] == [] and specs["source_problems"] == []


def overlay_collectors(monkeypatch, gh_api):
    monkeypatch.setattr(handoff.sources, "gh_api", gh_api)
    monkeypatch.setattr(handoff.sources.time, "sleep", lambda s: None)
    monkeypatch.setattr(codepr, "tree_files", lambda client, eips: ("c" * 40, [], {}))
    monkeypatch.setattr(impact, "CHECKED", {})
    snap = snap_with(None)
    snap["linked_prs"] = handoff.collect(list(snap["eips"]), log=lambda *_: None, now=NOW)
    snap["code_status"] = codepr.collect(snap["eips"], log=lambda *_: None, now=NOW)
    snap["pr_impact"] = impact.collect(config.CLIENT_REPO[impact.CLIENT], {eip: "" for eip in snap["eips"]}, log=lambda *_: None)
    return snap


def failing_gh_api(path):
    raise subprocess.CalledProcessError(1, ["gh", "api"], stderr="HTTP 502: Bad Gateway")


def test_failed_github_calls_never_abort_the_overlay_collectors(monkeypatch, tmp_path):
    snap = overlay_collectors(monkeypatch, failing_gh_api)
    assert {block["state"] for block in snap["linked_prs"].values()} == {"unreachable"}
    assert {block["state"] for block in snap["code_status"].values()} == {"unreachable"}
    assert snap["pr_impact"]["state"] == "unreachable" and snap["pr_impact"]["prs"] == []
    cells, _ = cli.write_site(snap, str(tmp_path))
    assert cells


def test_failed_github_calls_after_the_pr_list_never_abort_the_overlay_collectors(monkeypatch, tmp_path):
    merged = pull(7, "EIP-7906 feature", state="closed", merged_at="2026-11-01T00:00:00Z")
    merged.update(base={"ref": "feature"}, merge_commit_sha="d" * 40)

    def list_only(path):
        if "/pulls?state=open" in path:
            return [pull(9, "EIP-7906 work")]
        if "/pulls?state=closed" in path:
            return [merged]
        return failing_gh_api(path)

    snap = overlay_collectors(monkeypatch, list_only)
    assert {block["state"] for block in snap["linked_prs"].values()} == {"ok"}
    assert any(block["state"] == "ok" for block in snap["code_status"].values())
    assert snap["pr_impact"]["state"] == "ok" and snap["pr_impact"]["checked"] == 0
    cells, _ = cli.write_site(snap, str(tmp_path))
    assert cells
