import json
import re
from datetime import datetime, timedelta, timezone

from . import config, index, sources

DISCOVERY = "https://hive.ethpandaops.io/discovery.json"
STALE_DAYS = 7
CHECK_TRIES = 3
CHECK_BACKOFF = 2
DISCOVERY_TIMEOUT = 15
DEVNET_LINE = re.compile(r"^tests-[^@]+-devnet@")
RELEASE_LINES_URL = f"{config.GITHUB}/{config.EELS_REPO}/tags"


def problem(source, text, url):
    return {"source": source, "problem": text, "url": url}


def guarded(source, url, check):
    try:
        return check(), []
    except Exception as e:
        return [], [problem(source, f"check could not run: {sources.failure_text(e)}", url)]


def with_retries(read):
    return sources.retried(read, CHECK_TRIES, CHECK_BACKOFF)


def discovery_groups():
    return json.loads(with_retries(lambda: sources.http_get(DISCOVERY, timeout=DISCOVERY_TIMEOUT)))


def tree_url(tag, path):
    return f"{config.GITHUB}/{config.EELS_REPO}/tree/{tag.replace('@', '%40')}/{path}"


def hive_group_problems(discovery):
    groups = [g["address"].rstrip("/") for g in discovery]
    if config.HIVE.rstrip("/") in groups:
        return []
    return [problem("hive", f"group {config.HIVE} is not listed; listed groups: {', '.join(groups)}", DISCOVERY)]


def hive_freshness_problems(listing, now):
    url = f"{config.HIVE}/listing.jsonl"
    starts = [row["start"] for row in listing if row["name"] == config.SIMULATOR]
    if not starts:
        return [problem("hive", f"no {config.SIMULATOR} run in the group", url)]
    newest = max(starts, key=index.iso)
    if now - index.iso(newest) > timedelta(days=STALE_DAYS):
        return [problem("hive", f"newest {config.SIMULATOR} run started {newest[:10]}, more than {STALE_DAYS} days ago", url)]
    return []


def unconfigured_devnet_lines(tags):
    known = {p for fork in config.FORKS.values() for p in fork["RELEASE_PREFIXES"]}
    lines = {}
    for t in tags:
        m = DEVNET_LINE.match(t)
        if m and m.group(0) not in known:
            lines.setdefault(m.group(0), []).append(t)
    return lines


def devnet_fork():
    return all(DEVNET_LINE.match(p) for p in config.RELEASE_PREFIXES)


def release_line_problems(lines, tag, tag_date):
    if not devnet_fork():
        return []
    out = []
    for prefix, line in sorted(lines.items()):
        newest = max(line, key=lambda r: index.iso(r["date"]))
        started = min(index.iso(r["date"]) for r in line)
        if started > index.iso(tag_date) and newest["has_root"]:
            out.append(problem("eels", f"tag line {prefix} is not configured; it started after {tag} and its newest tag {newest['tag']} "
                                       f"({newest['date'][:10]}) has {config.TEST_ROOT}", release_url(newest["tag"])))
    return out


def test_dir_problems(dirs, tag):
    if dirs:
        return []
    return [problem("eels", f"{tag} has no eip* test dirs under {config.TEST_ROOT}", tree_url(tag, config.TEST_ROOT))]


def release_url(tag):
    return f"{config.GITHUB}/{config.EELS_REPO}/releases/tag/{tag.replace('@', '%40')}"


def tag_lines(eels_repo):
    lines = unconfigured_devnet_lines(sources.remote_tags(config.EELS_REPO)) if devnet_fork() else {}
    if not lines:
        return {}
    sources.git(eels_repo, "fetch", "--quiet", "--force", "--filter=blob:none", f"{config.GITHUB}/{config.EELS_REPO}.git", *sources.tag_refspecs(lines))
    out = {}
    for prefix, tags in lines.items():
        out[prefix] = [{"tag": t, "date": sources.git(eels_repo, "log", "-1", "--format=%cI", t).strip(),
                        "has_root": bool(sources.git(eels_repo, "ls-tree", t, f"{config.TEST_ROOT}/").strip())} for t in tags]
    return out


def collect(eels_repo, tag, tag_date, dirs, listing, now=None):
    now = now or datetime.now(timezone.utc)
    outcomes = [guarded("hive", DISCOVERY, lambda: hive_group_problems(discovery_groups())),
                guarded("hive", f"{config.HIVE}/listing.jsonl", lambda: hive_freshness_problems(listing, now)),
                guarded("eels", RELEASE_LINES_URL, lambda: release_line_problems(with_retries(lambda: tag_lines(eels_repo)), tag, tag_date)),
                guarded("eels", tree_url(tag, config.TEST_ROOT), lambda: test_dir_problems(dirs, tag))]
    return {"source_problems": [p for found, _ in outcomes for p in found],
            "source_checks_skipped": [s for _, skipped in outcomes for s in skipped]}
