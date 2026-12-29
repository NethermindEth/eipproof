import argparse
import functools
import html
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import timedelta
from itertools import zip_longest
from urllib.parse import parse_qs, quote, urlparse

from . import config, digest, index, render, sources
from .chain import release_short

LINK = re.compile(r"<([^|>]+)\|([^>]+)>")
TITLE = re.compile(r"^\*.+ weekly\* · (\d{4}-\d\d-\d\d \d\d:\d\d) UTC$")
HEADER = re.compile(r"^.+ weekly · (\d{4}-\d\d-\d\d)$")
PART_REPRODUCE = re.compile(r"^<([^|>]+)\|reproduce>$")
NOTIFICATION = re.compile(r"^(.+) weekly · (\d{4}-\d\d-\d\d) · (\S+) · (.+)$")
NOTE_CLIENT = re.compile(r"^(\S+) (\d+) (\w+)$")
DEVNET_SPEC = re.compile(r"<(https://notes\.ethereum\.org/@ethpandaops/([^|>]+))\|(\S+) spec>")
DEVNET_TRACKER = re.compile(r"<(https://github\.com/ethereum/execution-specs/issues/\d+)\|test release tracker>")
CLIENT_LINE = re.compile(r"^\*<[^|]+\|([^>]+)>\*: (.+)$")
FEWER = re.compile(r"^(\S+) ran fewer tests: (.+)$")
PART_COUNT = re.compile(r"^<([^|>]+)\|(\d+|unknown result)(?:/(\d+))? (\w+)(?: \(([^() ]+)\))?(?: \((\d+) of (\d+) tests\))?>$")
PART_ZERO = re.compile(r"^0(?:/(\d+))? (\w+)$")
AGE = re.compile(r" \((age unknown|\d+ days old)\)$")
META = re.compile(r"^EIP-(\d+) is .+’s meta EIP\.$")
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
SPEC = re.compile(r"^• EIP-(\d+)(?: \((\w+)\))? spec: <https://github\.com/ethereum/EIPs/commit/([0-9a-f]+)\|([^>]+)>$")
RESULT_CHANGE = re.compile(r"^• (\S+) (\w+): (?:\d+ → (\d+) failed(?:, \d+ → (\d+) tests)?|complete run again, (\d+) failed|no complete run \(was \d+ failed\))$")
NEW_RELEASE = re.compile(r"^• New test release <[^|]+\|([^>]+)> \(was [^)]+\); client results are compared from the next post$")
TITLE_RELEASE = re.compile(r"^Tests <[^|]+\|([^>]+)>$")
IMAGES = re.compile(r"^\*Devnet\*: (?:<[^|>]+\|\S+ spec> · )?images under test: (\S+?)(?: · <[^|>]+\|test release tracker>)?$")
OTHER_IMAGE = re.compile(r"^• (\S+) image: (\S+)$")
FOOTER = re.compile(r"^<[^|]+\|eipproof> · <[^|]+\|(?:(\d+) open spec PRs?(?: in [^|>]+)?|open spec PR list could not be read)>$")
RECENT_HEAD = re.compile(r"^\*Last (\d+) days\*:$")
RECENT_RELEASES = re.compile(r"^• Test releases (\S+): (.+)$")
RELEASE_PART = re.compile(r"^(?:<([^|>]+)\|([^>]+)>|(\S+)) (\d{4}-\d\d-\d\d)$")
RECENT_STAGE = re.compile(r"^• (\d{4}-\d\d-\d\d) (?:<https://github\.com/ethereum/EIPs/commit/([0-9a-f]+)\|EIP-\d+ commit>|([0-9a-f]{10})): (.+)$")
GROUPED_STAGE = re.compile(r"^• (.+) by EIP-\d+, (\d{4}-\d\d-\d\d)(?: to (\d{4}-\d\d-\d\d))?$")
STAGE_GROUP = re.compile(r"^((?:EIP-\d+, )*EIP-\d+) (?:(\w+) )?(?:→ (\w+)|removed)$")
RECENT_SPEC = re.compile(r"^• (\d{4}-\d\d-\d\d) EIP-(\d+)(?: \((\w+)\))? spec: <https://github\.com/ethereum/EIPs/commit/([0-9a-f]+)\|([^>]+)>$")
UNTESTED_HEAD = re.compile(r"^\*(New spec|Spec) commits not in tests (\S+)\*: ((?:EIP-\d+(?: \(\w+\))?, )*EIP-\d+(?: \(\w+\))?)$")
EIP_NAME = re.compile(r"EIP-(\d+)(?: \((\w+)\))?")
RELEASES_MISSING = re.compile(r"^(?:_Not in the site API: (?:.+, )?test release(?:s| publish dates)(?:, .+)?_|_releases\.json could not be read\._)$", re.M)
MORE_SPEC = re.compile(r"^• <[^|]+\|(\d+) more spec commits?>$")
SCOPE = re.compile(r"^\*Scheduled\*: (none|(?:EIP-\d+, )*EIP-\d+) · <[^|]+\|(\d+) Considered>$")
SAVED_STATE = [re.compile(p) for p in (r"^\*Since \d{4}-\d\d-\d\d\*(?: \(client results since \d{4}-\d\d-\d\d\))?:$", r"^No changes since \d{4}-\d\d-\d\d\.$",
                                         r"^• <[^|]+\|\d+ more spec commits?>$", r"^• \d+ runs: (?:run missing|unknown result|no complete run|more failures|test count changed)$", r"^_Comparison reset: .+\._$")]
