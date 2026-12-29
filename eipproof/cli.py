import argparse
import glob
import json
import os
import shutil
import sys

import yaml

from . import build, config, digest, health, history, impact, prove, render
from .chain import headline_text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_proofs(path=os.path.join(ROOT, "proofs")):
    out = []
    for f in sorted(glob.glob(os.path.join(path, "*.yaml"))):
        doc = yaml.safe_load(open(f))
        doc["eip"], doc["file"] = str(doc["eip"]), os.path.basename(f)
        if doc.get("fork", config.DEFAULT_FORK) == config.FORK:
            out.append(doc)
    return out


def snap_dir():
    return os.path.join(ROOT, "snapshots", config.SUBDIR)


def latest_snapshot():
    snaps = sorted(glob.glob(os.path.join(snap_dir(), "*.json")))
    if not snaps:
        sys.exit("no snapshot: run `eipproof build` first")
    return snaps[-1]


def write_site(snap, out_dir, snap_path=None, data_dir=None):
    proofs = load_proofs()
    current, added = history.prepare(snap, snap_path, data_dir)
    cells, items = render.site(snap, proofs, out_dir)
    entries = history.write(snap, current, proofs, out_dir, data_dir)
    if data_dir:
        print(f"history {len(entries)} snapshot(s), {'archived ' + current if added else 'no new data'}")
    with open(os.path.join(out_dir, "receipts.jsonl"), "w") as f:
        for c in cells:
            f.write(json.dumps({"eip": c["eip"], "client": c["client"], "headline": c["headline"], "text": headline_text(c),
                                "run": {k: v for k, v in c["links"]["run"].items() if k != "failed"}}, sort_keys=True) + "\n")
    with open(os.path.join(out_dir, "queue.jsonl"), "w") as f:
        for it in items:
            f.write(json.dumps(it, sort_keys=True) + "\n")
    return cells, items


def cmd_build(args):
    try:
        for fork in args.fork or list(config.FORKS):
            config.use(fork)
            try:
                build_fork(args, args.offline, args.live_failed)
            except Exception as e:
                if args.offline or not args.fallback:
                    raise
                print(f"::error title=live build {fork}::{type(e).__name__}: {e}; falling back to snapshot")
                build_fork(args, True, True)
    finally:
        config.use(config.DEFAULT_FORK)


def build_fork(args, offline, live_failed):
    if offline:
        path = latest_snapshot()
    else:
        path = build.write_snapshot(build.snapshot(snap_dir(), data_dir=args.data), snap_dir())
    print(f"fork {config.FORK}  snapshot {path}")
    snap = build.load_snapshot(path)
    snap["source"] = "snapshot" if offline else "live"
    out_dir = os.path.join(ROOT, "site", config.SUBDIR)
    cells, items = write_site(snap, out_dir, path, args.data)
    prev = "/".join(p for p in (args.prev_site, config.SUBDIR, "api/status.json") if p) if args.prev_site else None
    failures = health.live_failures(health.fetch_status(prev), live_failed)
    doc = health.status_doc(snap, len(cells), failures, health.head_commit(ROOT))
    with open(os.path.join(out_dir, "api", "status.json"), "w") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
    print(f"source {doc['source']}  live_failures {failures}")
    width = max(len(config.CLIENT_LABEL[c]) for c in config.CLIENTS)
    print("EIP     " + "  ".join(f"{config.CLIENT_LABEL[c]:<22}" for c in config.CLIENTS))
    by = {(c["eip"], c["client"]): c for c in cells}
    for eip in render.tested(snap):
        print(f"{eip:<8}" + "  ".join(f"{headline_text(by[(eip, c)]):<22}" for c in config.CLIENTS))
    for eip in render.untested(snap):
        print(f"{eip:<8}" + render.no_tests_text(snap["eips"][eip], snap))
    print(f"site {out_dir}/index.html  ({len(cells)} cells, {len(items)} queue items)")


def cmd_why(args):
    config.use(args.fork)
    snap = build.load_snapshot(latest_snapshot())
    if args.eip not in render.tested(snap):
        sys.exit(f"EIP-{args.eip} has no cells in the {config.FORK} snapshot; EIPs with tests: {', '.join(render.tested(snap))}")
    cell = next(c for c in render.cells_for(snap, load_proofs()) if c["eip"] == args.eip and c["client"] == args.client)
    print(f"EIP-{args.eip} x {config.CLIENT_LABEL[args.client]}: {headline_text(cell)}")
    print(render.why(cell, snap))
    for key in ("spec", "test", "run"):
        print(f"  {render.DOT[key]:<12} {render.LABEL.get(cell['links'][key]['state'], cell['links'][key]['state'])}")


