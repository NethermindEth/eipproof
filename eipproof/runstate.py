SCOPE_STAGE = "Scheduled"


def on_newest(run, newest):
    return run.get("release") == newest


def known_result(run):
    return bool(run.get("complete")) and run.get("fails") is not None and run.get("ntests") is not None


def failing(run):
    return bool(run.get("complete")) and (run.get("fails") or 0) > 0


def most_tests(runs, run):
    return max((r.get("ntests") or 0 for r in runs if r.get("simulator") == run.get("simulator") and r.get("release") == run.get("release")), default=0)


def fewer_tests(runs, run):
    if not run or not run.get("complete") or run.get("ntests") is None:
        return None
    maximum = most_tests(runs, run)
    return maximum if run["ntests"] * 10 < maximum * 9 else None


def clean(run, newest):
    return on_newest(run, newest) and known_result(run) and run.get("fails") == 0


def all_clean(pairs, newest, runs):
    return all(run and clean(run, newest) and not fewer_tests(runs, run) for _, run in pairs)


def move_order(pair):
    start, end = pair
    return (0 if start == SCOPE_STAGE else 1 if end == SCOPE_STAGE else 2, start or "~", end or "~")


def moves_by_commit(moves, inside, when):
    commits = {}
    for move in moves:
        if inside(move["date"]):
            groups = commits.setdefault((when(move["date"]), move["commit"]), {})
            groups.setdefault((move["from"], move["to"]), set()).add(move["eip"])
    return [(stamp, sha, [(pair, groups[pair]) for pair in sorted(groups, key=move_order)])
            for (stamp, sha), groups in sorted(commits.items(), reverse=True)]