TEXT_ONLY = [re.compile(p) for p in (r"^_Left out to fit Slack: .+\._$", r"^_Changes .+ left out to fit Slack \(\d+ lines?\)\._$", r"^(?:\*Devnet\*: )?<https://notes\.ethereum\.org/@ethpandaops/[^|]+\|\S+ spec>",
                                       r"^<https://github\.com/ethereum/execution-specs/issues/\d+\|test release tracker>$",
                                       r"^• <[^|]+\|[A-Za-z][\w-]*>: (?!\d).+$", r"^:warning: .+$",
                                       r"^• Stage commits: <https://github\.com/ethereum/EIPs/commits/master/EIPS/eip-\d+\.md\|EIP-\d+ log>$")]
LABELS = {v: k for k, v in config.CLIENT_LABEL.items()}
KNOWN = [META, FEWER, TITLE, HEADER, CLIENT_LINE, CLEAN_LINE, GROUPS, CLIENTS_HEAD, BEHIND, BEHIND_SUMMARY, STAGE, SPEC, RESULT_CHANGE, NEW_RELEASE,
         TITLE_RELEASE, IMAGES, OTHER_IMAGE, FOOTER, RECENT_HEAD, RECENT_RELEASES, RECENT_STAGE, GROUPED_STAGE, RECENT_SPEC, UNTESTED_HEAD, SCOPE]


class Report:
    def __init__(self):
        self.failures = 0
        self.unchecked = 0

    def unavailable(self, what, detail):
        self.unchecked += 1
        print(f"could not check {what}: {detail}")

    def run(self, check, *args):
        try:
            check(*args)
        except (OSError, http.client.HTTPException, subprocess.CalledProcessError) as exc:
            self.unavailable(check.__name__, sources.failure_text(exc))

    def result(self):
        print(f"{self.failures} failed, {self.unchecked} could not check")
        return 1 if self.failures else 2 if self.unchecked else 0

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
    except (OSError, http.client.HTTPException) as e:
        return sources.failure_text(e)


def transient(code):
    return not isinstance(code, int) or 500 <= code < 600 or code in (408, 429)


def retried(read):
    for attempt in range(3):
        if attempt:
            time.sleep(attempt)
        code, value = read()
        if not transient(code):
            break
    return code, value


class UnreadablePage(Exception):
    pass


def page_read(url):
    request = urllib.request.Request(url, headers=sources.UA)
    try:
        with urllib.request.urlopen(request, timeout=60) as r:
            return r.status, frozenset(re.findall(r'\bid="([^"]+)"', r.read().decode("utf-8", "replace")))
    except urllib.error.HTTPError as e:
        return e.code, None
    except (OSError, http.client.HTTPException) as e:
        return sources.failure_text(e), None


@functools.lru_cache(maxsize=None)
def page_ids(url):
    code, ids = retried(lambda: page_read(url))
    if code != 200:
        raise UnreadablePage(f"{code} {url}")
    return ids


def local_ids(site, url):
    path = os.path.join(site, url[len(config.SITE_ROOT) + 1:] or "index.html")
    with open(path, encoding="utf-8") as f:
        return frozenset(re.findall(r'\bid="([^"]+)"', f.read()))


def check_links(text, report, site=None):
    for url in sorted({html.unescape(u) for u, _ in LINK.findall(text)}):
        code, _ = retried(lambda: (status_of(url), None))
        if transient(code) or code == 403:
            report.unavailable("link", f"{code} {url}")
        else:
            report.check(code == 200, "link", f"{code} {url}")
        page, _, anchor = url.partition("#")
        if code == 200 and anchor and page.startswith(config.SITE_ROOT + "/"):
            try:
                ids = local_ids(site, page) if site else page_ids(page)
            except UnreadablePage as e:
                report.unavailable("anchor", f"#{anchor} on {e}")
            else:
                report.check(anchor in ids, "anchor", f"#{anchor} on {page}" + (f" in {site}" if site else ""))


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


