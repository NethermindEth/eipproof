import html
import http.client
import json
import os
import re
import sys
import traceback
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from . import config, runstate, sources, upstream
from .chain import release_short

FORMAT = 2
MAX_VISIBLE = 1800
MAX_RAW = 3900
MAX_GROUPS = 3
MAX_SPEC_COMMITS = 6
FEW_SPEC_COMMITS = 3
DROPS = ("failure groups after the first", f"spec commits after {FEW_SPEC_COMMITS}", "per-EIP tests behind spec", "stage commit links", "release links", "reproduce links", "devnet links")
WHOLE = {"failure groups": DROPS[0], "spec commits": DROPS[1], "tests behind spec": DROPS[2]}
LINK = re.compile(r"<[^|>]+\|([^>]+)>")
MAX_AGE = timedelta(hours=24)
MAX_RUN_AGE = runstate.MAX_RUN_AGE
MAX_AHEAD = timedelta(hours=1)
PAGES_RUNS = f"https://github.com/{config.SELF_REPO}/actions/workflows/pages.yml"
REQUIRED = {"eips": ("fork", "snapshot", "newest_release", "eips"), "changes": ("pending",),
            "status": ("source", "snapshot"), "client": ("cells",)}
SPEC_PRS_SOURCE = "spec-prs"
STATE_KEYS = {"format": int, "snapshot": str, "newest_release": str, "stages": dict, "results": dict, "behind": dict, "pending": list}
DEVNET_TAG = re.compile(r"^(.+?-devnet-\d+)")
NO_STATE = "no saved state from an earlier post"
OLD_FORMAT = "the saved state is from an older digest format"
FIRST_POST = "_First post in this format: client results are compared from the next post._"
NO_RESULT_BASELINE = "_Client results are compared from the next post._"
MAX_SECTION = 3000
MAX_HEADER = 150
MAX_BLOCKS = 50
MAX_CONTEXT_ELEMENTS = 10
LINK_DROPS = 4
WINDOW_DAYS = 28
ALL_TIME = (datetime.min.replace(tzinfo=timezone.utc), datetime.max.replace(tzinfo=timezone.utc))
SCOPE_STAGE = runstate.SCOPE_STAGE
COUNTED_STAGE = "Considered"
NO_MOVES = "_Fork stage moves could not be read._"


def fetch(src, rel):
    if "://" in src:
        with urllib.request.urlopen(f"{src.rstrip('/')}/{rel}", timeout=30) as r:
            return json.load(r)
    with open(os.path.join(src, rel)) as f:
        return json.load(f)


def load(src):
    errors = []

    def read(rel, failures=errors):
        try:
            return fetch(src, rel)
        except (OSError, ValueError, http.client.HTTPException) as e:
            failures.append(f"{rel} could not be read ({type(e).__name__}: {e})")
            return None

    optional = []
    api = {"eips": read("eips.json"), "changes": read("changes.json"),
           "clients": {c: read(f"client/{c}.json") for c in config.CLIENTS}, "status": read("status.json"),
           "releases": read("releases.json", optional)}
    api["release_error"] = bool(optional)
    api["errors"] = errors
    return api


parse_time = runstate.parse_time
age_text = runstate.age_text


def require(value, kind, name):
    if not isinstance(value, kind):
        raise ValueError(f"invalid {name}")


def validate_client(doc):
    require(doc["cells"], list, "cells")
    for cell in doc["cells"]:
        require(cell["links"], dict, "cell links")
    if doc.get("runs") is not None:
        require(doc["runs"], list, "runs")
    for run in doc.get("runs") or []:
        require(run["simulator"], str, "simulator")
        require(run["url"], str, "run URL")
        for field in ("fails", "ntests"):
            if run.get(field) is not None:
                require(run[field], int, field)
        for group in run.get("failure_groups") or []:
            require(group["test"], str, "failure group test")
            require(group["count"], int, "failure group count")


def validate_eips(doc):
    if doc["newest_release"]:
        require(doc["newest_release"], str, "newest release")
    for row in doc["eips"]:
        require(row["eip"], str, "EIP number")
        todo = row.get("eels_todo") or {}
        if todo.get("kind") == "eels-update":
            require(todo["behind"], int, "commits behind")
            for commit in todo.get("changes") or [todo["head"]]:
                require(commit, str, "spec commit")
    for move in doc.get("stage_moves") or []:
        parse_time(move["date"])
        for field in ("commit", "eip"):
            require(move[field], str, field)
        for field in ("from", "to"):
            if move[field] is not None:
                require(move[field], str, field)


def missing_key(api):
    docs = [("eips.json", api["eips"], REQUIRED["eips"]), ("changes.json", api["changes"], REQUIRED["changes"]),
            ("status.json", api["status"], REQUIRED["status"])]
    docs += [(f"client/{c}.json", api["clients"][c], REQUIRED["client"]) for c in config.CLIENTS]
    for rel, doc, keys in docs:
        if not isinstance(doc, dict):
            return f"{rel} is not a JSON object"
        for key in keys:
            if key not in doc:
                return f"{rel} lacks {key}"
    try:
        validate_eips(api["eips"])
        for doc in api["clients"].values():
            validate_client(doc)
        state(api)
        source_problems(api)
        parse_time(api["eips"]["snapshot"])
        parse_time(api["status"]["snapshot"])
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as e:
        return f"API data is malformed ({type(e).__name__}: {e})"
    return None


def source_problems(api):
    problems = api["status"].get("source_problems") or []
    return [{"source": str(p["source"]), "problem": str(p["problem"]), "url": str(p["url"])} for p in problems]


def spec_prs_problem(api):
    return next((p for p in source_problems(api) if p["source"] == SPEC_PRS_SOURCE), None)


def only_spec_prs_failed(api):
    problems = source_problems(api)
    return bool(problems) and all(p["source"] == SPEC_PRS_SOURCE for p in problems)


