import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".github", "scripts", "slack-post.sh")
HOOK_PATH = "/services/T0000/B0000/not-a-real-secret"
BLOCKS = {"text": "note", "blocks": [{"type": "header", "text": {"type": "plain_text", "text": "h"}}], "unfurl_links": False, "unfurl_media": False}
TEXT = {"text": "plain", "unfurl_links": False, "unfurl_media": False}


class Webhook(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, answer):
        super().__init__(("127.0.0.1", 0), Handler)
        self.answer, self.received, self.accepted = answer, [], []


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        kind = "blocks" if "blocks" in body else "text"
        self.server.received.append((self.path, kind))
        code, delay = self.server.answer(kind)
        time.sleep(delay)
        if code == 200:
            self.server.accepted.append(kind)
        reply = b"ok" if code == 200 else b"invalid_blocks"
        self.send_response(code)
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)

    def log_message(self, *args):
        pass


@pytest.fixture
def webhook():
    servers = []

    def start(answer):
        server = Webhook(answer)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def run_post(tmp_path, server, max_time="5"):
    blocks, text = tmp_path / "payload.json", tmp_path / "fallback.json"
    blocks.write_text(json.dumps(BLOCKS))
    text.write_text(json.dumps(TEXT))
    url = f"http://127.0.0.1:{server.server_address[1]}{HOOK_PATH}"
    env = {"PATH": os.environ["PATH"], "SLACK_WEBHOOK_URL": url, "SLACK_POST_MAX_TIME": max_time, "TMPDIR": str(tmp_path)}
    done = subprocess.run(["bash", SCRIPT, str(blocks), str(text)], env=env, capture_output=True, text=True, timeout=60)
    assert HOOK_PATH not in done.stdout + done.stderr and "127.0.0.1" not in done.stdout + done.stderr
    return done


@pytest.mark.parametrize("code", [400, 403, 404, 410, 413])
def test_refused_blocks_are_posted_once_as_plain_text(tmp_path, webhook, code):
    server = webhook(lambda kind: (code if kind == "blocks" else 200, 0))
    done = run_post(tmp_path, server)
    assert (done.returncode, done.stdout) == (0, "text\n")
    assert server.received == [(HOOK_PATH, "blocks"), (HOOK_PATH, "text")]
    assert server.accepted == ["text"]
    assert f"HTTP {code}: invalid_blocks" in done.stderr


def test_accepted_blocks_are_posted_once(tmp_path, webhook):
    server = webhook(lambda kind: (200, 0))
    done = run_post(tmp_path, server)
    assert (done.returncode, done.stdout) == (0, "blocks\n")
    assert server.received == [(HOOK_PATH, "blocks")] and server.accepted == ["blocks"]


def test_a_timeout_never_leads_to_a_second_post(tmp_path, webhook):
    server = webhook(lambda kind: (200, 3))
    done = run_post(tmp_path, server, max_time="1")
    time.sleep(2.5)
    assert done.returncode == 3 and done.stdout == ""
    assert server.received == [(HOOK_PATH, "blocks")]
    assert "not sent again" in done.stderr


def test_a_refused_fallback_fails_after_two_requests(tmp_path, webhook):
    server = webhook(lambda kind: (400, 0))
    done = run_post(tmp_path, server)
    assert done.returncode == 1 and done.stdout == ""
    assert [kind for _, kind in server.received] == ["blocks", "text"] and server.accepted == []


def test_no_webhook_url_posts_nothing(tmp_path):
    done = subprocess.run(["bash", SCRIPT, "a", "b"], env={"PATH": os.environ["PATH"]}, capture_output=True, text=True, timeout=10)
    assert done.returncode == 2 and done.stdout == ""


def test_workflow_posts_through_the_script_without_retries():
    import yaml
    workflow = os.path.join(os.path.dirname(SCRIPT), "..", "workflows", "hegota-digest.yml")
    steps = yaml.safe_load(open(workflow))["jobs"]["digest"]["steps"]
    post = next(step for step in steps if step.get("id") == "post")["run"]
    assert 'bash .github/scripts/slack-post.sh "$RUNNER_TEMP/payload.json" "$RUNNER_TEMP/fallback.json"' in post
    assert "curl" not in post and "--retry" not in open(SCRIPT).read()
    build = next(step["run"] for step in steps if "eipproof.cli digest" in step.get("run", ""))
    assert '--payload-out "$RUNNER_TEMP/payload.json" --fallback-out "$RUNNER_TEMP/fallback.json"' in build
    assert 'cat "$RUNNER_TEMP/payload.json"' in build and 'cat "$RUNNER_TEMP/digest.txt"' in build