def check_count(api, client, sim, fails, total, report, cache, url=None, old=None):
    run = api_run(api, client, sim)
    if run is None:
        report.check(False, f"{client} {sim}", "no run in the API")
        return
    real = result_doc(run, cache)[2]
    report.check(real[0] == fails and total in (None, real[1]), f"{client} {sim}",
                 f"digest {fails} failed, hive result JSON {real[0]}/{real[1]} ({result_file(run)})")
    if url is not None:
        report.check(f"suiteid={result_file(run)}" in url, f"{client} {sim} link", url)
    log = run_simlog(run)
    if not log:
        report.unavailable(f"{client} {sim} release", f"{result_file(run)} no longer in the hive listing")
        return
    release = index.release_from_simlog(sources.hive_simlog_head(log))
    expected = run["release"] if old else api["eips"]["newest_release"]
    report.check(release == expected and (not old or release_short(release) == old), f"{client} {sim} release", f"sim log names {release}")


@functools.cache
def listing_by_file():
    return {row["fileName"]: row for row in sources.hive_listing()}


def run_simlog(run):
    return listing_by_file().get(result_file(run), {}).get("simLog")


def check_coverage(api, client, sim, count, maximum, report, cache):
    run = api_run(api, client, sim)
    peers = [api_run(api, c, sim) for c in api["clients"]]
    actual = max(result_doc(r, cache)[2][1] for r in peers if r and r["release"] == run["release"])
    report.check(actual == maximum and count * 10 < actual * 9, f"{client} {sim} ran fewer tests",
                 f"digest {count} of {maximum}, largest Hive result {actual}")


def check_part(api, client, part, report, cache, fewer=False):
    age = AGE.search(part)
    if age:
        part = part[:age.start()]
    if (m := PART_COUNT.match(part)):
        url, fails, total, sim, old, count, maximum = m.groups()
        run = api_run(api, client, sim)
        if fails == "unknown result":
            report.check(bool(run) and not digest.known_result(run), f"{client} {sim}", "unknown result")
        else:
            check_count(api, client, sim, int(fails), int(total or count) if total or count else None, report, cache, html.unescape(url), old)
        if fewer or maximum:
            if run and count and total in (None, count):
                check_coverage(api, client, sim, int(count), int(maximum), report, cache)
            else:
                report.check(False, "coverage", part)
    elif (m := PART_ZERO.match(part)):
        total, sim = m.groups()
        run = api_run(api, client, sim)
        check_count(api, client, sim, 0, int(total) if total else None, report, cache)
    elif (m := PART_MISSING.match(part)):
        sim = m[2]
        run = api_run(api, client, sim)
        ok = run is None if not m.group(1) else bool(run) and not run.get("complete")
        report.check(ok, f"{client} {m.group(2)}", part)
    elif (m := PART_REPRODUCE.match(part)):
        url = html.unescape(m.group(1))
        has = any(r.get("reproduce") and r.get("fails") for r in api["clients"][client].get("runs") or [])
        return report.check(has and url == f"{config.SITE_ROOT}/client-{client}.html#reproduce", f"{client} reproduce", f"{url}, API command: {has}")
    elif (m := PART_OLD.match(part)):
        run = api_run(api, client, m.group(1)) or {}
        return report.check(str(run.get("release", "")).endswith("@" + m.group(2)), f"{client} {m.group(1)}", f"digest {part}, API {run.get('release')}")
    else:
        return report.check(False, f"{client} result", f"unrecognised part {part!r}")
    if run and api["eips"].get("snapshot"):
        expected = digest.run_age(api, run)
        if expected or age:
            report.check(bool(age) and age[1] == expected, f"{client} {sim} age", f"digest {part}, expected {expected}")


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
        elif (m := FEWER.match(line)) and m[1] in LABELS:
            for part in m[2].split(" · "):
                check_part(api, LABELS[m[1]], part, report, cache, fewer=True)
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
        if (m := RESULT_CHANGE.match(line)) and m.group(1) in LABELS and (m.group(3) or m.group(5)):
            check_run_result(api, LABELS[m.group(1)], m.group(2), int(m.group(3) or m.group(5)), report, cache)
            if m.group(4):
                run = api_run(api, LABELS[m[1]], m[2])
                report.check(run and run.get("ntests") == int(m[4]), "changed test count", line)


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


def check_release(text, api, report):
    lines = text.splitlines()
    tag = next((m.group(1) for line in lines if (m := TITLE_RELEASE.match(line))), None)
    new = next((m.group(1) for line in lines if (m := NEW_RELEASE.match(line))), None)
    if tag is None and new is None:
        return
    newest = api["eips"]["newest_release"]
    if tag is not None:
        report.check(tag == newest, "newest test release", f"digest {tag}, snapshot {newest}")
    if new is not None:
        report.check(new == release_short(newest), "new test release", f"digest {new}, snapshot {newest}")

    release = next((r for r in digest.api_releases(api) or [] if r["tag"] == newest), {})
    commit = api["eips"].get("release_commit") or release.get("commit")
    if commit:
        actual = digest.github_json(f"commits/{quote(newest, safe='')}")["sha"]
        report.check(actual == commit, "release commit", f"snapshot {commit}, {newest} {actual}")