def unavailable_reason(api, now):
    if api.get("errors"):
        return api["errors"][0]
    problem = missing_key(api)
    if problem:
        return problem
    status, eips = api["status"], api["eips"]
    snapshot = parse_time(eips["snapshot"])
    if status["source"] != "live":
        return f'site shows the {utc(status["snapshot"])} snapshot, live data failed; data is {age_text(now - parse_time(status["snapshot"]))} old'
    if parse_time(status["snapshot"]) != snapshot:
        return f'status.json snapshot {utc(status["snapshot"])} differs from eips.json snapshot {utc(eips["snapshot"])}'
    if now - snapshot > MAX_AGE:
        return f'data is from {utc(eips["snapshot"])}, {age_text(now - snapshot)} old'
    if snapshot - now > MAX_AHEAD:
        return f'data is dated {utc(eips["snapshot"])}, {age_text(snapshot - now)} in the future'
    if not eips["newest_release"]:
        return "eips.json names no newest test release"
    return None


def release_unconfirmed(api):
    skipped = api["status"].get("source_checks_skipped") if isinstance(api.get("status"), dict) else None
    reasons = ["the check for newer test release lines could not run"] if isinstance(skipped, list) and any(
        isinstance(s, dict) and s.get("url") == upstream.RELEASE_LINES_URL for s in skipped) else []
    if api.get("release_tag_unchecked"):
        reasons.append(f'the {api["eips"]["newest_release"]} tag lookup failed')
    return reasons


def release_unconfirmed_lines(api):
    reasons = release_unconfirmed(api)
    return on("warning", kept([f':warning: The newest test release could not be confirmed: {escape("; ".join(reasons))}.'])) if reasons else []


def mode(api, now):
    if unavailable_reason(api, now):
        return "unavailable"
    return "partial" if source_problems(api) or hive_warning(api) else "normal"


def escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def link(url, text):
    if not isinstance(url, str) or not re.fullmatch(r"https?://[^/|<>\s?#][^|<>\s]*", url, re.I):
        return escape(text)
    return f"<{url}|{escape(text)}>"


def utc(stamp, fmt="%Y-%m-%d %H:%M UTC"):
    return parse_time(stamp).strftime(fmt)


def day(stamp):
    return utc(stamp, "%Y-%m-%d")


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def eip_key(eip):
    return (int(eip) if eip.isdigit() else 0, eip)


def label(client):
    return config.CLIENT_LABEL[client]


def sim_name(simulator):
    return simulator.rpartition("/")[2].removeprefix("consume-")


def release_line(release):
    return release.rpartition("@")[0]


def release_url(tag):
    return f"{config.GITHUB}/{config.EELS_REPO}/releases/tag/{quote(tag, safe='')}"


def client_page(client):
    return f"{config.SITE_ROOT}/client-{client}.html"


def hive_group(api):
    urls = {doc.get("listing_url") for doc in api["clients"].values() if doc.get("listing_url")}
    return min(urls).rsplit("/", 1)[0] if urls else None


def runs_of(api, client):
    runs = api["clients"][client].get("runs")
    return runs if isinstance(runs, list) else None


def simulators_of(api, client):
    return config.SIMULATORS


def run_result(run):
    return {"release": run.get("release"), "ntests": run.get("ntests"), "fails": run.get("fails"), "complete": bool(run.get("complete"))}


def results(api):
    out = {}
    for c in config.CLIENTS:
        runs = runs_of(api, c)
        if runs is not None:
            out[c] = {run["simulator"]: run_result(run) for run in runs}
    return out


def behind(api):
    return {e["eip"]: list(e["eels_todo"].get("changes") or [e["eels_todo"]["head"]]) for e in api["eips"]["eips"]
            if (e.get("eels_todo") or {}).get("kind") == "eels-update"}


def state(api):
    eips = api["eips"]
    return {
        "format": FORMAT,
        "source": "live",
        "fork": eips["fork"],
        "hive": hive_group(api),
        "snapshot": eips["snapshot"],
        "newest_release": eips["newest_release"],
        "stages": {e["eip"]: (e["stage"] or ["?"])[0] for e in eips["eips"]},
        "results": results(api),
        "behind": behind(api),
        "pending": sorted({f'{p["repo"]}#{p["number"]}' for p in api["changes"]["pending"]}),
    }


def eip_rows(api):
    return {e["eip"]: e for e in api["eips"]["eips"]}


run_on_newest = runstate.on_newest
known_result = runstate.known_result
failing = runstate.failing


def client_runs(api, client):
    by_sim = {run.get("simulator"): run for run in runs_of(api, client) or []}
    return [(sim, by_sim.get(sim)) for sim in simulators_of(api, client)]


def run_age(api, run):
    return runstate.run_age(run, api["eips"]["snapshot"])


def configured_runs(api):
    return [run for client in config.CLIENTS for _, run in client_runs(api, client) if run]


def hive_warning(api):
    runs = configured_runs(api)
    if not runs:
        return "No Hive runs match the configured simulators."
    ages = [run_age(api, run) for run in runs]
    if all(ages):
        if "age unknown" in ages:
            return "No Hive run has a confirmed recent end time."
        return f"All Hive runs are over {MAX_RUN_AGE.days} days old."
    return None


def client_failing(api, client):
    return any(run and failing(run) for _, run in client_runs(api, client))


def fewer_tests(api, run):
    return runstate.fewer_tests([r for c in config.CLIENTS for r in runs_of(api, c) or []], run)


def full_results(api):
    newest = api["eips"]["newest_release"]
    return all(run and known_result(run) and run_on_newest(run, newest) and not fewer_tests(api, run) and not run_age(api, run)
               for client in config.CLIENTS for _, run in client_runs(api, client))


def primary_run(api, client):
    runs = [run for _, run in client_runs(api, client) if run and failing(run)]
    grouped = [run for run in runs if run.get("failure_groups")]
    return (grouped or runs or [None])[0]


def run_link(run):
    return run["url"].split("&suitename=", 1)[0]


