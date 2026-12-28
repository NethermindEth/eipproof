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
from .chain import release_short

LINK = re.compile(r"<([^|>]+)\|([^>]+)>")
TITLE = re.compile(r"^\*.+ weekly\* · (\d{4}-\d\d-\d\d \d\d:\d\d) UTC$")
CLIENT_LINE = re.compile(r"^\*<[^|]+\|([^>]+)>\*: (.+)$")
PART_COUNT = re.compile(r"^<([^|>]+)\|(\d+) (\w+)>$")
PART_ZERO = re.compile(r"^0 (\w+)$")
PART_MISSING = re.compile(r"^no (complete )?(\w+) run$")
PART_OLD = re.compile(r"^(\w+) on (\S+)$")
CLEAN_LINE = re.compile(r"^\*0 failed\* in (.+): (.+)$")
GROUPS = re.compile(r"^_(\w+) failures:_ (.+)$")
GROUP_PART = re.compile(r"^(?:EIP-(\d+) )?`([^`]+)` (\d+)$")
MORE_GROUPS = re.compile(r"^<[^|]+\|(\d+) more>$")
CLIENTS_HEAD = re.compile(r"^\*Failed tests\*, newest hive run of each simulator, on (\S+):$")
BEHIND = re.compile(r"^• <https://github\.com/ethereum/EIPs/compare/([0-9a-f]+)\.\.\.([0-9a-f]+)\|EIP-(\d+)>: (\d+) commits?$")
BEHIND_SUMMARY = re.compile(r"^\*Tests behind spec\*: (\d+) EIPs?, (\d+) commits? for test authors to cover, <[^|]+\|list>$")
STAGE = re.compile(r"^• Stage (.+?)(?:, by EIP-\d+ commit|, see <[^|]+\|EIP-\d+ log>)?: (.+)$")
STAGE_EIP = re.compile(r"^(?:<https://github\.com/ethereum/EIPs/commit/([0-9a-f]+)\|EIP-(\d+)>|EIP-(\d+))$")
SPEC = re.compile(r"^• EIP-(\d+) spec: <https://github\.com/ethereum/EIPs/commit/([0-9a-f]+)\|([^>]+)>$")
RESULT_CHANGE = re.compile(r"^• (\S+) (\w+): (?:\d+ → (\d+) failed|complete run again, (\d+) failed|no complete run \(was \d+ failed\))$")
NEW_RELEASE = re.compile(r"^• New test release <[^|]+\|([^>]+)> \(was [^)]+\); client results are compared from the next post$")
TITLE_RELEASE = re.compile(r"^Tests <[^|]+\|([^>]+)>$")
IMAGES = re.compile(r"^\*Devnet\*: hive images under test: (\S+)$")
OTHER_IMAGE = re.compile(r"^• (\S+) image: (\S+)$")
FOOTER = re.compile(r"^<[^|]+\|eipproof> · <[^|]+\|(?:(\d+) open spec PRs?|open spec PR list could not be read)>$")
SAVED_STATE = [re.compile(p) for p in (r"^\*Since \d{4}-\d\d-\d\d\*:$", r"^No changes since \d{4}-\d\d-\d\d\.$",
                                         r"^• <[^|]+\|\d+ more spec commits?>$", r"^_Comparison reset: .+\._$")]
TEXT_ONLY = [re.compile(p) for p in (r"^_Left out to fit Slack: .+\._$", r"^(?:\*Devnet\*: )?<https://notes\.ethereum\.org/@ethpandaops/[^|]+\|\S+ spec>",
                                       r"^<https://github\.com/ethereum/execution-specs/issues/\d+\|test release tracker>$",
                                       r"^• <[^|]+\|[A-Za-z][\w-]*>: (?!\d).+$", r"^:warning: .+$")]
LABELS = {v: k for k, v in config.CLIENT_LABEL.items()}
KNOWN = [TITLE, CLIENT_LINE, CLEAN_LINE, GROUPS, CLIENTS_HEAD, BEHIND, BEHIND_SUMMARY, STAGE, SPEC, RESULT_CHANGE, NEW_RELEASE,
         TITLE_RELEASE, IMAGES, OTHER_IMAGE, FOOTER]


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