def check_title(text, api, report):
    for line in text.splitlines():
        if (m := TITLE.match(line)):
            report.check(m.group(1) == digest.utc(api["eips"]["snapshot"], "%Y-%m-%d %H:%M"), "snapshot time", f"digest {m.group(1)}, API {api['eips']['snapshot']}")


def check_header(text, api, report):
    for line in text.splitlines():
        if (m := HEADER.match(line)):
            report.check(m.group(1) == digest.day(api["eips"]["snapshot"]), "snapshot day", f"digest {m.group(1)}, API {api['eips']['snapshot']}")


def check_devnet_links(text, api, report):
    specs, trackers = DEVNET_SPEC.findall(text), DEVNET_TRACKER.findall(text)
    if not specs and not trackers:
        return
    newest = api["eips"]["newest_release"]
    notes = (github_releases().get(newest) or {}).get("body") or ""
    for url, slug, name in specs:
        report.check(slug == name and name in notes, "devnet spec", f"{name}: named in the {newest} release notes: {name in notes}")
    for url in trackers:
        report.check(url in notes, "test release tracker", f"{url}: in the {newest} release notes: {url in notes}")


def check_run_result(api, client, sim, fails, report, cache):
    run = api_run(api, client, sim)
    old = release_short(run["release"]) if run and run.get("release") else None
    check_count(api, client, sim, fails, None, report, cache, old=old)


def check_notification(note, api, report, cache):
    m = NOTIFICATION.match(note)
    if m is None:
        report.check(not re.search(r"\d", note) or note.endswith("no current data") or " weekly · no current data · :warning: " in note,
                     "notification", note)
        return
    report.check(m.group(2) == digest.day(api["eips"]["snapshot"]), "notification day", f"digest {m.group(2)}, API {api['eips']['snapshot']}")
    newest = api["eips"]["newest_release"]
    report.check(m.group(3) == newest, "notification release", f"digest {m.group(3)}, snapshot {newest}")
    for part in m.group(4).split(" · "):
        check_notification_part(part, api, report, cache)


def check_notification_part(part, api, report, cache):
    if part.startswith("failing: "):
        for item in part.removeprefix("failing: ").split(", "):
            c = NOTE_CLIENT.match(item)
            if c and c.group(1) in LABELS:
                check_run_result(api, LABELS[c.group(1)], c.group(3), int(c.group(2)), report, cache)
            else:
                report.check(False, "notification client", f"unrecognised {item!r}")
    elif part == "all clients clean":
        for client in config.CLIENTS:
            for sim in digest.simulators_of(api, client):
                check_count(api, client, digest.sim_name(sim), 0, None, report, cache)
    elif part.startswith("no changes since "):
        print(f"note {part}: compared with the saved state of the earlier post, no primary source")
    elif re.search(r"\d", part) and not part.startswith(":warning: "):
        report.check(False, "notification", f"unrecognised part {part!r}")


def check_payload(payload, report):
    found = payload.get("blocks") or []
    report.check(0 < len(found) <= digest.MAX_BLOCKS, "block count", f"{len(found)} of at most {digest.MAX_BLOCKS}")
    header = found[0] if found else {}
    report.check(header.get("type") == "header" and header["text"]["type"] == "plain_text" and len(header["text"]["text"]) <= digest.MAX_HEADER,
                 "header block", f"{len(header.get('text', {}).get('text', ''))} of at most {digest.MAX_HEADER} characters")
    for n, block in enumerate(found[1:], 1):
        if block["type"] == "section":
            size = len(block["text"]["text"])
            report.check(block["text"]["type"] == "mrkdwn" and block.get("expand") is True and 0 < size <= digest.MAX_SECTION,
                         f"section {n}", f"{size} of at most {digest.MAX_SECTION} characters, expand {block.get('expand')}")
        elif block["type"] == "context":
            sizes = [len(e["text"]) for e in block["elements"]]
            report.check(len(sizes) <= digest.MAX_CONTEXT_ELEMENTS and max(sizes) <= digest.MAX_SECTION, f"context {n}", f"{len(sizes)} elements of {sizes} characters")
        else:
            report.check(False, f"block {n}", f"unexpected type {block['type']}")
    shown = len(digest.visible(digest.preview(found)))
    report.check(shown <= digest.MAX_VISIBLE, "visible length", f"{shown} of at most {digest.MAX_VISIBLE}")
    report.check(payload.get("unfurl_links") is False and payload.get("unfurl_media") is False, "unfurl", "links and media not unfurled")
    report.check("://" not in payload.get("text", "") and "<" not in payload.get("text", ""), "notification without URLs", payload.get("text", ""))