def run_part(api, sim, run, newest):
    name = sim_name(sim)
    if run is None:
        return f"no {name} run"
    age = run_age(api, run)
    suffix = f" ({age})" if age else ""
    if not run.get("complete"):
        return f"no complete {name} run" + suffix
    maximum = fewer_tests(api, run)
    old = not run_on_newest(run, newest)
    count = run["fails"] if known_result(run) else "unknown result"
    total = f'/{run["ntests"]}' if known_result(run) else ""
    text = f"{count}{total} {name}"
    if old:
        text += f' ({release_short(run.get("release") or "unknown release")})'
    if maximum:
        text += f' ({run["ntests"]} of {maximum} tests)'
    return (link(run_link(run), text) if count or old or maximum else text) + suffix


def client_line(api, client, newest, reproduce=True):
    parts = [run_part(api, sim, run, newest) for sim, run in client_runs(api, client)]
    if reproduce and client_failing(api, client) and has_command(api, client):
        parts.append(link(client_page(client) + "#reproduce", "reproduce"))
    return f'*{link(client_page(client), label(client))}*: {" · ".join(parts)}'


def group_text(group):
    eip = f'EIP-{group["eip"]} ' if group.get("eip") else ""
    test = escape(group["test"]).replace("`", "ʼ")
    return f'{escape(eip)}`{test}` {group["count"]}'


def group_line(client, run, limit):
    groups = (run or {}).get("failure_groups")
    if not groups:
        return []
    parts = [group_text(g) for g in groups[:limit]]
    if len(groups) > limit:
        parts.append(link(client_page(client), f"{len(groups) - limit} more"))
    return [f'_{sim_name(run["simulator"])} failures:_ {" · ".join(parts)}']


def kept(lines):
    return [(line, None) for line in lines]


def loose(lines, what):
    return [(line, what) for line in lines]


def client_lines(api, group_limit=MAX_GROUPS, reproduce=True):
    newest = api["eips"]["newest_release"]
    warning = hive_warning(api)
    lines = on("warning", kept([f":warning: {warning}"])) if warning else []
    head = kept([f"*Failed tests*, newest hive run of each simulator, on {escape(release_short(newest))}:"])
    for client in sorted(config.CLIENTS, key=lambda c: not client_failing(api, c)):
        result = client_line(api, client, newest, reproduce)
        groups = group_line(client, primary_run(api, client), group_limit) if group_limit else []
        lines += on(f"client {client}", head + kept([result]) + loose(groups, "failure groups"))
        head = []
    return lines


def on(topic, pairs):
    return [(line, what, topic) for line, what in pairs]


def failing_clients(api):
    return [c for c in config.CLIENTS if client_failing(api, c)]


def has_command(api, client):
    return any(run and run.get("reproduce") for _, run in client_runs(api, client))


def behind_rows(api):
    return [e for e in api["eips"]["eips"] if (e.get("eels_todo") or {}).get("kind") == "eels-update"]


def behind_summary(api):
    rows = behind_rows(api)
    if not rows:
        return []
    commits = sum(e["eels_todo"]["behind"] for e in rows)
    return [f'*Tests behind spec*: {plural(len(rows), "EIP")}, {plural(commits, "commit")} for test authors to cover, '
            f'{link(config.SITE_ROOT + "/queue.html", "list")}']


def behind_lines(api):
    rows = behind_rows(api)
    if not rows:
        return []
    lines = ["*Tests behind spec*, commits for test authors to cover:"]
    for e in sorted(rows, key=lambda x: eip_key(x["eip"])):
        todo = e["eels_todo"]
        lines.append(f'• {link(todo["diff_url"], "EIP-" + e["eip"])}: {plural(todo["behind"], "commit")}')
    return lines


def image_devnet(image):
    tag = image.rpartition(":")[2] if image else ""
    m = DEVNET_TAG.match(tag)
    return m.group(1) if m else (tag or None)


def client_devnets(api):
    out = {}
    for c in config.CLIENTS:
        images = {image_devnet(cell.get("links", {}).get("run", {}).get("image")) for cell in api["clients"][c]["cells"]}
        images.discard(None)
        if images:
            out[c] = ", ".join(sorted(images))
    return out


def notes(api):
    releases = api.get("releases") if isinstance(api.get("releases"), dict) else {}
    found = releases.get("notes")
    return found if isinstance(found, dict) else {}


def devnet_links(api):
    found = notes(api)
    parts = []
    if found.get("devnet_url") and found.get("devnet"):
        parts.append(link(found["devnet_url"], f'{found["devnet"]} spec'))
    if found.get("tracker_url"):
        parts.append(link(found["tracker_url"], "test release tracker"))
    return parts


def devnet_lines(api, with_links=True):
    devnets = client_devnets(api)
    links = devnet_links(api) if with_links else []
    parts = links[:1]
    others = []
    if devnets:
        common = max(sorted(set(devnets.values())), key=lambda d: list(devnets.values()).count(d))
        parts.append(f"images under test: {escape(common)}")
        others = [f"• {label(c)} image: {escape(d)}" for c, d in devnets.items() if d != common]
        others += [f"• {label(c)}: no image tag" for c in config.CLIENTS if c not in devnets]
    parts += links[1:]
    return kept([f'*Devnet*: {" · ".join(parts)}'] + others if parts else [])


def footer(api, spec_prs_failure):
    site = link(config.SITE_ROOT + "/", "eipproof")
    if spec_prs_failure:
        return f'{site} · {link(spec_prs_failure["url"], "open spec PR list could not be read")}'
    count = len(state(api)["pending"])
    repos = sorted({str(p["repo"]) for p in api["changes"]["pending"]})
    where = " in " + ", ".join(repos) if repos else ""
    return f'{site} · {link(config.SITE_ROOT + "/changes.html", plural(count, "open spec PR") + where)}'


def title(api):
    return f'*{escape(str(meta_name(api)))} weekly* · {utc(api["eips"]["snapshot"])}'


def title_lines(api):
    newest = api["eips"]["newest_release"]
    return [title(api), f"Tests {link(release_url(newest), newest)}"]


def reset_reason(prev, now):
    if prev.get("fork") != now["fork"]:
        return f'the fork changed from {prev.get("fork")} to {now["fork"]}'
    if prev.get("hive") and now["hive"] and prev["hive"] != now["hive"]:
        return f'the hive group changed from {prev["hive"]} to {now["hive"]}'
    if release_line(prev["newest_release"]) != release_line(now["newest_release"]):
        return f'the test release line changed from {prev["newest_release"]} to {now["newest_release"]}'
    return None