def check_count(api, client, sim, fails, total, report, cache, url=None):
    run = api_run(api, client, sim)
    if run is None:
        report.check(False, f"{client} {sim}", "no run in the API")
        return
    real = result_doc(run, cache)[2]
    report.check(real[0] == fails and total in (None, real[1]), f"{client} {sim}",
                 f"digest {fails} failed, hive result JSON {real[0]}/{real[1]} ({result_file(run)})")
    if url is not None:
        report.check(f"suiteid={result_file(run)}" in url, f"{client} {sim} link", url)
    release = index.release_from_simlog(sources.hive_simlog_head(run_simlog(run)))
    report.check(release == api["eips"]["newest_release"], f"{client} {sim} release", f"sim log names {release}")


@functools.cache
def listing_by_file():
    return {row["fileName"]: row for row in sources.hive_listing()}


def run_simlog(run):
    return listing_by_file()[result_file(run)]["simLog"]


def check_part(api, client, part, report, cache):
    if (m := PART_COUNT.match(part)):
        check_count(api, client, m.group(3), int(m.group(2)), None, report, cache, html.unescape(m.group(1)))
    elif (m := PART_ZERO.match(part)):
        check_count(api, client, m.group(1), 0, None, report, cache)
    elif (m := PART_MISSING.match(part)):
        run = api_run(api, client, m.group(2))
        ok = run is None if not m.group(1) else bool(run) and not run.get("complete")
        report.check(ok, f"{client} {m.group(2)}", part)
    elif (m := PART_OLD.match(part)):
        run = api_run(api, client, m.group(1)) or {}
        report.check(str(run.get("release", "")).endswith("@" + m.group(2)), f"{client} {m.group(1)}", f"digest {part}, API {run.get('release')}")
    else:
        report.check(False, f"{client} result", f"unrecognised part {part!r}")


def check_groups(api, client, sim, parts, report, cache):
    real = render.failure_groups(result_doc(api_run(api, client, sim), cache)[0])
    found, shown = {(g["eip"], g["test"]): g["count"] for g in real}, 0
    for part in parts:
        if (m := GROUP_PART.match(part)):
            eip, test, count = m.group(1), html.unescape(m.group(2)), int(m.group(3))
            shown += 1
            report.check(found.get((eip, test)) == count, f"{client} group", f"{f'EIP-{eip}' if eip else 'no EIP'} {test}: digest {count}, hive result JSON {found.get((eip, test))}")
        elif (m := MORE_GROUPS.match(part)):
            report.check(len(real) - shown == int(m.group(1)), f"{client} more groups", f"digest {m.group(1)}, hive result JSON {len(real) - shown}")
        else:
            report.check(False, f"{client} group", f"unrecognised part {part!r}")


def check_clients(text, api, report, cache):
    client = None
    for line in text.splitlines():
        if (m := CLIENT_LINE.match(line)) and m.group(1) in LABELS:
            client = LABELS[m.group(1)]
            for part in m.group(2).split(" · "):
                check_part(api, client, part, report, cache)
        elif (m := GROUPS.match(line)) and client:
            check_groups(api, client, m.group(1), m.group(2).split(" · "), report, cache)
        elif (m := CLEAN_LINE.match(line)):
            for name in m.group(2).split(", "):
                for sim in m.group(1).split(", "):
                    check_count(api, LABELS[name], sim, 0, None, report, cache)
        elif (m := CLIENTS_HEAD.match(line)):
            report.check(m.group(1) == release_short(api["eips"]["newest_release"]), "client results release", f"digest {m.group(1)}, API {api['eips']['newest_release']}")


