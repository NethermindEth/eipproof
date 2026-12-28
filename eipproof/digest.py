import http.client
import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone

from . import config
from .chain import release_short
from .render import COUNT_ORDER, COUNT_WORD

MAX_CELL_CHANGES = 8
MAX_AGE = timedelta(hours=24)
MAX_AHEAD = timedelta(hours=1)
LAST_WEEK = (timedelta(days=5), timedelta(days=9))
PAGES_RUNS = f"https://github.com/{config.SELF_REPO}/actions/workflows/pages.yml"
REQUIRED = {"eips": ("fork", "snapshot", "newest_release", "eips"), "changes": ("pending",),
            "status": ("source", "snapshot"), "client": ("cells",)}
SPEC_PRS_SOURCE = "spec-prs"
STATE_KEYS = {"snapshot": str, "newest_release": str, "stages": dict, "cells": dict, "behind": dict, "pending": list}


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

    api = {"eips": read("eips.json"), "changes": read("changes.json"),
           "clients": {c: read(f"client/{c}.json") for c in config.CLIENTS}, "status": read("status.json")}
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


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def eip_key(eip):
    return (int(eip) if eip.isdigit() else 0, eip)


def state(api):
    eips = api["eips"]
    pending = {f'{p["repo"]}#{p["number"]}' for p in api["changes"]["pending"]}
    return {
        "source": "live",
        "snapshot": eips["snapshot"],
        "newest_release": eips["newest_release"],
        "stages": {e["eip"]: (e["stage"] or ["?"])[0] for e in eips["eips"]},
        "cells": {c: {cell["eip"]: cell["headline"] for cell in api["clients"][c]["cells"]} for c in config.CLIENTS},
        "behind": {e["eip"]: e["eels_todo"]["head"] for e in eips["eips"]
                   if (e.get("eels_todo") or {}).get("kind") == "eels-update"},
        "pending": sorted(pending),
    }


def stage_line(stages, tested=None):
    counts = {}
    for s in stages.values():
        counts[s] = counts.get(s, 0) + 1
    order = [s for s in config.TRACKED_STAGES if s in counts] + sorted(s for s in counts if s not in config.TRACKED_STAGES)
    parts = ", ".join(f"{counts[s]} {s}" for s in order)
    return f"*EIPs*: {len(stages)} tracked: {parts}" + ("" if tested is None else f"; {tested} with tests")


def client_lines(api, pages):
    lines = []
    for c in config.CLIENTS:
        cells = api["clients"][c]["cells"]
        counts = {}
        for cell in cells:
            counts[cell["headline"]] = counts.get(cell["headline"], 0) + 1
        parts = []
        for h in COUNT_ORDER + sorted(h for h in counts if h not in COUNT_ORDER):
            if h not in counts:
                continue
            part = f"{counts[h]} {COUNT_WORD.get(h, h)}"
            if h == "fail":
                part += " (" + ", ".join(link(pages[cell["eip"]], f'EIP-{cell["eip"]}')
                                         for cell in sorted(cells, key=lambda x: eip_key(x["eip"])) if cell["headline"] == "fail") + ")"
            parts.append(part)
        lines.append(f"• {config.CLIENT_LABEL[c]}: {' · '.join(parts) if parts else 'no cells'}")
    return lines


def stale_line(api, newest):
    out = []
    for c in config.CLIENTS:
        rels = {}
        for cell in api["clients"][c]["cells"]:
            if cell["headline"] == "stale-release":
                r = release_short(cell["links"]["run"].get("release"))
                rels[r] = rels.get(r, 0) + 1
        for r in sorted(rels):
            out.append(f"{config.CLIENT_LABEL[c]} on {r} ({plural(rels[r], 'EIP')})")
    body = "; ".join(out) if out else "none"
    return f"*Old test release* (newest {release_short(newest)}): {body}"