def read_digest(path):
    raw = open(path).read()
    try:
        payload = json.loads(raw)
    except ValueError:
        return raw, None
    return digest.preview(payload["blocks"]), payload


def check_footer(text, api, report):
    for line in text.splitlines():
        if (m := META.match(line)):
            report.check(m[1] == str(config.META_EIP), "meta EIP", line)
        if (m := FOOTER.match(line)) and m.group(1):
            real = len(digest.state(api)["pending"])
            report.check(int(m.group(1)) == real, "open spec PRs", f"digest {m.group(1)}, API changes.json {real}")


def recent_section(text):
    lines = text.splitlines()
    at = next((i for i, line in enumerate(lines) if RECENT_HEAD.match(line)), None)
    if at is None:
        return None, []
    recent = []
    for line in lines[at + 1:]:
        if line.startswith("_") and line.endswith("_"):
            continue
        if not line.startswith("• "):
            break
        recent.append(line)
    return lines[at], recent


@functools.lru_cache(maxsize=1)
def github_releases():
    found = {}
    for page in range(1, 11):
        rows = digest.github_json(f"releases?per_page=100&page={page}")
        found.update({r["tag_name"]: r for r in rows})
        if len(rows) < 100:
            break
    return found


def tracked_release(tag):
    return index.release_line(tag) is not None


def check_recent_releases(name, parts, span, report):
    shown = set()
    for part in parts.split(" · "):
        m = RELEASE_PART.match(part)
        if m is None:
            report.check(False, "test release", f"unrecognised part {part!r}")
            continue
        tag, shown_day = f"{name}@{m.group(2) or m.group(3)}", m.group(4)
        shown.add(tag)
        real = github_releases().get(tag)
        published = real and real.get("published_at") and digest.parse_time(real["published_at"])
        report.check(bool(published) and published.strftime("%Y-%m-%d") == shown_day and span[0] <= published <= span[1], f"release {tag}",
                     f"digest {shown_day}, GitHub release published {real and real.get('published_at')} created {real and real.get('created_at')}")
        if m.group(1):
            want = f"{config.GITHUB}/{config.EELS_REPO}/releases/tag/{quote(tag, safe='')}"
            report.check(html.unescape(m.group(1)) == want, f"release {tag} link", m.group(1))
    return shown


def releases_in_window(span):
    return {tag for tag, r in github_releases().items() if tracked_release(tag) and r.get("published_at") and span[0] <= digest.parse_time(r["published_at"]) <= span[1]}


def meta_ref(repo, api):
    eips = api["eips"]
    head = (eips.get("meta") or {}).get("head")
    moves = eips.get("stage_moves")
    if not head and moves:
        head = max(moves, key=lambda move: digest.parse_time(move["date"]))["commit"]
    if head and re.fullmatch(r"[0-9a-f]+", head):
        return head
    return sources.git(repo, "rev-list", "-1", f'--before={eips["snapshot"]}', config.EIPS_BRANCH).strip()


def stage_history(repo, ref):
    path = f"EIPS/eip-{config.META_EIP}.md"
    raw = sources.git(repo, "log", ref, "--format=%H%x09%cI", "--", path)
    rows = [line.split("\t") for line in raw.splitlines() if "\t" in line]
    return [(sha, date, index.meta_stages(sources.git(repo, "show", f"{sha}:{path}"))) for sha, date in rows]


def stage_moves_in_window(repo, span, ref):
    found = []
    history = stage_history(repo, ref)
    for (sha, stamp, stages), (_, _, before) in zip(history, history[1:] + [(None, None, {})]):
        when = digest.parse_time(stamp)
        if not span[0] <= when <= span[1]:
            continue
        for eip in before.keys() | stages.keys():
            old, new = set(before.get(eip, [])), set(stages.get(eip, []))
            for start, end in zip_longest(sorted(old - new), sorted(new - old)):
                found.append((sha[:10], when.date().isoformat(), eip, start, end))
    return found


def check_stage_group(key, group, remaining, report):
    if counted := re.fullmatch(r"(\d+) (?:(\w+) )?(?:→ (\w+)|removed)", group):
        removed = [m for m in remaining if m[:2] == key and m[3:] == counted.groups()[1:]]
        report.check(len(removed) == int(counted[1]), "stage change count", f"{group}, history {len(removed)}")
        for move in removed:
            remaining.remove(move)
        return
    match = STAGE_GROUP.match(group)
    if not match:
        report.check(False, "stage move", f"unrecognised group {group!r}")
        return
    for eip in re.findall(r"EIP-(\d+)", match[1]):
        move = (*key, eip, match[2], match[3])
        report.check(move in remaining, f"EIP-{eip} stage move", f"{key[0]} {key[1]} {match[2] or 'added'} → {match[3] or 'removed'}")
        if move in remaining:
            remaining.remove(move)


