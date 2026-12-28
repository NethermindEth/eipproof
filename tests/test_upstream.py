import json
from datetime import datetime, timezone

from eipproof import config, sources, upstream

NOW = datetime(2026, 12, 28, tzinfo=timezone.utc)
NEWEST = "tests-hegota-devnet@v1.0.0"
NEWEST_DATE = "2026-12-21T23:56:22Z"
DISCOVERY = [{"name": "mainnet", "address": "https://hive.ethpandaops.io/generic/"},
             {"name": "glamsterdam-quick", "address": "https://hive.ethpandaops.io/glamsterdam-quick/"},
             {"name": "hegota", "address": "https://hive.ethpandaops.io/hegota/"},
             {"name": "hegota-quick", "address": "https://hive.ethpandaops.io/hegota-quick/"}]
HEZE = [{"tag": "tests-heze-devnet@v2.0.0", "date": "2026-10-15T02:03:36Z", "has_root": True},
        {"tag": "tests-heze-devnet@v4.0.0", "date": "2026-12-23T21:56:31Z", "has_root": True}]
FRAMES = [{"tag": "tests-frames-devnet@v1.0.0", "date": "2026-10-09T15:51:41+01:00", "has_root": True}]


def listing(*starts, name=config.SIMULATOR):
    return [{"name": name, "start": s} for s in starts]


def test_hive_group_listed_in_discovery_is_healthy():
    assert upstream.hive_group_problems(DISCOVERY) == []


def test_hive_group_missing_from_discovery_is_a_problem():
    probs = upstream.hive_group_problems([g for g in DISCOVERY if g["name"] != "hegota"])
    assert [(p["source"], p["url"]) for p in probs] == [("hive", upstream.DISCOVERY)]
    assert "https://hive.ethpandaops.io/hegota is not listed" in probs[0]["problem"]


def test_glamsterdam_hive_group_is_listed_in_discovery():
    try:
        config.use("glamsterdam")
        assert upstream.hive_group_problems(DISCOVERY) == []
    finally:
        config.use(config.DEFAULT_FORK)


def test_recent_consume_engine_run_is_healthy():
    assert upstream.hive_freshness_problems(listing("2026-12-01T00:00:00Z", "2026-12-27T17:45:39.1Z"), NOW) == []


def test_frozen_hive_group_is_a_problem():
    rows = listing("2026-12-11T02:48:25.5Z") + listing("2026-12-28T00:00:00Z", name="eels/consume-enginex")
    probs = upstream.hive_freshness_problems(rows, NOW)
    assert [(p["source"], p["url"]) for p in probs] == [("hive", f"{config.HIVE}/listing.jsonl")]
    assert probs[0]["problem"] == f"newest {config.SIMULATOR} run started 2026-12-11, more than 7 days ago"


def test_hive_group_without_consume_engine_runs_is_a_problem():
    assert upstream.hive_freshness_problems(listing("2026-12-28T00:00:00Z", name="eels/consume-rlp"), NOW)[0]["problem"] == \
        f"no {config.SIMULATOR} run in the group"


def test_only_unconfigured_devnet_lines_are_candidates():
    tags = ["tests-bogota-devnet@v2.0.0", "tests-hegota-devnet@v1.0.0", "tests@v21.0.3", "tests-bal@v1.0.0",
            "tests-snobal-devnet-6@v1.0.0", "tests-heze-devnet@v4.0.0", "tests-heze-devnet@v2.0.0", "tests-frames-devnet@v1.0.0"]
    assert upstream.unconfigured_devnet_lines(tags) == {"tests-heze-devnet@": ["tests-heze-devnet@v4.0.0", "tests-heze-devnet@v2.0.0"],
                                                        "tests-frames-devnet@": ["tests-frames-devnet@v1.0.0"]}


def test_sibling_lines_of_today_raise_no_alarm():
    assert upstream.release_line_problems({"tests-heze-devnet@": HEZE, "tests-frames-devnet@": FRAMES}, NEWEST, NEWEST_DATE) == []