def behind_lines(api):
    rows = [e for e in api["eips"]["eips"] if (e.get("eels_todo") or {}).get("kind") == "eels-update"]
    if not rows:
        return ["*Spec newer than tests*: none"]
    lines = ["*Spec newer than tests*:"]
    for e in sorted(rows, key=lambda x: eip_key(x["eip"])):
        t = e["eels_todo"]
        lines.append(f'• {link(t["diff_url"], "EIP-" + e["eip"])}: {plural(t["behind"], "commit")}, '
                     f'newest {utc(t["head_date"], "%Y-%m-%d")} ({t["head"][:8]})')
    return lines


def pending_line(pending):
    by_repo = {}
    for p in pending:
        repo = p.split("#", 1)[0]
        by_repo[repo] = by_repo.get(repo, 0) + 1
    parts = ", ".join(f"{repo.split('/', 1)[-1]} {n}" for repo, n in sorted(by_repo.items()))
    return f"*Open spec PRs*: {len(pending)}" + (f" ({parts})" if parts else "") + f" · {link(config.SITE_ROOT + '/changes.html', 'list')}"


def open_spec_prs_line(now, spec_prs_failure):
    if spec_prs_failure:
        return f'*Open spec PRs*: {link(spec_prs_failure["url"], "the open spec PR list could not be read")}'
    return pending_line(now["pending"])


def since_head(prev, now):
    gap = parse_time(now["snapshot"]) - parse_time(prev["snapshot"])
    if LAST_WEEK[0] <= gap <= LAST_WEEK[1]:
        return f'*Since last week* ({utc(prev["snapshot"], "%Y-%m-%d")})'
    return f'*Since {utc(prev["snapshot"], "%Y-%m-%d")}*'


def release_line(release):
    return release.rpartition("@")[0]


def week_lines(prev, now, with_tests=True, with_pending=True):
    if prev is None:
        return ["_Week-over-week starts with the next digest._"]
    lines = []
    if with_tests and release_line(prev["newest_release"]) != release_line(now["newest_release"]):
        lines.append(f'test release line changed: {escape(prev["newest_release"])} → {escape(now["newest_release"])}')
        with_tests = False
    elif with_tests and prev["newest_release"] != now["newest_release"]:
        lines.append(f'newest tests {release_short(prev["newest_release"])} → {release_short(now["newest_release"])}')
    for eip in sorted(set(prev["stages"]) | set(now["stages"]), key=eip_key):
        a, b = prev["stages"].get(eip), now["stages"].get(eip)
        if a is None:
            lines.append(f"EIP-{eip} added as {b}")
        elif b is None:
            lines.append(f"EIP-{eip} dropped (was {a})")
        elif a != b:
            lines.append(f"EIP-{eip} {a} → {b}")
    changed = []
    for c in config.CLIENTS if with_tests else ():
        old, new = prev["cells"].get(c, {}), now["cells"].get(c, {})
        for eip in sorted(set(old) & set(new), key=eip_key):
            if old[eip] != new[eip]:
                changed.append(f"{config.CLIENT_LABEL[c]} EIP-{eip}: {COUNT_WORD.get(old[eip], old[eip])} → {COUNT_WORD.get(new[eip], new[eip])}")
    lines += changed[:MAX_CELL_CHANGES]
    if len(changed) > MAX_CELL_CHANGES:
        lines.append(f"and {len(changed) - MAX_CELL_CHANGES} more cell changes")
    for eip in sorted(set(prev["behind"]) | set(now["behind"]), key=eip_key) if with_tests else ():
        a, b = prev["behind"].get(eip), now["behind"].get(eip)
        if b and a != b:
            lines.append(f"EIP-{eip} spec moved past tests")
        elif a and not b:
            lines.append(f"EIP-{eip} tests caught up with spec")
    old_p, new_p = set(prev["pending"]), set(now["pending"])
    if with_pending and old_p != new_p:
        lines.append(f"open spec PRs {len(old_p)} → {len(new_p)} (+{len(new_p - old_p)} opened, −{len(old_p - new_p)} merged or closed)")
    head = since_head(prev, now)
    if not lines:
        return [f"{head}: no changes"]
    return [f"{head}:"] + [f"• {line}" for line in lines]


