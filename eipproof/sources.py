import json
import os
import re
import subprocess
import time
import urllib.request

from . import config

CACHE = os.environ.get("EIPPROOF_CACHE", os.path.join(os.path.dirname(os.path.dirname(__file__)), "cache"))
UA = {"User-Agent": f"{config.NAME}/0.1"}
TOKEN_PATTERN = re.compile(r"\b(gh[pousr]_[A-Za-z0-9]+|github_pat_[A-Za-z0-9_]+)")
TOKEN_VARIABLES = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN")


def retried(call, tries, backoff):
    for attempt in range(tries):
        try:
            return call()
        except Exception:
            if attempt + 1 == tries:
                raise
            time.sleep(backoff * (attempt + 1))


def without_secrets(text):
    for name in TOKEN_VARIABLES:
        if os.environ.get(name):
            text = text.replace(os.environ[name], "***")
    return TOKEN_PATTERN.sub("***", text)


def failure_text(error):
    stderr = getattr(error, "stderr", None)
    detail = f"{type(error).__name__}: {stderr.strip() if isinstance(stderr, str) and stderr.strip() else error}"
    return without_secrets(detail)


def git(repo, *args):
    return subprocess.run(["git", f"--git-dir={repo}", *args], check=True, capture_output=True, text=True).stdout


def ensure_repo(name, slug, *refspecs):
    path = os.path.join(CACHE, name)
    if not os.path.isdir(path):
        subprocess.run(["git", "init", "--quiet", "--bare", path], check=True)
        git(path, "config", "remote.origin.url", f"{config.GITHUB}/{slug}.git")
        git(path, "config", "remote.origin.promisor", "true")
        git(path, "config", "remote.origin.partialclonefilter", "blob:none")
    git(path, "fetch", "--quiet", "--force", "--filter=blob:none", f"{config.GITHUB}/{slug}.git", *refspecs)
    return path


def release_tags(repo):
    return git(repo, "tag", "--list", *(f"{p}*" for p in config.RELEASE_PREFIXES)).split()


def tag_refspecs(prefixes):
    return [f"+refs/tags/{p}*:refs/tags/{p}*" for p in prefixes]


def remote_tags(slug):
    out = subprocess.run(["git", "ls-remote", "--tags", "--refs", f"{config.GITHUB}/{slug}.git"], check=True, capture_output=True, text=True).stdout
    return [line.split("refs/tags/", 1)[1] for line in out.splitlines() if "refs/tags/" in line]


def http_get(url, byte_range=None, timeout=600):
    headers = dict(UA)
    if byte_range:
        headers["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
        return r.read()


def hive_listing():
    raw = http_get(f"{config.HIVE}/listing.jsonl").decode()
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def hive_result_path(file_name):
    os.makedirs(os.path.join(CACHE, "hive"), exist_ok=True)
    path = os.path.join(CACHE, "hive", file_name)
    if not os.path.exists(path):
        tmp = path + ".part"
        with urllib.request.urlopen(urllib.request.Request(f"{config.HIVE}/results/{file_name}", headers=UA), timeout=1800) as r, open(tmp, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        os.rename(tmp, path)
    return path


def hive_simlog_head(sim_log):
    return http_get(f"{config.HIVE}/results/{sim_log}", (0, 65535)).decode(errors="replace")


def gh_api(path):
    out = subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def gh_raw(path):
    return subprocess.run(["gh", "api", "-H", "Accept: application/vnd.github.raw", path], check=True, capture_output=True, text=True).stdout