def check_window_moves(repo, lines, span, report, api):
    remaining = stage_moves_in_window(repo, span, meta_ref(repo, api))
    for line in lines:
        if m := RECENT_STAGE.match(line):
            for group in m[4].split("; "):
                check_stage_group((m[2] or m[3], m[1]), group, remaining, report)
    missing = sorted(f"{sha} EIP-{eip} {start} → {end}" for sha, _, eip, start, end in remaining)
    report.check(not missing, "stage moves in window", f"EIP-{config.META_EIP} history, missing {missing}")


def check_weekly_moves(text, api, report, prev):
    since = re.search(r"^(?:\*Since |No changes since )(\d{4}-\d\d-\d\d)", text, re.M)
    if not since:
        return
    start = digest.parse_time(prev["snapshot"]) if prev else digest.parse_time(since[1] + "T00:00:00Z")
    span = start + timedelta(microseconds=1), digest.parse_time(api["eips"]["snapshot"])
    repo = sources.ensure_repo("EIPs.git", config.EIPS_REPO, f"+refs/heads/{config.EIPS_BRANCH}:refs/heads/{config.EIPS_BRANCH}")
    check_window_moves(repo, text.splitlines(), span, report, api)


def check_untested_commit(repo, eip, commit, subject, shown_day, report):
    real_subject, date = sources.git(repo, "log", "-1", "--format=%s%x09%cI", commit).strip().rsplit("\t", 1)
    touched = sources.git(repo, "log", "-1", "--format=%H", commit, "--", f"EIPS/eip-{eip}.md").strip()
    day_ok = shown_day is None or digest.parse_time(date).strftime("%Y-%m-%d") == shown_day
    ok = (real_subject == subject or subject == f"commit {commit[:8]}") and day_ok and touched.startswith(commit)
    report.check(ok, f"EIP-{eip} spec commit", f"{commit[:10]} {date} {real_subject!r}, changes eip-{eip}.md: {bool(touched.startswith(commit))}")


def spec_revisions(repo, eip):
    path = f"EIPS/eip-{eip}.md"
    raw = sources.git(repo, "log", config.EIPS_BRANCH, "--no-abbrev", "--raw", "--format=%x00%H%x09%cI", "--", path)
    revisions = []
    for chunk in raw.split("\x00")[1:]:
        lines = chunk.strip().splitlines()
        sha, date = lines[0].split("\t")
        blob = next((line.split()[3] for line in lines[1:] if line.startswith(":") and line.endswith(path)), None)
        if blob and set(blob) != {"0"}:
            revisions.append((sha, digest.parse_time(date), blob))
    return revisions


def commits_after_tested_versions(eips_repo, tag):
    eels = sources.ensure_repo("execution-specs.git", config.EELS_REPO, f"+refs/tags/{tag}:refs/tags/{tag}")
    tag_date = digest.parse_time(sources.git(eels, "log", "-1", "--format=%cI", tag).strip())
    found = {}
    for test_dir in sources.git(eels, "ls-tree", "--name-only", tag, f"{config.TEST_ROOT}/").split():
        named = re.match(r"eip(\d+)_", test_dir.rsplit("/", 1)[-1])
        if not named:
            continue
        eip = named[1]
        try:
            version = (index.parse_pins(sources.git(eels, "show", f"{tag}:{test_dir}/spec.py")).get(eip) or {}).get("blob")
        except subprocess.CalledProcessError:
            continue
        revisions = spec_revisions(eips_repo, eip)
        if not version or not revisions:
            continue
        blob = next((b for sha, _, b in revisions if sha == version), version)
        tested = next((i for i, (_, when, b) in enumerate(revisions) if b == blob and when <= tag_date), len(revisions))
        if tested:
            found[eip] = [sha for sha, _, _ in revisions[:tested]]
    return found


def untested_section(text):
    lines = text.splitlines()
    at = next((i for i, line in enumerate(lines) if UNTESTED_HEAD.match(line)), None)
    if at is None:
        return None, []
    shown = []
    for line in lines[at + 1:]:
        if not line.startswith("• "):
            break
        shown.append(line)
    return lines[at], shown


def expected_label(stage):
    return stage if stage and stage not in (digest.SCOPE_STAGE, digest.COUNTED_STAGE) else None


def check_stage_label(repo, ref, eip, label, report):
    stage = meta_stage(repo, ref, eip)
    report.check(label == expected_label(stage), f"EIP-{eip} stage label", f"digest {label or 'none'}, EIP-{config.META_EIP} at {ref} {stage or 'not listed'}")