def title_text(api):
    eips = api["eips"] if isinstance(api.get("eips"), dict) else {}
    meta = eips.get("meta") if isinstance(eips.get("meta"), dict) else {}
    name = meta.get("name") or config.META_NAME
    return f'*{escape(str(name))} weekly* · {link(config.SITE_ROOT + "/", "eipproof")}'


def unavailable_text(api, now):
    return "\n".join([f"{title_text(api)} · no current data",
                      f":warning: {escape(unavailable_reason(api, now))}",
                      f'{link(config.SITE_ROOT + "/", "site")} · {link(PAGES_RUNS, "pages workflow runs")}']) + "\n"


def partial_text(api, prev):
    now = state(api)
    spec_prs_failure = spec_prs_problem(api)
    lines = [f'{title_text(api)} · snapshot {utc(api["eips"]["snapshot"])}',
             ":warning: test results left out, a source failed:"]
    lines += [f'• {link(p["url"], p["source"])}: {escape(p["problem"])}' for p in source_problems(api)]
    lines.append(stage_line(now["stages"]))
    lines.append(open_spec_prs_line(now, spec_prs_failure))
    lines += week_lines(prev, now, with_tests=False, with_pending=spec_prs_failure is None)
    return "\n".join(lines) + "\n"


def partial_state(api, prev):
    if prev is None:
        return None
    now = state(api)
    carried = {**now, "cells": prev["cells"], "newest_release": prev["newest_release"], "behind": prev["behind"]}
    return {**carried, "pending": prev["pending"]} if spec_prs_problem(api) else carried


def spec_prs_only_state(api, prev):
    if prev is None:
        return None
    return {**state(api), "pending": prev["pending"]}


def render(api, prev=None, spec_prs_failure=None):
    now = state(api)
    eips = api["eips"]
    pages = {e["eip"]: e["page"] for e in eips["eips"]}
    tested = len({cell["eip"] for c in config.CLIENTS for cell in api["clients"][c]["cells"]})
    lines = [f'{title_text(api)} · snapshot {utc(eips["snapshot"])} · tests {release_short(eips["newest_release"])}']
    lines.append(stage_line(now["stages"], tested))
    lines.append(f'*Clients vs {release_short(eips["newest_release"])}*:')
    lines += client_lines(api, pages)
    lines.append(stale_line(api, eips["newest_release"]))
    lines += behind_lines(api)
    lines.append(open_spec_prs_line(now, spec_prs_failure))
    lines += week_lines(prev, now, with_pending=spec_prs_failure is None)
    return "\n".join(lines) + "\n"


def read_state(path):
    try:
        with open(path) as f:
            prev = json.load(f)
        if not all(isinstance(prev.get(key), kind) for key, kind in STATE_KEYS.items()):
            return None
        if prev.get("source") != "live":
            return None
        parse_time(prev["snapshot"])
        return prev
    except (OSError, ValueError, AttributeError):
        return None


def digest(api, prev, now):
    kind = mode(api, now)
    if kind == "normal":
        return kind, render(api, prev), state(api)
    if kind == "partial" and only_spec_prs_failed(api):
        return kind, render(api, prev, spec_prs_problem(api)), spec_prs_only_state(api, prev)
    if kind == "partial":
        return kind, partial_text(api, prev), partial_state(api, prev)
    return kind, unavailable_text(api, now), None


def clock():
    return datetime.now(timezone.utc)


def main(args):
    prev = read_state(args.prev) if args.prev else None
    kind, text, new_state = digest(load(args.api), prev, clock())
    print(text, end="")
    if args.mode_out:
        with open(args.mode_out, "w") as f:
            f.write(kind + "\n")
    if args.state_out and new_state is not None:
        with open(args.state_out, "w") as f:
            json.dump(new_state, f, indent=1, sort_keys=True)
            f.write("\n")
