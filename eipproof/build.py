import base64
import glob
import gzip
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
from urllib.parse import quote, urlencode

from . import codepr, config, diverge, handoff, impact, index, sources, upstream

PENDING_MAX_AGE = timedelta(days=7)
DEVNET_NOTES = "https://notes.ethereum.org/@ethpandaops"
NOTES_DEVNET = re.compile(r"targeting \*\*`([a-z0-9]+-devnet-\d+)`\*\*")
NOTES_TRACKER = re.compile(r"\[test release tracker \(#\d+\)\]\((https://github\.com/ethereum/execution-specs/issues/\d+)\)")


def spec_revisions(eips_repo, eip):
    path = f"EIPS/eip-{eip}.md"
    raw = sources.git(eips_repo, "log", config.EIPS_BRANCH, "--no-abbrev", "--raw", "--format=%x00%H%x09%cI%x09%s", "--", path)
    revs = []
    for chunk in raw.split("\x00")[1:]:
        lines = chunk.strip().splitlines()
        commit, date, subject = lines[0].split("\t", 2)
        blob = next((l.split()[3] for l in lines[1:] if l.startswith(":") and l.endswith(path)), None)
        if blob and set(blob) != {"0"}:
            revs.append({"commit": commit, "date": date, "subject": subject, "blob": blob})
    for i, r in enumerate(reversed(revs)):
        r["order"] = i
    return path, sorted(revs, key=lambda r: r["order"])


def eels_test_dirs(eels_repo, tag):
    names = [n.rsplit("/", 1)[-1] for n in sources.git(eels_repo, "ls-tree", "--name-only", tag, f"{config.TEST_ROOT}/").split()]
    return {n[3:].split("_", 1)[0]: f"{config.TEST_ROOT}/{n}" for n in names if n.startswith("eip")}


def candidate_search(eels_repo, tag, test_dir, delta):
    log = sources.git(eels_repo, "log", "--first-parent", "--name-only", "--format=%x00%H%x09%aI%x09%s", tag, "--", test_dir)
    window, files = [], set()
    for chunk in log.split("\x00")[1:]:
        lines = [l for l in chunk.strip().splitlines() if l]
        commit, adate, subject = lines[0].split("\t", 2)
        if index.in_window(delta["date"], adate):
            window.append({"commit": commit, "author_date": adate, "subject": subject})
            files.update(f for f in lines[1:] if f.rsplit("/", 1)[-1].startswith("test_") and f.endswith(".py"))
    sources_at_tag = {}
    for f in sorted(files):
        try:
            sources_at_tag[f] = sources.git(eels_repo, "show", f"{tag}:{f}")
        except Exception:
            continue
    return window, index.score_candidates(delta["tokens"], sources_at_tag)


def shipped_pin(eels_repo, tag, spec, eip):
    try:
        return (index.parse_pins(sources.git(eels_repo, "show", f"{tag}:{spec}")).get(eip) or {}).get("blob")
    except Exception:
        return None


def release_pins(eels_repo, eip, revs):
    out = {}
    for t in sorted(sources.release_tags(eels_repo), key=index.release_key):
        try:
            test_dir = eels_test_dirs(eels_repo, t).get(eip)
        except Exception:
            continue
        blob = shipped_pin(eels_repo, t, f"{test_dir}/spec.py", eip) if test_dir else None
        if blob:
            out[t] = index.pin_blob(revs, blob)
    return out


def pin_history(eels_repo, tag, test_dir, eip, pins_by_release, revs):
    spec = f"{test_dir}/spec.py"
    log = sources.git(eels_repo, "log", "--follow", "--name-only", "--format=%x00%H%x09%cI%x09%s", tag, "--", spec)
    out = []
    for chunk in log.split("\x00")[1:]:
        lines = [l for l in chunk.strip().splitlines() if l]
        commit, date, subject = lines[0].split("\t", 2)
        path = lines[-1] if len(lines) > 1 else spec
        try:
            pin = index.parse_pins(sources.git(eels_repo, "show", f"{commit}:{path}")).get(eip)
        except Exception:
            continue
        if not pin:
            continue
        pin = {**pin, "blob": index.pin_blob(revs, pin["blob"])}
        files = [f.rsplit("/", 1)[-1] for f in sources.git(eels_repo, "show", "--name-only", "--format=", commit, "--", path.rsplit("/", 1)[0]).split() if f != path]
        shipped = next((t for t, b in pins_by_release.items() if b == pin["blob"]), None)
        out.append({"commit": commit, "date": date, "subject": subject, "pr": index.pr_number(subject), "blob": pin["blob"], "files": files,
                    "release": shipped, "superseded": not shipped})
    return list(reversed(out))