def workflow_steps():
    import yaml
    workflow = os.path.join(os.path.dirname(SCRIPT), "..", "workflows", "hegota-digest.yml")
    return yaml.safe_load(open(workflow))["jobs"]["digest"]["steps"]


def test_failed_verification_is_deferred_until_after_post_even_in_dry_run(tmp_path):
    steps = workflow_steps()
    check = next(s for s in steps if s.get("id") == "verify")
    build = next(s for s in steps if s.get("id") == "build")
    post = next(s for s in steps if s.get("id") == "post")
    assert steps.index(build) < steps.index(check) < steps.index(post)
    assert 'cli digest "${flags[@]}" --check-release' in build["run"]
    assert build["run"].index("already-posted") < build["run"].index("ready=true")
    assert build["env"]["DRY_RUN"] == "${{ inputs.dry_run }}" and "--dry-run" in build["run"]
    assert 'timeout 5m .venv/bin/python -m eipproof.digestcheck "$RUNNER_TEMP/payload.json"' in check["run"]
    assert check["if"] == post["if"] == steps[-1]["if"] == "steps.build.outputs.ready == 'true'"
    assert "env" not in check
    env = dict(RUNNER_TEMP=str(tmp_path), GITHUB_OUTPUT=str(tmp_path / "output"), GITHUB_STEP_SUMMARY=str(tmp_path / "summary"))
    subprocess.run(["bash", "-ec", "timeout() { return 124; }\n" + check["run"]], env=env, check=True)
    assert (tmp_path / "output").read_text() == "result=124\n"
    assert steps[-1]["env"]["CHECK_RESULT"] == "${{ steps.verify.outputs.result }}"
    for result, mode in [("124", "normal"), ("2", "normal"), ("1", "normal"), ("0", "unavailable"), ("0", "normal")]:
        (tmp_path / "mode.txt").write_text(mode)
        done = subprocess.run(["bash", "-ec", steps[-1]["run"]], env={**env, "CHECK_RESULT": result}, capture_output=True, text=True)
        assert done.returncode == (result == "1" or mode != "normal")
        assert ("::warning title=digestcheck::" in done.stdout) == (result in ("2", "124"))


@pytest.mark.parametrize("code", [301, 401, 429, 500, 502, 503])
def test_other_responses_stop_without_plain_text(tmp_path, webhook, code):
    server = webhook(lambda kind: (code if kind == "blocks" else 200, 0))
    done = run_post(tmp_path, server)
    assert done.returncode and "not sent again" in done.stderr
    assert server.received == [(HOOK_PATH, "blocks")]


def test_missing_webhook_fails_unless_dry_run(tmp_path):
    post = next(s for s in workflow_steps() if s.get("id") == "post")
    for flag in ("", "false", "true"):
        output = tmp_path / (flag + "output")
        env = dict(SLACK_WEBHOOK_URL="", DRY_RUN=flag, GITHUB_OUTPUT=str(output))
        done = subprocess.run(["bash", "-ec", post["run"]], env=env, capture_output=True)
        assert done.returncode == (flag != "true") and output.read_text() == "posted=false\n"


def test_only_state_step_gets_push_credentials():
    steps = workflow_steps()
    assert steps[0]["with"]["persist-credentials"] is False
    state = next(s for s in steps if "git push" in s.get("run", ""))
    assert state["if"] == "steps.post.outputs.posted == 'true'"
    token = "${{ github.token }}"
    assert state["env"] == {"STATE_TOKEN": token} and str(steps).count(token) == 1
    assert 'export GIT_ASKPASS=' in state["run"]
    assert [line.strip() for line in state["run"].splitlines() if "STATE_TOKEN" in line] == ['Password*) echo "$STATE_TOKEN" ;;']