def release_change(prev, now):
    if prev["newest_release"] == now["newest_release"]:
        return []
    return [f'• New test release {link(release_url(now["newest_release"]), release_short(now["newest_release"]))} '
            f'(was {escape(release_short(prev["newest_release"]))}); client results are compared from the next post']


def stage_url(api, eip):
    commit = (eip_rows(api).get(eip) or {}).get("stage_commit")
    if not isinstance(commit, dict) or not commit.get("url"):
        return None
    sha = str(commit.get("commit") or "")
    return commit_link(sha) if re.fullmatch(r"[0-9a-f]{12,40}", sha) else commit["url"]


def commit_link(sha):
    return f"{config.GITHUB}/{config.EIPS_REPO}/commit/{sha[:10]}"


def stage_eip(api, eip):
    url = stage_url(api, eip)
    return link(url, f"EIP-{eip}") if url else f"EIP-{eip}"


def stage_moves(prev, now):
    moves = {}
    for eip in sorted(set(prev["stages"]) | set(now["stages"]), key=eip_key):
        a, b = prev["stages"].get(eip), now["stages"].get(eip)
        if a != b:
            move = f"added as {b}" if a is None else f"dropped, was {a}" if b is None else f"{a} → {b}"
            moves.setdefault(move, []).append(eip)
    return moves


def meta_eip(api):
    return (api["eips"].get("meta") or {}).get("eip") or config.META_EIP


def meta_log(api):
    return f"{config.GITHUB}/{config.EIPS_REPO}/commits/{config.EIPS_BRANCH}/EIPS/eip-{meta_eip(api)}.md"


def stage_log_line(api):
    return f'• Stage commits: {link(meta_log(api), f"EIP-{meta_eip(api)} log")}'


def stage_changes(api, prev, now, per_commit=True):
    if api["eips"].get("stage_moves") is not None:
        start = parse_time(prev["snapshot"]) + timedelta(microseconds=1)
        return recent_stage_moves(api, (start, parse_time(now["snapshot"])), per_commit)
    lines, linked = [NO_MOVES], False
    for move, eips in stage_moves(prev, now).items():
        has_commit = any(stage_url(api, e) for e in eips)
        linked = linked or has_commit
        by = f", by EIP-{meta_eip(api)} commit" if has_commit else ""
        names = (stage_eip(api, e) if per_commit else f"EIP-{e}" for e in eips)
        lines.append(f'• Stage {escape(move)}{by}: {", ".join(names)}')
    return lines + ([stage_log_line(api)] if linked and not per_commit else [])


def compared(prev_run, run):
    return prev_run is not None and run is not None and prev_run.get("release") == run.get("release")


def result_change(client, sim, prev_run, run):
    name = f"{label(client)} {sim_name(sim)}"
    if run is None:
        return "worse", f"• {name}: run missing"
    if known_result(prev_run) and run["complete"] and not known_result(run):
        return "worse", f"• {name}: unknown result"
    if known_result(prev_run) and not run["complete"]:
        return "worse", f'• {name}: no complete run (was {prev_run["fails"]} failed)'
    if prev_run.get("complete") and prev_run.get("fails") is not None and known_result(run):
        before, after = prev_run.get("ntests"), run["ntests"]
        if before is not None and abs(after - before) * 10 > before:
            return "coverage", f'• {name}: {prev_run["fails"]} → {run["fails"]} failed, {before} → {after} tests'
        if before is None:
            return None
    if not known_result(prev_run) and known_result(run):
        return "better", f'• {name}: complete run again, {run["fails"]} failed'
    if known_result(run) and run["fails"] != prev_run["fails"]:
        kind = "worse" if run["fails"] > prev_run["fails"] else "better"
        return kind, f'• {name}: {prev_run["fails"]} → {run["fails"]} failed'
    return None


def result_changes(prev, now):
    found = {"worse": [], "better": [], "coverage": []}
    for c in config.CLIENTS:
        old, new = prev["results"].get(c) or {}, now["results"].get(c) or {}
        for sim in config.SIMULATORS:
            if (sim in old and sim not in new) or compared(old.get(sim), new.get(sim)):
                change = result_change(c, sim, old[sim], new.get(sim))
                if change:
                    found[change[0]].append(change[1])
    return found


def subject_of(api, eip, commit):
    rows = (eip_rows(api).get(eip) or {}).get("spec_commits") or []
    return next((r for r in rows if r.get("commit") == commit), None)


def eip_with_stage(api, eip):
    stage = ((eip_rows(api).get(eip) or {}).get("stage") or [None])[0]
    return f"EIP-{eip} ({stage})" if stage and stage not in (SCOPE_STAGE, COUNTED_STAGE) else f"EIP-{eip}"


def untested_heading(api, eips, since_last_post=False):
    tests = f'tests {release_short(api["eips"]["newest_release"])}'
    names = ", ".join(eip_with_stage(api, e) for e in sorted(set(eips), key=eip_key))
    return f'*{"New spec" if since_last_post else "Spec"} commits not in {escape(tests)}*: {escape(names)}'


def untested_section(api, eips, lines, limit, since_last_post=False):
    if not lines:
        return []
    if len(lines) > limit:
        lines = lines[:limit] + [f'• {link(config.SITE_ROOT + "/changes.html", plural(len(lines) - limit, "more spec commit"))}']
    return kept([untested_heading(api, eips, since_last_post)]) + loose(lines, "spec commits")


def spec_commit_line(api, eip, commit):
    row = subject_of(api, eip, commit) or {}
    url = commit_link(commit)
    return f'• {escape(eip_with_stage(api, eip))} spec: {link(url, row.get("subject") or "commit " + commit[:8])}'


def spec_changes(api, prev, now, limit=MAX_SPEC_COMMITS):
    new = [(eip, c) for eip in sorted(now["behind"], key=eip_key) for c in now["behind"][eip] if c not in set(prev["behind"].get(eip) or [])]
    return untested_section(api, [eip for eip, _ in new], [spec_commit_line(api, eip, c) for eip, c in new], limit, since_last_post=True)