def pending_prs(eip, open_prs):
    out = []
    for pr in open_prs:
        if not handoff.title_mentions(pr["title"], eip):
            continue
        files = handoff.fetch(f"repos/{config.EIPS_REPO}/pulls/{pr['number']}/files?per_page=100")
        if any(f["filename"] == f"EIPS/eip-{eip}.md" for f in files):
            out.append({"number": pr["number"], "title": pr["title"], "url": pr["html_url"], "state": pr["state"],
                        "merged": False, "head": pr["head"]["sha"], "api": f"https://api.github.com/repos/{config.EIPS_REPO}/pulls/{pr['number']}"})
    return out


def earlier_snapshot_dir(snap_dir, data_dir):
    return os.path.join(data_dir, "snapshots", config.SUBDIR) if data_dir else snap_dir


def previous_pending(snap_dir, data_dir=None, now=None):
    snaps = sorted(glob.glob(os.path.join(earlier_snapshot_dir(snap_dir, data_dir), "*.json")))
    if not snaps:
        return None
    with open(snaps[-1]) as f:
        snap = json.load(f)
    if not snap.get("taken_at"):
        return None
    taken_at = datetime.strptime(snap["taken_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if (now or datetime.now(timezone.utc)) - taken_at > PENDING_MAX_AGE:
        return None
    return {"taken_at": snap["taken_at"], "eips": {eip: info.get("pending") or [] for eip, info in snap.get("eips", {}).items()}}


def reused_pending_text(earlier):
    return f"pending PRs reused from the snapshot taken {earlier['taken_at']}" if earlier else "no pending PRs shown"


def open_spec_prs(log):
    try:
        return handoff.list_prs(config.EIPS_REPO, "open")[0], None
    except Exception as e:
        detail = sources.failure_text(e)
        log(f"::warning title=open spec PRs::{config.EIPS_REPO}: {detail}")
        return None, detail


def collect_specs(eips_repo, eels_repo, tag, log, snap_dir, data_dir=None, now=None):
    tag_commit = sources.git(eels_repo, "rev-list", "-n1", tag).strip()
    tag_date = sources.git(eels_repo, "show", "-s", "--format=%cI", tag_commit).strip()
    dirs = eels_test_dirs(eels_repo, tag)
    stages = index.meta_stages(sources.git(eips_repo, "show", f"{config.EIPS_BRANCH}:EIPS/eip-{config.META_EIP}.md"))
    open_prs, list_failure = open_spec_prs(log)
    loaded = {}
    unread_prs = []

    def earlier_snapshot():
        if "earlier" not in loaded:
            loaded["earlier"] = previous_pending(snap_dir, data_dir, now)
        return loaded["earlier"]

    def earlier_pending(eip):
        return (earlier_snapshot() or {"eips": {}})["eips"].get(eip, [])

    def pending(eip):
        if open_prs is None:
            return earlier_pending(eip)
        if unread_prs:
            if not any(handoff.title_mentions(pr["title"], eip) for pr in open_prs):
                return []
            unread_prs.append(unread_prs[0])
            return earlier_pending(eip)
        try:
            return pending_prs(eip, open_prs)
        except Exception as e:
            detail = sources.failure_text(e)
            log(f"::warning title=open spec PRs::{config.EIPS_REPO} EIP-{eip}: {detail}")
            unread_prs.append(detail)
            return earlier_pending(eip)

    eips = {}
    wanted = sorted(set(index.listed_eips(stages)) | set(dirs), key=int)
    for eip in wanted:
        test_dir = dirs.get(eip)
        path, revs = spec_revisions(eips_repo, eip)
        if not revs:
            log(f"spec  EIP-{eip}: not in {config.EIPS_REPO}, skipped")
            continue
        if not test_dir:
            head = revs[-1]
            front = index.frontmatter(sources.git(eips_repo, "show", f"{head['commit']}:{path}"))
            eips[eip] = {
                "eip": eip, "path": path, "test_dir": None, "checked": f"{config.TEST_ROOT}/eip{eip}_*",
                "head": head["commit"], "head_blob": head["blob"], "head_date": head["date"],
                "revisions": [{k: r[k] for k in ("commit", "date", "subject", "blob")} for r in revs[-12:]],
                "pin": None, "deltas": [], "pending": pending(eip),
                "title": front.get("title"), "status": front.get("status"), "category": front.get("category"), "stage": stages.get(eip, []),
            }
            log(f"spec  EIP-{eip}: no tests under {config.TEST_ROOT} at {tag}")
            continue
        pins = index.parse_pins(sources.git(eels_repo, "show", f"{tag}:{test_dir}/spec.py"))
        pin = {**index.resolve_pin(revs, index.pin_blob(revs, pins[eip]["blob"]), tag_date), "version": pins[eip]["blob"]}
        deltas = []
        for r in index.deltas_after(revs, pin["commit"]):
            diff = sources.git(eips_repo, "show", "--format=", r["commit"], "--", path)
            d = {**r, "diff": diff, "tokens": index.delta_tokens(diff), "constants": index.constant_changes(diff)}
            window, cands = candidate_search(eels_repo, tag, test_dir, d)
            d["window"], d["candidates"] = window, cands
            deltas.append(d)
        head = revs[-1]
        front = index.frontmatter(sources.git(eips_repo, "show", f"{head['commit']}:{path}"))
        eips[eip] = {
            "eip": eip, "path": path, "test_dir": test_dir,
            "head": head["commit"], "head_blob": head["blob"], "head_date": head["date"],
            "revisions": [{k: r[k] for k in ("commit", "date", "subject", "blob")} for r in revs[-12:]],
            "pin": {**pin, "release": tag, "spec_py": f"{config.GITHUB}/{config.EELS_REPO}/blob/{tag.replace('@', '%40')}/{test_dir}/spec.py"},
            "deltas": deltas,
            "release_pins": (rp := release_pins(eels_repo, eip, revs)),
            "pin_history": pin_history(eels_repo, tag, test_dir, eip, rp, revs),
            "pending": pending(eip),
            "title": front.get("title"), "status": front.get("status"), "category": front.get("category"), "stage": stages.get(eip, []),
        }
        log(f"spec  EIP-{eip}: pin {pin['blob'][:8]} -> {pin['commit'][:8] if pin['commit'] else '?'}  head {head['commit'][:8]}  deltas {len(deltas)}  pending {len(eips[eip]['pending'])}")
    pulls_url = f"{config.GITHUB}/{config.EIPS_REPO}/pulls"
    overlay_problems = []
    if list_failure:
        overlay_problems.append(upstream.problem("spec-prs", f"open PR list could not be read ({list_failure}); {reused_pending_text(earlier_snapshot())}", pulls_url))
    elif unread_prs:
        overlay_problems.append(upstream.problem("spec-prs", f"files of open PRs for {len(unread_prs)} EIP(s) could not be read ({unread_prs[0]}); "
                                                 f"for those EIPs {reused_pending_text(earlier_snapshot())}", pulls_url))
    return {"tag": tag, "tag_commit": tag_commit, "tag_date": tag_date, "eips": eips, "source_problems": overlay_problems}


def release_url(tag):
    return f"{config.GITHUB}/{config.EELS_REPO}/releases/tag/{tag.replace('@', '%40')}"


def suite_url(row):
    return f"{config.HIVE}/suite.html?" + urlencode({"suiteid": row["fileName"], "suitename": row["name"]})


def release_list(eels_repo, tags, published):
    out = []
    for t in sorted(tags, key=index.release_key, reverse=True):
        commit, date = sources.git(eels_repo, "log", "-1", "--format=%H%x09%cI", t).strip().split("\t")
        out.append({"tag": t, "commit": commit, "date": date, "published": published.get(t), "url": release_url(t)})
    return out


def published_dates():
    found = {}
    for page in range(1, 11):
        rows = sources.gh_api(f"repos/{config.EELS_REPO}/releases?per_page=100&page={page}")
        found.update({r["tag_name"]: r.get("published_at") for r in rows})
        if len(rows) < 100:
            return found
    return found


def run_release(sim_log):
    try:
        return index.release_from_simlog(sources.hive_simlog_head(sim_log))
    except Exception:
        return None


def hive_runs(listing):
    out = [{"client": client, "start": row["start"], "end": row.get("end", ""), "ntests": row["ntests"], "fails": row["fails"],
            "version": next(iter((row.get("versions") or {}).values()), ""), "release": run_release(row["simLog"]),
            "file": row["fileName"], "url": suite_url(row)} for client, row in index.tracked_runs(listing)]
    return sorted(out, key=lambda r: (r["start"], r["client"]), reverse=True)


def simulator_row_client(row):
    if row["name"] not in config.SIMULATORS or not row["clients"]:
        return None
    client = row["clients"][0].rsplit("_", 1)[0]
    return client if client in config.CLIENTS else None


def newest_simulator_rows(listing):
    newest = {}
    for row in listing:
        client = simulator_row_client(row)
        key = (client, row["name"])
        if client and (key not in newest or row["start"] > newest[key]["start"]):
            newest[key] = row
    return newest


def simulator_runs(listing):
    newest = newest_simulator_rows(listing)
    return {client: [{"simulator": sim, "start": row["start"], "end": row.get("end", ""), "ntests": row["ntests"], "fails": row["fails"],
                      "timeout": bool(row.get("timeout")), "release": run_release(row["simLog"]), "file": row["fileName"], "url": suite_url(row)}
                     for sim in config.SIMULATORS if (row := newest.get((client, sim)))]
            for client in config.CLIENTS}


def commit_url(commit):
    return f"{config.GITHUB}/{config.EIPS_REPO}/commit/{commit}"


def meta_history(eips_repo):
    path = f"EIPS/eip-{config.META_EIP}.md"
    raw = sources.git(eips_repo, "log", config.EIPS_BRANCH, "--raw", "--no-abbrev", "--diff-merges=first-parent", "--format=%H%x09%cI%x09%s", "--", path)
    commits = []
    for line in raw.splitlines():
        if line.startswith(":") and commits:
            commits[-1][1] = line.split()[3]
        elif line.count("\t") >= 2:
            commits.append([dict(zip(("commit", "date", "subject"), line.split("\t", 2))), None])
    blobs = sorted({b for _, b in commits if b and b.strip("0")})
    if blobs:
        sources.git(eips_repo, "-c", "fetch.negotiationAlgorithm=noop", "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--filter=blob:none", "origin", *blobs)
    texts = {b: sources.git(eips_repo, "cat-file", "blob", b) for b in blobs}
    return [(c, index.meta_stages(texts.get(b, ""))) for c, b in commits]


def stage_transitions(older, stages):
    for eip in sorted(older.keys() | stages.keys(), key=int):
        before, after = set(older.get(eip, [])), set(stages.get(eip, []))
        for start, end in zip_longest(sorted(before - after), sorted(after - before)):
            yield {"eip": eip, "from": start, "to": end}


def stage_history(eips_repo, now):
    history = [h for h in meta_history(eips_repo) if h[1]]
    if not history:
        raise ValueError(f"no stages in EIP-{config.META_EIP} history")
    latest, moves = {}, []
    for (commit, stages), (_, older) in zip(history, history[1:] + [(None, {})]):
        entry = {**commit, "url": commit_url(commit["commit"])}
        recent = now - timedelta(days=60) <= index.iso(commit["date"]) <= now
        for change in stage_transitions(older, stages):
            latest.setdefault(change["eip"], entry)
            if recent:
                moves.append({**change, **entry})
    return latest, moves


def confirmed(url):
    try:
        sources.http_get(url, timeout=30)
        return url
    except Exception:
        return None


def release_notes(tag):
    body = sources.gh_api(f"repos/{config.EELS_REPO}/releases/tags/{quote(tag, safe='')}").get("body") or ""
    devnet, tracker = NOTES_DEVNET.search(body), NOTES_TRACKER.search(body)
    return {"devnet": devnet.group(1) if devnet else None,
            "devnet_url": confirmed(f"{DEVNET_NOTES}/{devnet.group(1)}") if devnet else None,
            "tracker_url": confirmed(tracker.group(1)) if tracker else None}


def guarded_extra(name, collect, log, empty):
    try:
        return collect()
    except Exception as e:
        log(f"::warning title={name}::{sources.failure_text(e)}")
        return empty


def collect_runs(listing, out_dir, log):
    runs, cases_dir = {}, os.path.join(out_dir, "cases")
    os.makedirs(cases_dir, exist_ok=True)
    picked = index.pick_runs(listing)
    for client in config.CLIENTS:
        row = picked.get(client)
        if row is None:
            log(f"run   {client}: no {config.SIMULATOR} run")
            continue
        release = index.release_from_simlog(sources.hive_simlog_head(row["simLog"]))
        path = sources.hive_result_path(row["fileName"])
        with open(path, "rb") as f:
            raw = f.read()
        doc = json.loads(raw)
        del raw
        results, per_eip, client_wide = index.summarize_cases(doc["testCases"])
        version = next(iter(doc["clientVersions"].values()))
        ids_hash, ids_blob, bits = index.bitmap(results)
        case_file = os.path.join(cases_dir, f"{ids_hash}.txt.gz")
        if not os.path.exists(case_file):
            with gzip.open(case_file, "wb") as g:
                g.write(ids_blob)
        sha = hashlib.sha256(open(path, "rb").read()).hexdigest()
        runs[client] = {
            "client": client, "version": version, "commit": index.commit_of(version),
            "image": index.image_of(doc["runMetadata"]), "release": release, "simulator": row["name"],
            "start": row["start"], "end": row["end"], "ntests": row["ntests"], "fails": row["fails"],
            "file": row["fileName"], "file_sha256": sha, "sim_log": f"{config.HIVE}/results/{row['simLog']}",
            "url": suite_url(row),
            "raw_url": f"{config.HIVE}/results/{row['fileName']}",
            "cases_hash": ids_hash, "bitmap": base64.b64encode(bits).decode(),
            "eips": per_eip, "client_wide_failures": client_wide, "results": results,
            "run_metadata": {k: doc["runMetadata"].get(k) for k in ("hiveCommand", "clientConfig")},
        }
        del doc
        log(f"run   {client}: {version[:48]} {release} {row['ntests']} cases {row['fails']} fails")
    return runs


def snapshot(out_dir, log=print, data_dir=None):
    eips_repo = sources.ensure_repo("EIPs.git", config.EIPS_REPO, f"+refs/heads/{config.EIPS_BRANCH}:refs/heads/{config.EIPS_BRANCH}")
    eels_repo = sources.ensure_repo("execution-specs.git", config.EELS_REPO, *sources.tag_refspecs(config.RELEASE_PREFIXES))
    tags = sources.release_tags(eels_repo)
    tag = index.newest_release(tags)
    log(f"eels  newest release {tag}")
    specs = collect_specs(eips_repo, eels_repo, tag, log, out_dir, data_dir)
    listing = sources.hive_listing()
    log(f"hive  listing.jsonl {len(listing)} rows")
    checks = upstream.collect(eels_repo, tag, specs["tag_date"], eels_test_dirs(eels_repo, tag), listing)
    problems = specs["source_problems"] + checks["source_problems"]
    for p in problems:
        log(f"::warning title=source {p['source']}::{p['problem']} ({p['url']})")
    for skipped in checks["source_checks_skipped"]:
        log(f"::warning title=source check skipped {skipped['source']}::{skipped['problem']} ({skipped['url']})")
    runs = collect_runs(listing, out_dir, log)
    history = hive_runs(listing)
    log(f"hive  {len(history)} {config.SIMULATOR} runs, {sum(1 for h in history if not h['release'])} without a known release")
    sim_runs = guarded_extra("simulator runs", lambda: simulator_runs(listing), log, None)
    stages, moves = guarded_extra("stage moves", lambda: stage_history(eips_repo, datetime.now(timezone.utc)), log, ({}, None))
    for eip, commit in stages.items():
        if eip in specs["eips"]:
            specs["eips"][eip]["stage_commit"] = commit
    notes = guarded_extra("release notes", lambda: release_notes(tag), log, None)
    published = guarded_extra("release publish dates", published_dates, log, {})
    try:
        divergence = diverge.collect(eips_repo, log)
    except Exception as e:
        log(f"::warning title=divergence::{type(e).__name__}: {e}")
        divergence = {"eips": []}
    linked = handoff.collect(list(specs["eips"]), log)
    code_status = codepr.collect(specs["eips"], log)
    pr_impact = impact.collect(config.CLIENT_REPO[impact.CLIENT], spec_texts(eips_repo, specs["eips"], log), log)
    return {
        "name": config.NAME, "fork": config.FORK,
        "taken_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "newest_release": tag, "release_commit": specs["tag_commit"], "release_date": specs["tag_date"],
        "release_published": published.get(tag), "release_url": release_url(tag), "releases": release_list(eels_repo, tags, published), "hive_runs": history,
        "simulator_runs": sim_runs, "release_notes": notes, "stage_moves": moves,
        "listing_url": f"{config.HIVE}/listing.jsonl", "listing_rows": len(listing),
        "meta": {"eip": config.META_EIP, "name": config.META_NAME, "url": f"{config.GITHUB}/{config.EIPS_REPO}/blob/{config.EIPS_BRANCH}/EIPS/eip-{config.META_EIP}.md"},
        "eips": specs["eips"], "runs": runs, "divergence": divergence, "linked_prs": linked, "pr_impact": pr_impact,
        "code_status": code_status, "source_problems": problems, "source_checks_skipped": checks["source_checks_skipped"],
    }


def spec_texts(eips_repo, eips, log):
    out = {}
    for eip, info in eips.items():
        try:
            out[eip] = sources.git(eips_repo, "show", f'{info["head"]}:{info["path"]}')
        except Exception as e:
            log(f"::warning title=pr impact::EIP-{eip} text: {type(e).__name__}")
            out[eip] = ""
    return out


def write_snapshot(snap, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    slim = {**snap, "runs": {c: {k: v for k, v in r.items() if k != "results"} for c, r in snap["runs"].items()}}
    path = os.path.join(out_dir, f"{snap['taken_at'][:10]}.json")
    with open(path, "w") as f:
        json.dump(slim, f, indent=1, sort_keys=True)
    return path


def stamp(taken_at):
    return taken_at.replace("-", "").replace(":", "")


def permalink(taken_at):
    return f"s/{stamp(taken_at)}/index.html"


def content_key(snap):
    out = {k: v for k, v in snap.items() if k not in ("taken_at", "listing_rows", "source", "asof", "divergence", "linked_prs", "pr_impact", "code_status", "source_problems", "source_checks_skipped", "simulator_runs", "release_notes", "stage_moves", "release_published")}
    if snap.get("eips"):
        out["eips"] = {eip: {k: v for k, v in info.items() if k != "stage_commit"} for eip, info in snap["eips"].items()}
    if snap.get("releases"):
        out["releases"] = [{k: v for k, v in r.items() if k != "published"} for r in snap["releases"]]
    if snap.get("divergence"):
        out["divergence"] = diverge.content(snap["divergence"])
    return out


def load_snapshot(path):
    snap = json.load(open(path))
    cases_dir = os.path.join(os.path.dirname(path), "cases")
    for run in snap["runs"].values():
        with gzip.open(os.path.join(cases_dir, f"{run['cases_hash']}.txt.gz")) as g:
            ids = g.read().decode().split("\n")
        bits = base64.b64decode(run["bitmap"])
        run["results"] = {t: bool(bits[i // 8] >> (i % 8) & 1) for i, t in enumerate(ids)}
    return snap
