import json
import re
import shlex

from . import index

KEPT_FLAGS = ("--sim", "--client", "--client.checktimelimit")
CLIENT_FILE = "client-config.yaml"
CHECKED = {"client": "go-ethereum", "date": "2026-12-29"}


def image_tag(release):
    name, _, version = (release or "").partition("@")
    if not name.startswith("tests") or not version:
        return None
    return version if name == "tests" else f'{name.removeprefix("tests-")}-{version}'


def flag_pairs(command):
    pairs, args = [], list(command[1:])
    while args:
        arg = args.pop(0)
        if not arg.startswith("--"):
            continue
        name, sep, value = arg.partition("=")
        if not sep and args and not args[0].startswith("-"):
            value = args.pop(0)
        pairs.append((name, value))
    return pairs


def recorded_flag(command, name):
    return next((value for flag, value in flag_pairs(command) if flag == name), None)


def first_failure(results, group):
    return next((t for t, passed in sorted(results.items()) if not passed
                 and (index.eip_in_path(t), index.test_function(t)) == (group["eip"], group["test"])), None)


def group_filter(test_id, recorded_limit):
    path, _, rest = test_id.partition("::")
    function = rest.split("[", 1)[0]
    return f'.*{re.escape(path.removesuffix(".py"))}.*::{re.escape(function)}\\[{recorded_limit or ".*"}'


def hive_args(command, tag, limit):
    kept = [f"{flag}={value}" for flag, value in flag_pairs(command) if flag in KEPT_FLAGS and value]
    return ["./hive", *kept, f"--client-file={CLIENT_FILE}", f"--sim.buildarg=tag={tag}", f"--sim.limit={limit}", "--sim.parallelism=1"]


def recorded_clients(meta):
    config = meta.get("clientConfig")
    content = config.get("content") if isinstance(config, dict) else None
    clients = content.get("clients") if isinstance(content, dict) else None
    return clients if isinstance(clients, list) and clients else None


def command(meta, release, results, group):
    hive_command, clients = meta.get("hiveCommand"), recorded_clients(meta)
    tag, test_id = image_tag(release), first_failure(results, group)
    if not isinstance(hive_command, list) or not hive_command or not clients or not tag or not test_id:
        return None
    limit = group_filter(test_id, recorded_flag(hive_command, "--sim.limit"))
    write_config = f"echo {shlex.quote(json.dumps(clients, sort_keys=True))} > {CLIENT_FILE}"
    return f"{write_config} && {shlex.join(hive_args(hive_command, tag, limit))}"