def compact_results(lines, compact, change_label="more failures"):
    if not lines or not compact:
        return lines
    groups = {}
    for line in lines:
        name, result = line.split(": ", 1)
        client, simulator = name.rsplit(" ", 1)
        change = result.split(" (", 1)[0] if "→" not in result else change_label
        groups.setdefault((client if compact == 1 else "", change), []).append(simulator)
    if compact == 2:
        return [f'• {len(sims)} runs: {change}' for (_, change), sims in groups.items()]
    return [f'{client} {change}: {", ".join(sims)}' for (client, change), sims in groups.items()]


def change_lines(api, prev, now, with_tests=True, spec_limit=MAX_SPEC_COMMITS, per_commit=True, compact=0):
    if not with_tests:
        return kept(stage_changes(api, prev, now))
    found = result_changes(prev, now) if not hive_warning(api) else {"worse": [], "better": [], "coverage": []}
    results = compact_results(found["worse"], compact) + compact_results(found["coverage"], compact, "test count changed")
    return (kept(release_change(prev, now) + stage_changes(api, prev, now, per_commit) + results)
            + loose(found["better"], "better results"))


def since(prev):
    return f'*Since {day(prev["snapshot"])}*'


def reset_line(reason, hive_unavailable=False):
    if reason in (NO_STATE, OLD_FORMAT):
        if hive_unavailable:
            return "_First post in this format: waiting for fresh Hive results to start comparisons._"
        return FIRST_POST
    return f"_Comparison reset: {escape(reason)}; client results not compared._"


def window(api):
    end = parse_time(api["eips"]["snapshot"])
    return end - timedelta(days=WINDOW_DAYS), end


def dated(stamp, span):
    try:
        return span[0] <= parse_time(stamp) <= span[1]
    except (TypeError, ValueError, AttributeError):
        return False


def api_releases(api):
    doc = api.get("releases")
    found = doc.get("releases") if isinstance(doc, dict) else None
    return found if isinstance(found, list) else None


def published(row):
    return row.get("published") if dated(row.get("published"), ALL_TIME) else None


def release_part(tag, stamp, linked):
    name = release_short(tag)
    return f'{link(release_url(tag), name) if linked else escape(name)} {day(stamp)}'


def recent_releases(api, span, linked=True):
    rows = [r for r in api_releases(api) or [] if isinstance(r, dict) and r.get("tag") and dated(published(r), span)]
    rows.sort(key=lambda r: (parse_time(r["published"]), r["tag"]), reverse=True)
    lines = {}
    for r in rows:
        lines.setdefault(release_line(r["tag"]), []).append(release_part(r["tag"], r["published"], linked))
    return [f'• Test releases {escape(name)}: {" · ".join(parts)}' for name, parts in lines.items()]


def stage_group(pair, eips):
    start, end = pair
    names = ", ".join(f"EIP-{e}" for e in sorted(eips, key=eip_key))
    if (start == "Proposed" and not end and len(eips) > 3) or len(names) > MAX_VISIBLE // 2:
        names = str(len(eips))
    change = f"{start} → {end}" if start and end else f"→ {end}" if end else f"{start} removed"
    return f"{escape(names)} {escape(change)}"


def recent_stage_moves(api, span, per_commit=True):
    moves = api["eips"].get("stage_moves")
    if moves is None:
        return [NO_MOVES]
    lines = []
    for when, sha, groups in runstate.moves_by_commit(moves, lambda stamp: dated(stamp, span), parse_time):
        source = link(commit_link(sha), f"EIP-{meta_eip(api)} commit") if per_commit else escape(sha[:10])
        changes = "; ".join(stage_group(pair, eips) for pair, eips in groups)
        lines.append(f'• {when:%Y-%m-%d} {source}: {changes}')
    return lines


def untested_spec_commits(api, limit):
    rows = [(parse_time(c["date"]), e["eip"], c) for e in api["eips"]["eips"] for c in e.get("spec_commits") or []
            if isinstance(c, dict) and re.fullmatch(r"[0-9a-f]{12,40}", str(c.get("commit") or "")) and dated(c.get("date"), ALL_TIME)]
    rows.sort(key=lambda r: (r[0], eip_key(r[1]), r[2]["commit"]), reverse=True)
    lines = [f'• {day(c["date"])} {escape(eip_with_stage(api, eip))} spec: {link(commit_link(c["commit"]), c.get("subject") or "commit " + c["commit"][:8])}'
             for _, eip, c in rows]
    return untested_section(api, [eip for _, eip, _ in rows], lines, limit)


def release_warning(api):
    return kept(["_releases.json could not be read._"]) if api.get("release_error") else []


def missing_facts(api):
    rows = api["eips"]["eips"]
    releases = api_releases(api)
    missing = ["test releases"] if releases is None and not api.get("release_error") else []
    if releases and not all(isinstance(r, dict) and published(r) for r in releases):
        missing.append("test release publish dates")
    return missing + (["spec commits"] if not any("spec_commits" in r for r in rows) else [])


def recent_lines(api, spec_limit=MAX_SPEC_COMMITS, per_commit=True, release_links=True):
    span = window(api)
    facts = kept(recent_releases(api, span, release_links) + recent_stage_moves(api, span, per_commit))
    missing = missing_facts(api)
    facts += release_warning(api)
    notes = kept([f'_Not in the site API: {", ".join(missing)}_'] if missing else [] if facts else ["• no dated changes"])
    return kept([f"*Last {WINDOW_DAYS} days*:"]) + facts + notes + untested_spec_commits(api, spec_limit)


def scope_line(api):
    rows = api["eips"]["eips"]
    scheduled = sorted((r["eip"] for r in rows if (r.get("stage") or [None])[0] == SCOPE_STAGE), key=eip_key)
    counted = sum(1 for r in rows if (r.get("stage") or [None])[0] == COUNTED_STAGE)
    names = ", ".join(f"EIP-{e}" for e in scheduled) or "none"
    return f'*{SCOPE_STAGE}*: {names} · {link(config.SITE_ROOT + "/", f"{counted} {COUNTED_STAGE}")}'