def check_result_changes(text, api, report, cache):
    for line in text.splitlines():
        if (m := RESULT_CHANGE.match(line)) and m.group(1) in LABELS and (m.group(3) or m.group(4)):
            check_count(api, LABELS[m.group(1)], m.group(2), int(m.group(3) or m.group(4)), None, report, cache)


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
    lines = text.splitlines()
    tag = next((m.group(1) for line in lines if (m := TITLE_RELEASE.match(line))), None)
    new = next((m.group(1) for line in lines if (m := NEW_RELEASE.match(line))), None)
    if tag is None and new is None:
        return
    newest = index.newest_release(sources.remote_tags(config.EELS_REPO))
    if tag is not None:
        report.check(tag == newest, "newest test release", f"digest {tag}, execution-specs tags {newest}")
    if new is not None:
        report.check(new == release_short(newest), "new test release", f"digest {new}, execution-specs tags {newest}")


def check_title(text, api, report):
    for line in text.splitlines():
        if (m := TITLE.match(line)):
            report.check(m.group(1) == digest.utc(api["eips"]["snapshot"], "%Y-%m-%d %H:%M"), "snapshot time", f"digest {m.group(1)}, API {api['eips']['snapshot']}")


def check_footer(text, api, report):
    for line in text.splitlines():
        if (m := FOOTER.match(line)) and m.group(1):
            real = len(digest.state(api)["pending"])
            report.check(int(m.group(1)) == real, "open spec PRs", f"digest {m.group(1)}, API changes.json {real}")


def saved_state_numbers(text, report):
    for line in text.splitlines():
        if any(p.match(line) for p in SAVED_STATE) and re.search(r"\d", digest.visible(line)):
            print(f"note {digest.visible(line)}: compared with the saved state of the earlier post, no primary source")


def recognised(line):
    return any(p.match(line) for p in KNOWN + SAVED_STATE + TEXT_ONLY)


def check_unrecognised(text, report):
    for line in text.splitlines():
        if re.search(r"\d", digest.visible(line)) and not recognised(line):
            report.check(False, "unrecognised number", digest.visible(line))


def behind_counts(repo, api):
    total = 0
    for row in digest.behind_rows(api):
        todo = row["eels_todo"]
        base = todo["diff_url"].rsplit("/", 1)[1].split("...")[0]
        total += len(sources.git(repo, "rev-list", f'{base}..{todo["head"]}', "--", f'EIPS/eip-{row["eip"]}.md').split())
    return len(digest.behind_rows(api)), total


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


def check_stage_line(repo, move, items, report):
    for item in items.split(", "):
        m = STAGE_EIP.match(item)
        if m is None:
            report.check(False, "stage move", f"unrecognised item {item!r}")
            continue
        check_stage_move(repo, m.group(2) or m.group(3), html.unescape(move), m.group(1), report)


def check_spec(text, api, report):
    lines = text.splitlines()
    if not any(BEHIND.match(l) or BEHIND_SUMMARY.match(l) or STAGE.match(l) or SPEC.match(l) for l in lines):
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
        elif (m := BEHIND_SUMMARY.match(line)):
            eips, commits = behind_counts(repo, api)
            report.check((int(m.group(1)), int(m.group(2))) == (eips, commits), "tests behind spec", f"digest {m.group(1)} EIPs {m.group(2)} commits, {config.EIPS_REPO} {eips} EIPs {commits} commits")
        elif (m := SPEC.match(line)):
            eip, commit, subject = m.group(1), m.group(2), html.unescape(m.group(3))
            real = sources.git(repo, "log", "-1", "--format=%s", commit).strip()
            report.check(real == subject or subject == f"commit {commit[:8]}", f"EIP-{eip} spec commit", f"{commit[:8]} subject {real!r}")
        elif (m := STAGE.match(line)):
            check_stage_line(repo, m.group(1), m.group(2), report)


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
    check_spec(text, api, report)
    check_title(text, api, report)
    check_footer(text, api, report)
    saved_state_numbers(text, report)
    check_unrecognised(text, report)
    print(f"{report.failures} failed")
    return 1 if report.failures else 0


if __name__ == "__main__":
    sys.exit(main())