def test_a_line_that_started_after_our_newest_release_is_a_problem():
    renamed = [{"tag": "tests-iota-devnet@v0.0.0", "date": "2027-01-05T10:00:00Z", "has_root": False},
               {"tag": "tests-iota-devnet@v0.1.0", "date": "2027-01-09T10:00:00Z", "has_root": True}]
    probs = upstream.release_line_problems({"tests-iota-devnet@": renamed, "tests-heze-devnet@": HEZE}, NEWEST, NEWEST_DATE)
    assert [(p["source"], p["url"]) for p in probs] == [("eels", "https://github.com/ethereum/execution-specs/releases/tag/tests-iota-devnet%40v0.1.0")]
    assert "tests-iota-devnet@ is not configured" in probs[0]["problem"] and "tests/bogota" in probs[0]["problem"]


def test_a_new_line_without_our_test_root_is_not_a_problem():
    other = [{"tag": "tests-iota-devnet@v0.0.0", "date": "2027-01-05T10:00:00Z", "has_root": False}]
    assert upstream.release_line_problems({"tests-iota-devnet@": other}, NEWEST, NEWEST_DATE) == []


def test_forks_on_a_non_devnet_line_skip_the_tag_line_check():
    renamed = [{"tag": "tests-iota-devnet@v0.0.0", "date": "2027-01-05T10:00:00Z", "has_root": True}]
    try:
        config.use("glamsterdam")
        assert upstream.release_line_problems({"tests-iota-devnet@": renamed}, "tests@v21.0.3", "2026-12-01T00:00:00Z") == []
        assert upstream.tag_lines("unused") == {}
    finally:
        config.use(config.DEFAULT_FORK)


def test_release_with_test_dirs_is_healthy():
    assert upstream.test_dir_problems({"8141": "tests/bogota/eip8141_frame_transactions"}, NEWEST) == []


def test_release_without_test_dirs_is_a_problem():
    assert upstream.test_dir_problems({}, NEWEST) == [{
        "source": "eels", "problem": f"{NEWEST} has no eip* test dirs under tests/bogota",
        "url": "https://github.com/ethereum/execution-specs/tree/tests-hegota-devnet%40v1.0.0/tests/bogota"}]


def test_healthy_sources_give_no_problems(monkeypatch):
    monkeypatch.setattr(sources, "http_get", lambda url: json.dumps(DISCOVERY).encode())
    monkeypatch.setattr(upstream, "tag_lines", lambda repo: {"tests-heze-devnet@": HEZE})
    dirs = {"8141": "tests/bogota/eip8141_frame_transactions"}
    assert upstream.collect("repo", NEWEST, NEWEST_DATE, dirs, listing("2026-12-28T17:45:39Z"), NOW) == []


def test_a_check_that_cannot_run_is_a_problem_and_the_others_still_run(monkeypatch):
    def offline(url):
        raise OSError("network is unreachable")

    def no_git(repo):
        raise RuntimeError("git ls-remote failed")

    monkeypatch.setattr(sources, "http_get", offline)
    monkeypatch.setattr(upstream, "tag_lines", no_git)
    probs = upstream.collect("repo", NEWEST, NEWEST_DATE, {}, [{"start": "2026-12-28T00:00:00Z"}], NOW)
    assert probs == [
        {"source": "hive", "problem": "check could not run: OSError: network is unreachable", "url": upstream.DISCOVERY},
        {"source": "hive", "problem": "check could not run: KeyError: 'name'", "url": f"{config.HIVE}/listing.jsonl"},
        {"source": "eels", "problem": "check could not run: RuntimeError: git ls-remote failed", "url": "https://github.com/ethereum/execution-specs/tags"},
        {"source": "eels", "problem": f"{NEWEST} has no eip* test dirs under tests/bogota",
         "url": "https://github.com/ethereum/execution-specs/tree/tests-hegota-devnet%40v1.0.0/tests/bogota"},
    ]
