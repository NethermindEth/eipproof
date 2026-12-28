import html
import http.client
import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from . import config
from .chain import release_short

FORMAT = 2
MAX_VISIBLE = 1800
MAX_RAW = 3900
MAX_GROUPS = 3
MAX_SPEC_COMMITS = 6
FEW_SPEC_COMMITS = 3
DROPS = ("failure groups after the first", f"spec commits after {FEW_SPEC_COMMITS}", "per-EIP tests behind spec", "stage commit links")
LINK = re.compile(r"<[^|>]+\|([^>]+)>")
MAX_AGE = timedelta(hours=24)
MAX_AHEAD = timedelta(hours=1)
PAGES_RUNS = f"https://github.com/{config.SELF_REPO}/actions/workflows/pages.yml"
REQUIRED = {"eips": ("fork", "snapshot", "newest_release", "eips"), "changes": ("pending",),
            "status": ("source", "snapshot"), "client": ("cells",)}
SPEC_PRS_SOURCE = "spec-prs"
STATE_KEYS = {"format": int, "snapshot": str, "newest_release": str, "stages": dict, "results": dict, "behind": dict, "pending": list}
DEVNET_TAG = re.compile(r"^(.+?-devnet-\d+)")
NO_STATE = "no saved state from an earlier post"


def fetch(src, rel):
    if "://" in src:
        with urllib.request.urlopen(f"{src.rstrip('/')}/{rel}", timeout=30) as r:
            return json.load(r)
    with open(os.path.join(src, rel)) as f:
        return json.load(f)


def load(src):
    errors = []

    def read(rel):
        try:
            return fetch(src, rel)
        except (OSError, ValueError, http.client.HTTPException) as e:
            errors.append(f"{rel} could not be read ({type(e).__name__}: {e})")
            return None

    def read_optional(rel):
        try:
            return fetch(src, rel)
        except (OSError, ValueError, http.client.HTTPException):
            return None

    api = {"eips": read("eips.json"), "changes": read("changes.json"),
           "clients": {c: read(f"client/{c}.json") for c in config.CLIENTS}, "status": read("status.json"),
           "releases": read_optional("releases.json")}
    api["errors"] = errors
    return api


def parse_time(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc)