def cmd_prove(args):
    config.use(args.fork)
    out_dir = os.path.join(ROOT, "proofs")
    os.makedirs(out_dir, exist_ok=True)
    stem = f"{args.eip}-{args.commit[:8]}"
    if args.editorial:
        doc = {**prove.editorial_doc(args.eip, args.commit[:8], args.editorial), "fork": config.FORK}
    else:
        if not (args.eels and args.tests and args.mutant):
            sys.exit("prove needs --eels, --tests and --mutant, or --editorial REASON")
        patch_name = f"{stem}.patch"
        if os.path.abspath(args.mutant) != os.path.join(out_dir, patch_name):
            shutil.copyfile(args.mutant, os.path.join(out_dir, patch_name))
        baseline, mutant = prove.differential(args.eels, args.tests, args.mutant, args.workers)
        doc = prove.proof_doc(args.eip, args.commit[:8], args.eels, args.tests, patch_name, baseline, mutant, args.workers)
    path = os.path.join(out_dir, f"{stem}.yaml")
    with open(path, "w") as f:
        yaml.safe_dump(doc, f, sort_keys=False, width=200)
    if doc["kind"] == "normative":
        print(f"baseline {doc['baseline']['passed']}/{doc['baseline']['cases']} pass, "
              f"with mutant {doc['with_mutant']['passed']}/{doc['with_mutant']['cases']} pass, "
              f"{len(doc['killed'])} case(s) flip")
        for t in doc["killed"]:
            print(f"  flips: {t}")
    print(path)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["pr-impact"]:
        return impact.main(argv[1:])
    p = argparse.ArgumentParser(prog=config.NAME)
    sub = p.add_subparsers(required=True)
    b = sub.add_parser("build", help="fetch public data, write a snapshot and render site/")
    b.add_argument("--offline", action="store_true", help="render site/ from the latest committed snapshot, no network")
    b.add_argument("--fork", action="append", choices=list(config.FORKS), help="build only this fork; repeat for more")
    b.add_argument("--prev-site", metavar="URL", help="base URL of the deployed site, to count live failures in a row")
    b.add_argument("--live-failed", action="store_true", help="this build is a fallback after a failed live build")
    b.add_argument("--fallback", action="store_true", help="if a fork's live build fails, build that fork from its snapshot")
    b.add_argument("--data", metavar="DIR", help="checkout of the data branch: archive this snapshot there and render permalinks")
    b.set_defaults(fn=cmd_build)
    w = sub.add_parser("why", help="explain one matrix cell: its state and the evidence behind it")
    w.add_argument("eip", help="EIP number, for example 7906")
    w.add_argument("client", choices=config.CLIENTS)
    w.add_argument("--fork", choices=list(config.FORKS), default=config.DEFAULT_FORK)
    w.set_defaults(fn=cmd_why)
    t = sub.add_parser("prove", help="run EELS tests with and without a mutant that undoes one spec change")
    t.add_argument("eip")
    t.add_argument("commit", help="EIPs commit of the spec change")
    t.add_argument("--eels", help="execution-specs checkout at the release tag")
    t.add_argument("--tests", help="test path inside execution-specs")
    t.add_argument("--mutant", help="patch to execution-specs that undoes the change")
    t.add_argument("-n", "--workers", type=int, default=1)
    t.add_argument("--fork", choices=list(config.FORKS), default=config.DEFAULT_FORK)
    t.add_argument("--editorial", metavar="REASON", help="the change has no behaviour; record why instead of running")
    t.set_defaults(fn=cmd_prove)
    d = sub.add_parser("digest", help="weekly Slack digest of the fork from the site API, deterministic text")
    d.add_argument("--api", required=True, help="site api/ directory or its URL")
    d.add_argument("--dry-run", action="store_true", help="preview even a delivered snapshot, without writing state")
    d.add_argument("--check-release", action="store_true", help="verify the newest execution-specs tag before posting")
    d.add_argument("--prev", metavar="FILE", help="state written by last week's digest; a missing file means no comparison")
    d.add_argument("--state-out", metavar="FILE", help="write this week's state here for the next digest; not written when the data is unavailable")
    d.add_argument("--mode-out", metavar="FILE", help="write the digest mode here: normal, partial, already-posted or unavailable")
    d.add_argument("--payload-out", metavar="FILE", help="write the Slack Block Kit payload here; stdout has the text of its blocks")
    d.add_argument("--fallback-out", metavar="FILE", help="write the plain text Slack payload here, posted only if the webhook refuses the blocks")
    d.set_defaults(fn=digest.main)
    sub.add_parser("pr-impact", help="which tracked EIPs a pull request touches, with their current status")
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
