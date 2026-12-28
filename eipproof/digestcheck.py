import argparse
import functools
import html
import json
import re
import sys
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlparse

from . import config, digest, index, render, sources

LINK = re.compile(r"<([^|>]+)\|([^>]+)>")
CLIENT_HEAD = re.compile(r"^\*<[^|]+\|([^>]+)>\*$")
SIM_COUNT = re.compile(r"^• (\w+): (?:<[^|]+\|)?(\d+)/(\d+) failed>?$")
ZERO_SIMS = re.compile(r"^• 0 failed: (.+)$")
CLEAN_LINE = re.compile(r"^\*0 failed\* in (.+): (.+)$")
GROUP = re.compile(r"^• (?:EIP-(\d+) )?`([^`]+)`: (\d+)$")
MORE_GROUPS = re.compile(r"^• <[^|]+\|(\d+) more>$")
BEHIND = re.compile(r"^• <https://github\.com/ethereum/EIPs/compare/([0-9a-f]+)\.\.\.([0-9a-f]+)\|EIP-(\d+)>: (\d+) commits?$")
STAGE = re.compile(r"^• EIP-(\d+) (.+?)(?: \(<https://github\.com/ethereum/EIPs/commit/([0-9a-f]+)\|[^>]+>\))?$")
SPEC = re.compile(r"^• EIP-(\d+) spec: <https://github\.com/ethereum/EIPs/commit/([0-9a-f]+)\|([^>]+)>$")
RESULT_CHANGE = re.compile(r"^• (\S+) (\w+): \d+ → (\d+) failed of (\d+)$")
TITLE_RELEASE = re.compile(r"^Tests <[^|]+\|([^>]+)>$")
IMAGES = re.compile(r"^\*Devnet\*: hive images under test: (\S+)$")
OTHER_IMAGE = re.compile(r"^• (\S+) image: (\S+)$")
LABELS = {v: k for k, v in config.CLIENT_LABEL.items()}


class Report:
    def __init__(self):
        self.failures = 0

    def check(self, ok, what, detail):
        self.failures += not ok
        print(f'{"ok  " if ok else "FAIL"} {what}: {detail}')


def status_of(url):
    request = urllib.request.Request(url, headers=sources.UA)
    try:
        with urllib.request.urlopen(request, timeout=60) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError as e:
        return type(e).__name__


def check_links(text, report):
    for url in sorted({html.unescape(u) for u, _ in LINK.findall(text)}):
        code = status_of(url)
        report.check(code == 200, "link", f"{code} {url}")


def result_file(run):
    return run.get("file") or parse_qs(urlparse(run["url"]).query)["suiteid"][0]


def result_doc(run, cache):
    name = result_file(run)
    if name not in cache:
        with open(sources.hive_result_path(name)) as f:
            doc = json.load(f)
        cases = [c for c in doc["testCases"].values() if not c["name"].startswith(run["simulator"])]
        failed = sum(1 for c in cases if not case_passed(c))
        cache[name] = (index.summarize_cases(doc["testCases"])[0], index.image_of(doc["runMetadata"]), (failed, len(cases)))
    return cache[name]


def case_passed(case):
    summary = case["summaryResult"]
    return summary["pass"] if isinstance(summary, dict) else "'pass': True" in summary


def api_run(api, client, sim):
    return next((r for r in api["clients"][client].get("runs") or [] if r["simulator"] == f"eels/consume-{sim}"), None)


def check_count(api, client, sim, fails, total, report, cache):
    run = api_run(api, client, sim)
    if run is None:
        report.check(False, f"{client} {sim}", "no run in the API")
        return
    real = result_doc(run, cache)[2]
    report.check(real == (fails, total), f"{client} {sim}", f"digest {fails}/{total} failed, hive result JSON {real[0]}/{real[1]} ({result_file(run)})")
    release = index.release_from_simlog(sources.hive_simlog_head(run_simlog(run)))
    report.check(release == api["eips"]["newest_release"], f"{client} {sim} release", f"sim log names {release}")


@functools.cache
def listing_by_file():
    return {row["fileName"]: row for row in sources.hive_listing()}


def run_simlog(run):
    return listing_by_file()[result_file(run)]["simLog"]


def check_groups(api, client, groups, more, report, cache):
    run = api_run(api, client, "engine")
    real = render.failure_groups(result_doc(run, cache)[0])
    found = {(g["eip"], g["test"]): g["count"] for g in real}
    for eip, test, count in groups:
        report.check(found.get((eip, test)) == count, f"{client} group", f"{f'EIP-{eip}' if eip else 'no EIP'} {test}: digest {count}, hive result JSON {found.get((eip, test))}")
    if more is not None:
        report.check(len(real) - len(groups) == more, f"{client} more groups", f"digest {more}, hive result JSON {len(real) - len(groups)}")