def age_text(delta):
    hours = int(abs(delta).total_seconds() // 3600)
    return plural(hours // 24, "day") if hours >= 48 else plural(hours, "hour")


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


def mode(api, now):
    if unavailable_reason(api, now):
        return "unavailable"
    return "partial" if source_problems(api) else "normal"


def escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def link(url, text):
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
    sims = api["clients"][client].get("simulators")
    return sims if isinstance(sims, list) else []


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


def run_on_newest(run, newest):
    return run.get("release") == newest


def failing(run, newest):
    return run_on_newest(run, newest) and run.get("complete") and (run.get("fails") or 0) > 0


def clean(run, newest):
    return run_on_newest(run, newest) and run.get("complete") and run.get("fails") == 0


def client_runs(api, client):
    by_sim = {run.get("simulator"): run for run in runs_of(api, client) or []}
    return [(sim, by_sim.get(sim)) for sim in simulators_of(api, client)]


def has_runs(api, client):
    return runs_of(api, client) is not None and bool(simulators_of(api, client))


def client_failing(api, client, newest):
    return has_runs(api, client) and any(run and failing(run, newest) for _, run in client_runs(api, client))


def client_clean(api, client, newest):
    return has_runs(api, client) and all(run and clean(run, newest) for _, run in client_runs(api, client))


def primary_run(api, client, newest):
    runs = [run for _, run in client_runs(api, client) if run and failing(run, newest)]
    grouped = [run for run in runs if run.get("failure_groups")]
    return (grouped or runs or [None])[0]


def run_link(run):
    return run["url"].split("&suitename=", 1)[0]


def run_part(sim, run, newest):
    name = sim_name(sim)
    if run is None:
        return f"no {name} run"
    if not run.get("complete"):
        return f"no complete {name} run"
    if not run_on_newest(run, newest):
        return f'{name} on {escape(release_short(run.get("release") or "an unknown release"))}'
    if run.get("fails") == 0:
        return f"0 {name}"
    return link(run_link(run), f'{run["fails"]} {name}')


def client_line(api, client, newest):
    parts = [run_part(sim, run, newest) for sim, run in client_runs(api, client)]
    return f'*{link(client_page(client), label(client))}*: {" · ".join(parts)}'


def group_text(group):
    eip = f'EIP-{group["eip"]} ' if group.get("eip") else ""
    return f'{eip}`{escape(str(group["test"]))}` {group["count"]}'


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


def clients_without_runs(api):
    return [c for c in config.CLIENTS if not has_runs(api, c)]


def client_lines(api, group_limit=MAX_GROUPS):
    newest = api["eips"]["newest_release"]
    with_runs = [c for c in config.CLIENTS if has_runs(api, c)]
    lines = kept([f"*Failed tests*, newest hive run of each simulator, on {escape(release_short(newest))}:"] if with_runs else [])
    failing_first = sorted((c for c in with_runs if not client_clean(api, c, newest)),
                           key=lambda c: not client_failing(api, c, newest))
    for c in failing_first:
        lines += kept([client_line(api, c, newest)]) + loose(group_line(c, primary_run(api, c, newest), group_limit), "failure groups")
    clean_clients = [c for c in config.CLIENTS if client_clean(api, c, newest)]
    if clean_clients:
        sims = sorted({sim_name(s) for c in clean_clients for s in simulators_of(api, c)})
        lines += kept([f"*0 failed* in {', '.join(sims)}: {', '.join(label(c) for c in clean_clients)}"])
    missing = clients_without_runs(api)
    if missing:
        lines += kept([f"_Hive runs missing from the site API: {', '.join(label(c) for c in missing)}_"])
    return lines


def failing_clients(api):
    newest = api["eips"]["newest_release"]
    return [c for c in config.CLIENTS if client_failing(api, c, newest)]


def has_command(api, client):
    return any(run and run.get("reproduce") for _, run in client_runs(api, client))


def reproduce_line(api):
    clients = [c for c in failing_clients(api) if has_command(api, c)]
    if not clients:
        return []
    pages = ", ".join(link(client_page(c) + "#reproduce", label(c)) for c in clients)
    return [f"*Reproduce*: hive command on the page of {pages}"]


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


def devnet_lines(api):
    devnets = client_devnets(api)
    lines = []
    if devnets:
        common = max(sorted(set(devnets.values())), key=lambda d: list(devnets.values()).count(d))
        lines.append(f"*Devnet*: hive images under test: {escape(common)}")
        lines += [f"• {label(c)} image: {escape(d)}" for c, d in devnets.items() if d != common]
        lines += [f"• {label(c)}: no image tag" for c in config.CLIENTS if c not in devnets]
    links = devnet_links(api)
    if links:
        return kept(lines) + loose([("" if lines else "*Devnet*: ") + " · ".join(links)], "devnet links")
    return kept(lines)


def footer(api, spec_prs_failure):
    site = link(config.SITE_ROOT + "/", "eipproof")
    if spec_prs_failure:
        return f'{site} · {link(spec_prs_failure["url"], "open spec PR list could not be read")}'
    count = len(state(api)["pending"])
    return f'{site} · {link(config.SITE_ROOT + "/changes.html", plural(count, "open spec PR"))}'


def title(api):
    eips = api["eips"]
    meta = eips.get("meta") if isinstance(eips.get("meta"), dict) else {}
    name = meta.get("name") or config.META_NAME
    return f'*{escape(str(name))} weekly* · {utc(eips["snapshot"])}'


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


def stage_changes(api, prev, now, per_commit=True):
    lines = []
    for move, eips in stage_moves(prev, now).items():
        if not per_commit and any(stage_url(api, e) for e in eips):
            lines.append(f'• Stage {escape(move)}, see {link(meta_log(api), f"EIP-{meta_eip(api)} log")}: {", ".join(f"EIP-{e}" for e in eips)}')
            continue
        by = f", by EIP-{meta_eip(api)} commit" if any(stage_url(api, e) for e in eips) else ""
        lines.append(f'• Stage {escape(move)}{by}: {", ".join(stage_eip(api, e) for e in eips)}')
    return lines


def compared(prev_run, run):
    return prev_run is not None and run is not None and prev_run.get("release") == run.get("release")


def result_change(client, sim, prev_run, run):
    name = f"{label(client)} {sim_name(sim)}"
    if prev_run["complete"] and not run["complete"]:
        return "worse", f'• {name}: no complete run (was {prev_run["fails"]} failed)'
    if not prev_run["complete"] and run["complete"]:
        return "better", f'• {name}: complete run again, {run["fails"]} failed'
    if run["complete"] and run["fails"] != prev_run["fails"]:
        kind = "worse" if run["fails"] > prev_run["fails"] else "better"
        return kind, f'• {name}: {prev_run["fails"]} → {run["fails"]} failed'
    return None


def result_changes(prev, now):
    found = {"worse": [], "better": []}
    for c in config.CLIENTS:
        old, new = prev["results"].get(c) or {}, now["results"].get(c) or {}
        for sim in config.SIMULATORS:
            if compared(old.get(sim), new.get(sim)):
                change = result_change(c, sim, old[sim], new[sim])
                if change:
                    found[change[0]].append(change[1])
    return found


def subject_of(api, eip, commit):
    rows = (eip_rows(api).get(eip) or {}).get("spec_commits") or []
    return next((r for r in rows if r.get("commit") == commit), None)


def spec_commit_line(api, eip, commit):
    row = subject_of(api, eip, commit) or {}
    url = commit_link(commit)
    return f'• EIP-{eip} spec: {link(url, row.get("subject") or "commit " + commit[:8])}'


def spec_changes(api, prev, now, limit=MAX_SPEC_COMMITS):
    lines = []
    for eip in sorted(now["behind"], key=eip_key):
        seen = set(prev["behind"].get(eip) or [])
        lines += [spec_commit_line(api, eip, c) for c in now["behind"][eip] if c not in seen]
    if len(lines) > limit:
        more = len(lines) - limit
        lines = lines[:limit] + [f'• {link(config.SITE_ROOT + "/changes.html", plural(more, "more spec commit"))}']
    return lines


def change_lines(api, prev, now, with_tests=True, spec_limit=MAX_SPEC_COMMITS, per_commit=True):
    if not with_tests:
        return kept(stage_changes(api, prev, now))
    found = result_changes(prev, now)
    return (kept(release_change(prev, now) + stage_changes(api, prev, now, per_commit) + found["worse"])
            + loose(found["better"], "better results") + loose(spec_changes(api, prev, now, spec_limit), "spec commits"))


def since(prev):
    return f'*Since {day(prev["snapshot"])}*'


def reset_line(reason):
    return f"_Comparison reset: {escape(reason)}; changes are listed from the next post._"


def failing_line(api):
    clients = failing_clients(api)
    missing = clients_without_runs(api)
    text = ", ".join(link(client_page(c), label(c)) for c in clients) if clients else "none"
    if missing:
        text += f"; hive runs missing for {', '.join(label(c) for c in missing)}"
    return f"Failing clients: {text}"


def quiet_text(api, prev):
    return lines_text([title(api), f'No changes since {day(prev["snapshot"])}.', failing_line(api)])


def what_changed(api, prev, reason, spec_limit=MAX_SPEC_COMMITS, per_commit=True):
    reason = reason or (NO_STATE if prev is None else reset_reason(prev, state(api)))
    if reason:
        return kept([reset_line(reason)]), False
    lines = change_lines(api, prev, state(api), spec_limit=spec_limit, per_commit=per_commit)
    return kept([since(prev) + ":"]) + lines, not lines


def dropped_line(level, cut=()):
    what = ", ".join(DROPS[:level] + tuple(cut))
    return f'_Left out to fit Slack: {what}; {link(config.SITE_ROOT + "/", "see the site")}._'


def body(api, prev, reason, level):
    changed = what_changed(api, prev, reason, FEW_SPEC_COMMITS if level >= 2 else MAX_SPEC_COMMITS, level < 4)[0]
    behind = behind_summary(api) if level >= 3 else behind_lines(api)
    lines = (kept(title_lines(api)) + changed + client_lines(api, 1 if level else MAX_GROUPS) + loose(reproduce_line(api), "reproduce line")
             + loose(behind, "tests behind spec") + devnet_lines(api))
    return lines + kept([dropped_line(level)] if level else [])


def render(api, prev=None, spec_prs_failure=None, reason=None):
    if what_changed(api, prev, reason)[1]:
        return quiet_text(api, prev)
    last = footer(api, spec_prs_failure)
    for level in range(len(DROPS) + 1):
        lines = body(api, prev, reason, level)
        if fits(assembled(lines, last)):
            return assembled(lines, last)
    return trimmed(lines[:-1], last)


def lines_text(lines):
    return "\n".join(lines) + "\n"


def visible(text):
    return html.unescape(LINK.sub(r"\1", text))


def fits(text):
    return len(text) <= MAX_RAW and len(visible(text)) <= MAX_VISIBLE


def assembled(lines, last):
    return lines_text([line for line, _ in lines] + [last])


def trimmed(lines, last):
    cut = []
    while not fits(assembled(lines + cut_note(cut), last)) and any(what for _, what in lines):
        lines, what = without_last_loose(lines)
        cut = cut if what in cut else cut + [what]
    return assembled(lines + cut_note(cut), last)


def cut_note(cut):
    return kept([dropped_line(len(DROPS), tuple(cut))]) if cut else []


def without_last_loose(lines):
    at = max(i for i, (_, what) in enumerate(lines) if what)
    return lines[:at] + lines[at + 1:], lines[at][1]


def unavailable_text(api, now):
    eips = api["eips"] if isinstance(api.get("eips"), dict) else {}
    meta = eips.get("meta") if isinstance(eips.get("meta"), dict) else {}
    name = meta.get("name") or config.META_NAME
    return lines_text([f"*{escape(str(name))} weekly* · no current data",
                       f":warning: {escape(unavailable_reason(api, now))}",
                       f'{link(config.SITE_ROOT + "/", "site")} · {link(PAGES_RUNS, "pages workflow runs")}'])


def partial_text(api, prev, reason=None):
    now = state(api)
    spec_prs_failure = spec_prs_problem(api)
    lines = [title(api), ":warning: test results left out, a source failed:"]
    lines += [f'• {link(p["url"], p["source"])}: {escape(p["problem"])}' for p in source_problems(api)]
    reason = reason or (NO_STATE if prev is None else reset_reason(prev, now))
    if reason:
        lines.append(reset_line(reason))
    else:
        lines += [since(prev) + ":"] + ([line for line, _ in change_lines(api, prev, now, with_tests=False)] or ["• no stage changes"])
    return trimmed(kept(lines), footer(api, spec_prs_failure))


def partial_state(api, prev):
    if prev is None or reset_reason(prev, state(api)):
        return None
    now = state(api)
    carried = {**now, "results": prev["results"], "newest_release": prev["newest_release"], "behind": prev["behind"]}
    return {**carried, "pending": prev["pending"]} if spec_prs_problem(api) else carried


def spec_prs_only_state(api, prev):
    if prev is None or reset_reason(prev, state(api)):
        return None
    return {**state(api), "pending": prev["pending"]}


def saved_state(path):
    try:
        with open(path) as f:
            prev = json.load(f)
    except OSError:
        return None, NO_STATE
    except ValueError:
        return None, "the saved state could not be read"
    if not isinstance(prev, dict) or not all(isinstance(prev.get(k), kind) for k, kind in STATE_KEYS.items()) or prev["format"] != FORMAT:
        return None, "the saved state is from an older digest format"
    if prev.get("source") != "live":
        return None, "the saved state was not taken from live data"
    try:
        parse_time(prev["snapshot"])
    except (ValueError, AttributeError):
        return None, "the saved state could not be read"
    return prev, None


def read_state(path):
    return saved_state(path)[0]


def digest(api, prev, now, reason=None):
    kind = mode(api, now)
    if kind == "normal":
        return kind, render(api, prev, reason=reason), state(api)
    if kind == "partial" and only_spec_prs_failed(api):
        return kind, render(api, prev, spec_prs_problem(api), reason), spec_prs_only_state(api, prev)
    if kind == "partial":
        return kind, partial_text(api, prev, reason), partial_state(api, prev)
    return kind, unavailable_text(api, now), None


def clock():
    return datetime.now(timezone.utc)


def main(args):
    prev, reason = saved_state(args.prev) if args.prev else (None, NO_STATE)
    kind, text, new_state = digest(load(args.api), prev, clock(), reason)
    print(text, end="")
    if args.mode_out:
        with open(args.mode_out, "w") as f:
            f.write(kind + "\n")
    if args.state_out and new_state is not None:
        with open(args.state_out, "w") as f:
            json.dump(new_state, f, indent=1, sort_keys=True)
            f.write("\n")