def check_untested(text, api, report, prev):
    head, lines = untested_section(text)
    if head is None:
        return
    m = UNTESTED_HEAD.match(head)
    newest = api["eips"]["newest_release"]
    report.check(m[2] == release_short(newest), "spec commits release", f"digest tests {m[2]}, snapshot {newest}")
    repo = sources.ensure_repo("EIPs.git", config.EIPS_REPO, f"+refs/heads/{config.EIPS_BRANCH}:refs/heads/{config.EIPS_BRANCH}")
    ref = meta_ref(repo, api)
    real = commits_after_tested_versions(repo, newest)
    named = EIP_NAME.findall(m[3])
    for eip, label in named:
        check_stage_label(repo, ref, eip, label or None, report)
    shown, more = [], 0
    for line in lines:
        if (c := RECENT_SPEC.match(line)) and m[1] == "Spec":
            eip, label, commit, subject, shown_day = c[2], c[3], c[4], html.unescape(c[5]), c[1]
        elif (c := SPEC.match(line)) and m[1] == "New spec":
            eip, label, commit, subject, shown_day = c[1], c[2], c[3], html.unescape(c[4]), None
        elif (c := MORE_SPEC.match(line)):
            more = int(c[1])
            continue
        else:
            report.check(False, "spec commit", f"unrecognised line {line!r}")
            continue
        check_untested_commit(repo, eip, commit, subject, shown_day, report)
        report.check(any(sha.startswith(commit) for sha in real.get(eip, [])), f"EIP-{eip} spec commit not in tests",
                     f"{commit[:10]} is after the EIP-{eip} version pinned by {newest}")
        if label:
            check_stage_label(repo, ref, eip, label, report)
        shown.append((eip, commit))
    if m[1] == "New spec" and prev is None:
        report.unavailable("new spec commits", "needs --prev, the saved state of the earlier post")
        return
    seen = prev["behind"] if m[1] == "New spec" else {}
    want = {eip: [sha for sha in shas if sha not in set(seen.get(eip) or [])] for eip, shas in real.items()}
    want = {eip: shas for eip, shas in want.items() if shas}
    total = sum(len(shas) for shas in want.values())
    report.check(len(shown) + more == total and sorted(e for e, _ in named) == sorted(want), "spec commits not in tests",
                 f"digest {len(shown)} shown + {more} more in {', '.join('EIP-' + e for e, _ in named)}; "
                 f"{config.EELS_REPO} {newest} pins and {config.EIPS_REPO} history: {total} in {', '.join('EIP-' + e for e in sorted(want, key=digest.eip_key))}")


def check_recent(text, api, report):
    head, lines = recent_section(text)
    if head is None:
        return
    report.check(int(RECENT_HEAD.match(head).group(1)) == digest.WINDOW_DAYS, "dated window", f"digest {head}, {digest.WINDOW_DAYS} days to the snapshot {api['eips']['snapshot']}")
    span = digest.window(api)
    repo = sources.ensure_repo("EIPs.git", config.EIPS_REPO, f"+refs/heads/{config.EIPS_BRANCH}:refs/heads/{config.EIPS_BRANCH}")
    releases = set()
    for line in lines:
        if (m := RECENT_RELEASES.match(line)):
            releases |= check_recent_releases(m.group(1), m.group(2), span, report)
        elif RECENT_STAGE.match(line):
            continue
        elif line != "• no dated changes":
            report.check(False, "dated change", f"unrecognised line {line!r}")
    want = releases_in_window(span)
    if not releases and RELEASES_MISSING.search(text):
        print(f"note test releases in window: the digest says the site API lacks them; GitHub releases {sorted(want)}")
    else:
        report.check(releases == want, "test releases in window", f"digest {sorted(releases)}, GitHub releases {sorted(want)}")
    check_window_moves(repo, lines, span, report, api)


def check_scope(text, api, report):
    m = next((m for line in text.splitlines() if (m := SCOPE.match(line))), None)
    if m is None:
        return
    repo = sources.ensure_repo("EIPs.git", config.EIPS_REPO, f"+refs/heads/{config.EIPS_BRANCH}:refs/heads/{config.EIPS_BRANCH}")
    ref = meta_ref(repo, api)
    stages = index.meta_stages(sources.git(repo, "show", f"{ref}:EIPS/eip-{config.META_EIP}.md"))
    scheduled = sorted((e for e, s in stages.items() if s and s[0] == digest.SCOPE_STAGE), key=digest.eip_key)
    counted = sum(1 for s in stages.values() if s and s[0] == digest.COUNTED_STAGE)
    shown = [] if m.group(1) == "none" else [e.removeprefix("EIP-") for e in m.group(1).split(", ")]
    report.check(shown == scheduled, "scheduled EIPs", f"digest {', '.join(shown) or 'none'}, EIP-{config.META_EIP} at {ref} {', '.join(scheduled) or 'none'}")
    report.check(int(m.group(2)) == counted, "considered EIPs", f"digest {m.group(2)}, EIP-{config.META_EIP} at {ref} {counted}")