def check_clients(text, api, report, cache):
    client, groups, more = None, [], None
    for line in text.splitlines() + [""]:
        head = CLIENT_HEAD.match(line)
        if head or line.startswith("*") or not line:
            if client and groups:
                check_groups(api, client, groups, more, report, cache)
            client, groups, more = (LABELS.get(head.group(1)) if head else None), [], None
            clean = CLEAN_LINE.match(line)
            if clean:
                for name in clean.group(2).split(", "):
                    for sim in clean.group(1).split(", "):
                        run = api_run(api, LABELS[name], sim)
                        check_count(api, LABELS[name], sim, 0, run["ntests"], report, cache)
            continue
        if client is None:
            continue
        if (m := SIM_COUNT.match(line)):
            check_count(api, client, m.group(1), int(m.group(2)), int(m.group(3)), report, cache)
        elif (m := ZERO_SIMS.match(line)):
            for sim in m.group(1).split(", "):
                check_count(api, client, sim, 0, api_run(api, client, sim)["ntests"], report, cache)
        elif (m := GROUP.match(line)):
            groups.append((m.group(1), html.unescape(m.group(2)), int(m.group(3))))
        elif (m := MORE_GROUPS.match(line)):
            more = int(m.group(1))


def check_result_changes(text, api, report, cache):
    for line in text.splitlines():
        if (m := RESULT_CHANGE.match(line)) and m.group(1) in LABELS:
            check_count(api, LABELS[m.group(1)], m.group(2), int(m.group(3)), int(m.group(4)), report, cache)


def check_images(text, api, report, cache):
    lines = text.splitlines()
    common = next((m.group(1) for line in lines if (m := IMAGES.match(line))), None)
    if common is None:
        return
    others = {LABELS[m.group(1)]: m.group(2) for line in lines if (m := OTHER_IMAGE.match(line)) and m.group(1) in LABELS}
    for client in config.CLIENTS:
        run = api_run(api, client, "engine")
        image = result_doc(run, cache)[1] if run else None
        want = others.get(client, common)
        report.check(digest.image_devnet(image) == want, f"{client} image", f"digest {want}, hive result JSON {image}")


def check_release(text, report):
    tag = next((m.group(1) for line in text.splitlines() if (m := TITLE_RELEASE.match(line))), None)
    tags = sources.remote_tags(config.EELS_REPO)
    newest = index.newest_release(tags)
    report.check(tag == newest, "newest test release", f"digest {tag}, execution-specs tags {newest}")


def meta_stage(repo, ref, eip):
    stages = index.meta_stages(sources.git(repo, "show", f"{ref}:EIPS/eip-{config.META_EIP}.md")).get(eip) or []
    return stages[0] if stages else None


def check_stage_move(repo, eip, move, commit, report):
    target = None if move.startswith("dropped") else move.rsplit(" ", 1)[-1]
    head = meta_stage(repo, config.EIPS_BRANCH, eip)
    report.check(head == target, f"EIP-{eip} stage", f"digest {target}, EIP-{config.META_EIP} at {config.EIPS_BRANCH} {head}")
    if commit:
        before, after = meta_stage(repo, f"{commit}^", eip), meta_stage(repo, commit, eip)
        report.check(after == target and before != after, f"EIP-{eip} stage commit", f"{commit[:8]} moved it {before} -> {after}")


def check_spec(text, report):
    lines = text.splitlines()
    if not any(BEHIND.match(l) or STAGE.match(l) or SPEC.match(l) for l in lines):
        return
    repo = sources.ensure_repo("EIPs.git", config.EIPS_REPO, f"+refs/heads/{config.EIPS_BRANCH}:refs/heads/{config.EIPS_BRANCH}")
    for line in lines:
        if (m := BEHIND.match(line)):
            base, head, eip, count = m.group(1), m.group(2), m.group(3), int(m.group(4))
            path = f"EIPS/eip-{eip}.md"
            real = len(sources.git(repo, "rev-list", f"{base}..{head}", "--", path).split())
            newest = sources.git(repo, "log", "-1", "--format=%H", config.EIPS_BRANCH, "--", path).strip()
            report.check(real == count, f"EIP-{eip} commits behind", f"digest {count}, {config.EIPS_REPO} {real} commits {base[:8]}..{head[:8]}")
            report.check(newest == head, f"EIP-{eip} spec head", f"{config.EIPS_BRANCH} head of {path} is {newest[:8]}")
        elif (m := SPEC.match(line)):
            eip, commit, subject = m.group(1), m.group(2), html.unescape(m.group(3))
            real = sources.git(repo, "log", "-1", "--format=%s", commit).strip()
            report.check(real == subject or subject == f"commit {commit[:8]}", f"EIP-{eip} spec commit", f"{commit[:8]} subject {real!r}")
        elif line.startswith("• EIP-") and (m := STAGE.match(line)) and ("→" in m.group(2) or m.group(2).startswith(("added", "dropped"))):
            check_stage_move(repo, m.group(1), m.group(2), m.group(3), report)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m eipproof.digestcheck", description="check every link and number of a digest preview against its sources")
    p.add_argument("digest", help="digest text, as printed by eipproof.cli digest")
    p.add_argument("--api", required=True, help="the site API the digest was made from, URL or directory")
    args = p.parse_args(argv)
    text = open(args.digest).read()
    api, report, cache = digest.load(args.api), Report(), {}
    check_links(text, report)
    check_release(text, report)
    check_clients(text, api, report, cache)
    check_result_changes(text, api, report, cache)
    check_images(text, api, report, cache)
    check_spec(text, report)
    print(f"{report.failures} failed")
    return 1 if report.failures else 0


if __name__ == "__main__":
    sys.exit(main())