def what_changed(api, prev, reason, spec_limit=MAX_SPEC_COMMITS, per_commit=True, release_links=True, compact=0):
    reason = reason or (NO_STATE if prev is None else reset_reason(prev, state(api)))
    if reason:
        return kept([reset_line(reason, bool(hive_warning(api)))]), recent_lines(api, spec_limit, per_commit, release_links), False
    now = state(api)
    lines = change_lines(api, prev, now, spec_limit=spec_limit, per_commit=per_commit, compact=compact)
    lines += release_warning(api)
    untested = spec_changes(api, prev, now, spec_limit)
    if not prev["results"] and not hive_warning(api):
        lines += kept([NO_RESULT_BASELINE])
    heading = since(prev)
    if prev.get("results_snapshot") and not hive_warning(api):
        heading += f' (client results since {day(prev["results_snapshot"])})'
    quiet = (not prev.get("results_snapshot") and not lines and not untested and full_results(api) and not source_problems(api)
             and all(prev[k] == now[k] for k in ("results", "pending", "behind", "stages")))
    return [], kept([heading + ":"]) + (lines or kept(["• See current results below."])) + untested, quiet


def dropped_line(drops, missing_groups=()):
    covered = {WHOLE.get(d) for d in drops}
    names = [d for d in drops if d not in covered]
    if missing_groups:
        names[names.index("failure groups")] = "failure groups for " + "/".join(missing_groups)
    what = ", ".join(names)
    return f'_Left out to fit Slack: {what}; {link(config.SITE_ROOT + "/", "see the site")}._'


def detail(api, prev, reason, level, compact=0):
    note, changed, _ = what_changed(api, prev, reason, FEW_SPEC_COMMITS if level >= 2 else MAX_SPEC_COMMITS, level < 4, level < 5, compact)
    behind = behind_summary(api) if level >= 3 else behind_lines(api)
    title_line, release = title_lines(api)
    return (on("title", kept([title_line])) + on("changes", kept([release])) + release_unconfirmed_lines(api) + on("notes", note) + on("changes", changed)
            + client_lines(api, 1 if level else MAX_GROUPS, level < 6) + on("behind", loose(behind, "tests behind spec"))
            + on("scope", kept([scope_line(api)]) + devnet_lines(api, level < 7)))


def applied_drops(api, prev, reason, level):
    texts = [[line for line, _, _ in detail(api, prev, reason, n)] for n in range(level + 1)]
    return tuple(DROPS[n] for n in range(level) if texts[n + 1] != texts[n])


def body(api, prev, reason, level):
    drops = applied_drops(api, prev, reason, level)
    return detail(api, prev, reason, level) + cut_note(drops)


def compose(api, prev, spec_prs_failure, reason, fit, levels):
    note, changes, unchanged = what_changed(api, prev, reason)
    if unchanged:
        quiet = quiet_lines(api, prev)
        if fit(quiet):
            return quiet
    meta = f"EIP-{meta_eip(api)} is {escape(meta_name(api))}’s meta EIP."
    last = on("notes", kept([meta, footer(api, spec_prs_failure)]))
    for level in range(levels + 1):
        lines = body(api, prev, reason, level) + last
        if fit(lines):
            return lines
    drops = applied_drops(api, prev, reason, levels)
    for compact in range(3):
        lines = trimmed(api, detail(api, prev, reason, levels, compact), last, fit, drops)
        if fit(lines):
            return lines
    period = f"in the last {WINDOW_DAYS} days" if note else f'since {day(prev["snapshot"])}'
    return protected_summary(lines, fit, period, len(changes) - 1)


def protected_summary(lines, fit, period, count):
    essential = [row for row in lines if row[2] in ("title", "changes", "warning") or row[2].startswith("client ")]
    summary = on("notes", kept([link(config.SITE_ROOT + "/", "See the site for other details.")]))
    if fit(essential + summary):
        return essential + summary
    clients = [row for row in essential if row[2] != "changes"]
    omitted = f'_Changes {period} left out to fit Slack ({plural(count, "line")})._'
    summary = on("notes", kept([omitted]))
    if fit(clients + summary):
        return clients + summary
    raise ValueError("protected changes exceed the Slack message limit")


def render(api, prev=None, spec_prs_failure=None, reason=None):
    return lines_text(texts_of(compose(api, prev, spec_prs_failure, reason, text_fits, len(DROPS))))


def render_blocks(api, prev=None, spec_prs_failure=None, reason=None):
    return compose(api, prev, spec_prs_failure, reason, blocks_fit(api), len(DROPS) - LINK_DROPS)


def quiet_lines(api, prev):
    return (on("title", kept([title(api)])) + release_unconfirmed_lines(api) + on("changes", kept([f'No changes since {day(prev["snapshot"])}.']))
            + client_lines(api, 0, False))


def texts_of(lines):
    return [line for line, _, _ in lines]


def lines_text(lines):
    return "\n".join(lines) + "\n"


def visible(text):
    return html.unescape(LINK.sub(r"\1", text))


def fits(text):
    return len(text) <= MAX_RAW and len(visible(text)) <= MAX_VISIBLE


def line_limits(lines):
    return all(len(line) <= MAX_SECTION for line, _, _ in lines)


def text_fits(lines):
    return line_limits(lines) and fits(lines_text(texts_of(lines)))


def blocks_fit(api):
    return lambda lines: line_limits(lines) and len(visible(preview(blocks(header_text(api), lines)))) <= MAX_VISIBLE


def engine_failures(api, client):
    return next((run["fails"] for sim, run in client_runs(api, client) if sim_name(sim) == "engine" and run and failing(run)), 0)


def trimmed(api, lines, last, fit, drops=()):
    cut = list(drops)
    missing = []
    result = lines + cut_note(cut) + last
    while not fit(result) and any(what for _, what, _ in lines):
        at = max(i for i, (_, what, _) in enumerate(lines) if what)
        what = lines[at][1]
        if what == "failure groups":
            groups = {i: topic.removeprefix("client ") for i, (_, kind, topic) in enumerate(lines) if kind == what}
            at = min(groups, key=lambda i: engine_failures(api, groups[i]))
            missing.append(label(groups[at]))
            if len(groups) == 1:
                missing.clear()
        lines = lines[:at] + lines[at + 1:]
        if what not in cut:
            cut.append(what)
        result = lines + cut_note(cut, missing) + last
    if not fit(result) and fit is text_fits:
        return [(LINK.sub(r"\1", line) if line.startswith("*<") else line, what, topic) for line, what, topic in result]
    return result