def saved_state_numbers(text, report, prev=None):
    head, untested = untested_section(text)
    section = set(recent_section(text)[1]) | (set(untested) if head and (head.startswith("*Spec") or prev) else set())
    for line in text.splitlines():
        if line not in section and any(p.match(line) for p in SAVED_STATE) and re.search(r"\d", digest.visible(line)):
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


def check_stage_move(repo, ref, eip, move, commit, report):
    target = None if move.startswith("dropped") else move.rsplit(" ", 1)[-1]
    head = meta_stage(repo, ref, eip)
    report.check(head == target, f"EIP-{eip} stage", f"digest {target}, EIP-{config.META_EIP} at {ref} {head}")
    if commit:
        before, after = meta_stage(repo, f"{commit}^", eip), meta_stage(repo, commit, eip)
        report.check(after == target and before != after, f"EIP-{eip} stage commit", f"{commit[:8]} moved it {before} -> {after}")


def check_stage_line(repo, ref, move, items, report):
    for item in items.split(", "):
        m = STAGE_EIP.match(item)
        if m is None:
            report.check(False, "stage move", f"unrecognised item {item!r}")
            continue
        check_stage_move(repo, ref, m.group(2) or m.group(3), html.unescape(move), m.group(1), report)


def check_spec(text, api, report):
    lines = text.splitlines()
    if not any(BEHIND.match(l) or BEHIND_SUMMARY.match(l) or STAGE.match(l) for l in lines):
        return
    repo = sources.ensure_repo("EIPs.git", config.EIPS_REPO, f"+refs/heads/{config.EIPS_BRANCH}:refs/heads/{config.EIPS_BRANCH}")
    for line in lines:
        if (m := BEHIND.match(line)):
            base, head, eip, count = m.group(1), m.group(2), m.group(3), int(m.group(4))
            path = f"EIPS/eip-{eip}.md"
            real = len(sources.git(repo, "rev-list", f"{base}..{head}", "--", path).split())
            newest = digest.eip_rows(api)[eip]["head"]
            report.check(real == count, f"EIP-{eip} commits behind", f"digest {count}, {config.EIPS_REPO} {real} commits {base[:8]}..{head[:8]}")
            report.check(newest == head, f"EIP-{eip} spec head", f"snapshot head of {path} is {newest[:8]}")
        elif (m := BEHIND_SUMMARY.match(line)):
            eips, commits = behind_counts(repo, api)
            report.check((int(m.group(1)), int(m.group(2))) == (eips, commits), "tests behind spec", f"digest {m.group(1)} EIPs {m.group(2)} commits, {config.EIPS_REPO} {eips} EIPs {commits} commits")
        elif (m := STAGE.match(line)):
            check_stage_line(repo, meta_ref(repo, api), m.group(1), m.group(2), report)


def local_site(api):
    return os.path.dirname(os.path.abspath(api)) if os.path.isdir(api) else None


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m eipproof.digestcheck", description="check every link and number of a digest preview against its sources")
    p.add_argument("digest", help="Slack payload written by eipproof.cli digest --payload-out, or the text it prints")
    p.add_argument("--api", required=True, help="the site API the digest was made from, URL or directory")
    p.add_argument("--prev", help="saved state for the exact start of a weekly comparison")
    p.add_argument("--allow-unavailable", action="store_true", help="accept a no-current-data notice")
    args = p.parse_args(argv)
    text, payload = read_digest(args.digest)
    api, report, cache = digest.load(args.api), Report(), {}
    if " weekly · no current data" in text.splitlines()[0] or " weekly* · no current data" in text.splitlines()[0]:
        report.check(args.allow_unavailable, "availability", "no current data")
    elif api.get("errors"):
        report.unavailable("site API", "; ".join(api["errors"]))
        return report.result()
    if payload is not None:
        check_payload(payload, report)
        report.run(check_notification, payload["text"], api, report, cache)
    report.run(check_links, text, report, local_site(args.api))
    report.run(check_release, text, api, report)
    report.run(check_clients, text, api, report, cache)
    report.run(check_result_changes, text, api, report, cache)
    report.run(check_images, text, api, report, cache)
    report.run(check_spec, text, api, report)
    report.run(check_title, text, api, report)
    report.run(check_header, text, api, report)
    report.run(check_devnet_links, text, api, report)
    report.run(check_footer, text, api, report)
    report.run(check_recent, text, api, report)
    prev = digest.read_state(args.prev) if args.prev else None
    report.run(check_untested, text, api, report, prev)
    report.run(check_weekly_moves, text, api, report, prev)
    report.run(check_scope, text, api, report)
    saved_state_numbers(text, report, prev)
    check_unrecognised(text, report)
    return report.result()


if __name__ == "__main__":
    sys.exit(main())