def cut_note(cut, missing_groups=()):
    return on("notes", kept([dropped_line(cut, missing_groups)])) if cut else []


def header_text(api, suffix=None):
    name = str(meta_name(api))
    tail = f" weekly · {suffix or day(api['eips']['snapshot'])}"
    return (name[:MAX_HEADER - len(tail) - 1] + "…" if len(name) + len(tail) > MAX_HEADER else name) + tail


def meta_name(api):
    eips = api["eips"] if isinstance(api.get("eips"), dict) else {}
    meta = eips.get("meta") if isinstance(eips.get("meta"), dict) else {}
    return meta.get("name") or config.META_NAME


def chunks(lines, limit=MAX_SECTION):
    out, current = [], []
    for line in lines:
        while len(line) > limit:
            if current:
                out.append(current)
                current = []
            out.append([line[:limit]])
            line = line[limit:]
        if current and len("\n".join(current + [line])) > limit:
            out.append(current)
            current = []
        current.append(line)
    return out + ([current] if current else [])


def topic_groups(lines):
    groups = {}
    for line, _, topic in lines:
        if topic not in ("title", "notes"):
            groups.setdefault(topic, []).append(line)
    return list(groups.values())


def section(lines):
    return {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}, "expand": True}


def context(lines):
    elements = [{"type": "mrkdwn", "text": "\n".join(part)} for part in chunks(lines)]
    return [{"type": "context", "elements": elements[i:i + MAX_CONTEXT_ELEMENTS]} for i in range(0, len(elements), MAX_CONTEXT_ELEMENTS)]


def blocks(header, lines):
    notes = [line for line, _, topic in lines if topic == "notes"]
    sections = [part for group in topic_groups(lines) for part in chunks(group)]
    tail = context(notes)
    if 1 + len(sections) + len(tail) > MAX_BLOCKS:
        sections = chunks([line for group in topic_groups(lines) for line in group])
    return [{"type": "header", "text": {"type": "plain_text", "text": header, "emoji": True}}] + [section(part) for part in sections] + tail


def block_texts(found):
    texts = []
    for block in found:
        if block["type"] == "context":
            texts += [element["text"] for element in block["elements"]]
        else:
            texts.append(block["text"]["text"])
    return texts


def preview(found):
    return lines_text(block_texts(found))


def slack_payload(text, found=None):
    payload = {"text": text}
    if found is not None:
        payload["blocks"] = found
    return {**payload, "unfurl_links": False, "unfurl_media": False}


def unavailable_lines(api, now):
    return (on("title", kept([f"*{escape(str(meta_name(api)))} weekly* · no current data"]))
            + on("warning", kept([f":warning: {escape(unavailable_reason(api, now))}"]))
            + on("notes", kept([f'{link(config.SITE_ROOT + "/", "site")} · {link(PAGES_RUNS, "pages workflow runs")}'])))


def partial_lines(api, prev, reason=None):
    now = state(api)
    warning = [":warning: test results left out, a source failed:"]
    warning += [f'• {link(p["url"], p["source"])}: {escape(p["problem"])}' for p in source_problems(api)]
    reason = reason or (NO_STATE if prev is None else reset_reason(prev, now))
    if reason:
        changed, note = recent_stage_moves(api, window(api)), [reset_line(reason)]
    else:
        changed, note = [since(prev) + ":"] + ([line for line, _ in change_lines(api, prev, now, with_tests=False)] or ["• no stage changes"]), []
    return (on("title", kept([title(api)])) + on("warning", kept(warning)) + release_unconfirmed_lines(api) + on("notes", kept(note)) + on("changes", kept(changed))
            + on("notes", kept([footer(api, spec_prs_problem(api))])))


def carry_results(now, prev):
    now["results"] = prev["results"]
    if prev["results"]:
        now["results_snapshot"] = prev.get("results_snapshot", prev["snapshot"])


def partial_state(api, prev):
    if prev is None or reset_reason(prev, state(api)):
        return None
    now = state(api)
    carry_results(now, prev)
    carried = {**now, "newest_release": prev["newest_release"], "behind": prev["behind"]}
    return {**carried, "pending": prev["pending"]} if spec_prs_problem(api) else carried


def carried_state(api, prev):
    now = state(api)
    if prev is None or reset_reason(prev, now):
        return {**now, "results": {}} if hive_warning(api) and not source_problems(api) else None
    if hive_warning(api):
        carry_results(now, prev)
    if spec_prs_problem(api):
        now["pending"] = prev["pending"]
    return now


def saved_state(path):
    try:
        with open(path) as f:
            prev = json.load(f)
    except OSError:
        return None, NO_STATE
    except ValueError:
        return None, "the saved state could not be read"
    if not isinstance(prev, dict) or not all(isinstance(prev.get(k), kind) for k, kind in STATE_KEYS.items()) or prev["format"] != FORMAT:
        return None, OLD_FORMAT
    if prev.get("source") != "live":
        return None, "the saved state was not taken from live data"
    try:
        parse_time(prev["snapshot"])
        if "results_snapshot" in prev:
            parse_time(prev["results_snapshot"])
    except (ValueError, AttributeError):
        return None, "the saved state could not be read"
    return prev, None


def read_state(path):
    return saved_state(path)[0]


def message(api, prev, now, reason=None):
    kind = mode(api, now)
    if kind == "unavailable":
        lines = unavailable_lines(api, now)
        return kind, lines, lines, None, header_text(api, "no current data")
    if kind == "partial" and source_problems(api) and not only_spec_prs_failed(api):
        lines = partial_lines(api, prev, reason)
        return kind, lines, lines, partial_state(api, prev), header_text(api)
    failure = spec_prs_problem(api)
    new_state = state(api) if kind == "normal" else carried_state(api, prev)
    return (kind, compose(api, prev, failure, reason, text_fits, len(DROPS)), render_blocks(api, prev, failure, reason),
            new_state, header_text(api))


def digest(api, prev, now, reason=None):
    kind, text_lines, _, new_state, _ = message(api, prev, now, reason)
    return kind, lines_text(texts_of(text_lines)), new_state


def post(api, prev, now, reason=None, check_release=False, dry_run=False):
    try:
        if isinstance(api, str):
            api = load(api)
        if not unavailable_reason(api, now):
            if prev and not dry_run and parse_time(prev["snapshot"]) >= parse_time(api["eips"]["snapshot"]):
                return {"kind": "already-posted", "state": None, "preview": "Snapshot already posted.\n"}
            tag = api["eips"]["newest_release"]
            found = tag_found(tag) if check_release else True
            if found is False:
                return failed_post(f"execution-specs release tag {tag} not found (HTTP 404)")
            if found is None:
                api = {**api, "release_tag_unchecked": True}
        return compose_post(api, prev, now, reason)
    except Exception:
        traceback.print_exc()
        return failed_post("digest could not be built from the site data")


def failed_post(reason):
    title = f"{config.META_NAME} weekly · no current data"
    warning = f":warning: {escape(reason)}"
    found = [{"type": "header", "text": {"type": "plain_text", "text": title}}, section([warning])]
    return {"kind": "unavailable", "state": None, "preview": preview(found),
            "payload": slack_payload(f"{title} · {warning}", found), "fallback": slack_payload(preview(found))}


def compose_post(api, prev, now, reason=None):
    kind, text_lines, block_lines, new_state, header = message(api, prev, now, reason)
    found = blocks(header, block_lines)
    text = preview(found)
    if not text_fits(text_lines) or len(visible(text)) > MAX_VISIBLE:
        return failed_post("digest could not be built from the site data")
    return {"kind": kind, "state": new_state, "preview": text,
            "payload": slack_payload(notification(api, kind, prev, now, reason), found),
            "fallback": slack_payload(lines_text(texts_of(text_lines)))}


def without_urls(text):
    return re.sub(r"\S+://\S+", "(URL left out)", text)


def notification(api, kind, prev, now, reason=None):
    name = escape(str(meta_name(api)))
    if kind == "unavailable":
        return f"{name} weekly · no current data · :warning: {escape(without_urls(unavailable_reason(api, now)))}"
    eips = api["eips"]
    parts = [f"{name} weekly · {day(eips['snapshot'])}", escape(eips['newest_release'])]
    if kind == "partial" and source_problems(api) and not only_spec_prs_failed(api):
        names = ", ".join(escape(p["source"]) for p in source_problems(api))
        return " · ".join(parts + [f":warning: test results left out, a source failed: {names}"])
    if release_unconfirmed(api):
        parts.append(":warning: newest test release not confirmed")
    if what_changed(api, prev, reason)[2]:
        parts.append(f'no changes since {day(prev["snapshot"])}')
    if warning := hive_warning(api):
        parts.append(f":warning: {warning}")
    else:
        parts.append(clients_note(api))
    if spec_prs_problem(api):
        parts.append(":warning: open spec PR list could not be read")
    return " · ".join(parts)


def most_failures(api, client):
    return max((run for _, run in client_runs(api, client) if run and failing(run)), key=lambda run: run["fails"])


def clients_note(api):
    newest = api["eips"]["newest_release"]
    failing_now = failing_clients(api)
    runs = configured_runs(api)
    notes = []
    if failing_now:
        counts = ((c, most_failures(api, c)) for c in failing_now)
        notes.append("failing: " + ", ".join(f'{label(c)} {run["fails"]} {sim_name(run["simulator"])}' for c, run in counts))
    if any(run_age(api, r) for r in runs):
        notes.append("some runs old or undated")
    if not any(known_result(r) for r in runs):
        notes.append("no known results")
    if any(r.get("release") and not run_on_newest(r, newest) for r in runs):
        notes.append("some runs on an older release")
    if any(fewer_tests(api, r) for r in runs):
        notes.append("some clients ran fewer tests")
    if any(r.get("complete") and not known_result(r) for r in runs):
        notes.append("unknown results")
    if notes:
        return " · ".join(notes)
    return "all clients clean" if full_results(api) else "no failures in complete runs, some runs missing"


def clock():
    return datetime.now(timezone.utc)


def write_json(path, doc):
    with open(path, "w") as f:
        json.dump(doc, f, indent=1, ensure_ascii=False)
        f.write("\n")


def github_json(path):
    url = f"https://api.github.com/repos/{config.EELS_REPO}/{path}"

    def read():
        with urllib.request.urlopen(urllib.request.Request(url, headers=sources.UA), timeout=15) as response:
            return json.load(response)

    try:
        return sources.retried(read, tries=3, backoff=1)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        if isinstance(exc, urllib.error.HTTPError) and exc.code == 404:
            raise
        raise OSError(f"GET {url} after three attempts: {sources.failure_text(exc)}") from exc


def tag_found(tag):
    try:
        github_json(f"git/ref/tags/{quote(tag, safe='')}")
    except urllib.error.HTTPError:
        return False
    except OSError as exc:
        print(f"::warning title=release tag::could not check execution-specs tag: {exc}", file=sys.stderr)
        return None
    return True


def main(args):
    prev, reason = saved_state(args.prev) if args.prev else (None, NO_STATE)
    found = post(args.api, prev, clock(), reason, args.check_release, args.dry_run)
    print(found["preview"], end="")
    if args.mode_out:
        with open(args.mode_out, "w") as f:
            f.write(found["kind"] + "\n")
    if found["kind"] == "already-posted":
        return
    if args.payload_out:
        write_json(args.payload_out, found["payload"])
    if args.fallback_out:
        write_json(args.fallback_out, found["fallback"])
    if not args.dry_run and args.state_out and found["state"] is not None:
        with open(args.state_out, "w") as f:
            json.dump(found["state"], f, indent=1, sort_keys=True)
            f.write("\n")
