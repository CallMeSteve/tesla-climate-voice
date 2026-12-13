"""Local runner for the agent sandbox (AM2 S2, S6, L2; KIT-OVERRIDES O2, O20, O22 rule 3, O24).

It runs inside the agent sandbox, as the sandbox user, never with the owner's sign-in.
  1. Startup check (O20 rule 3): no gh user sign-in, no owner git credential, no ghp_/gho_/ghu_/
     github_pat_ token in the home folder or the environment. If one check fails, it does not start.
  2. Makes a 1-hour installation token for the Agent App from its private key (O2).
  3. Reads open main-red issues (O22 rule 3) and the task issue; refuses an unapproved issue (S6).
  4. Runs one Claude Code task with a hard time limit (max_run_minutes, S2), outside the agent.

Usage (in the agent sandbox):
  python3 -m harness.local_runner --check
  python3 -m harness.local_runner --token            # prints nothing; writes the git credential file
  python3 -m harness.local_runner --task <issue> --prompt-file <file>
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import time
import urllib.request

from . import approval, lockdown
from .common import load_json

HOME = os.path.expanduser("~")
STATE = os.path.join(HOME, ".harness-agent")
APP = os.path.join(STATE, "app.json")
KEY = os.path.join(STATE, "agent-app.pem")
CRED = os.path.join(STATE, "git-credentials")


class StartupRefused(Exception):
    """The sandbox holds an owner credential (O20 rule 3)."""


def startup_check() -> list[str]:
    gh = subprocess.run(["sh", "-c", "gh auth status 2>&1 || true"], capture_output=True, text=True).stdout
    helper = subprocess.run(["git", "config", "--global", "--get", "credential.helper"],
                            capture_output=True, text=True).stdout.strip()
    return lockdown.startup_problems(HOME, dict(os.environ), gh, helper)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def installation_token(repo: str) -> str:
    app = load_json(APP)
    now = int(time.time())
    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    body = _b64(json.dumps({"iat": now - 60, "exp": now + 540, "iss": str(app["id"])}).encode())
    sig = subprocess.run(["openssl", "dgst", "-sha256", "-sign", KEY], input=f"{head}.{body}".encode(),
                         capture_output=True, check=True).stdout
    jwt = f"{head}.{body}.{_b64(sig)}"

    def call(method, url, auth):
        req = urllib.request.Request("https://api.github.com" + url, method=method,
                                     data=b"{}" if method == "POST" else None)
        req.add_header("Authorization", auth)
        req.add_header("Accept", "application/vnd.github+json")
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read())

    inst = call("GET", f"/repos/{repo}/installation", f"Bearer {jwt}")
    return call("POST", f"/app/installations/{inst['id']}/access_tokens", f"Bearer {jwt}")["token"]


HELPER = os.path.join(HOME, ".local", "bin", "git-credential-harness-app")
HELPER_TEXT = """#!/bin/sh
# git credential helper for the Agent App installation token (written by local_runner)
[ "$1" = "get" ] || exit 0
T=$(sed -n 's#https://x-access-token:\\(.*\\)@github.com#\\1#p' "$HOME/.harness-agent/git-credentials")
echo "username=x-access-token"; echo "password=$T"
"""


def write_git_credential(repo: str) -> None:
    """Store the 1-hour token in a file only this user can read. git reads it through a helper
    script named harness-app. (A `store --file=... # comment` helper drops the `get` action,
    so git asked for a password and hung: finding 19.)"""
    token = installation_token(repo)
    fd = os.open(CRED, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.write(fd, f"https://x-access-token:{token}@github.com\n".encode())
    os.close(fd)
    os.makedirs(os.path.dirname(HELPER), exist_ok=True)
    with open(HELPER, "w", encoding="utf-8") as f:
        f.write(HELPER_TEXT)
    os.chmod(HELPER, 0o700)
    subprocess.run(["git", "config", "--global", "credential.helper", HELPER], check=True)


def task_is_approved(gh, repo: str, number: int, config: dict, purpose: str = "task") -> bool:
    issue, events, parent = approval.load_issue_facts(gh, repo, number)
    return approval.issue_is_approved(issue, events, parent, config["owner_github_user_id"],
                                      config["agent_github_login"], purpose=purpose)


def run_task(prompt: str, workdir: str, minutes: int) -> int:
    env = dict(os.environ)
    envfile = os.path.join(STATE, "env")
    with open(envfile, encoding="utf-8") as f:
        for line in f:
            if line.startswith("export ") and "=" in line:
                k, v = line[len("export "):].strip().split("=", 1)
                env[k] = v
    try:
        return subprocess.run(["claude", "-p", prompt, "--permission-mode", "acceptEdits"], cwd=workdir, env=env,
                              timeout=minutes * 60).returncode
    except subprocess.TimeoutExpired:
        print(f"run stopped after {minutes} minutes (S2)")
        return 124


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--token", action="store_true")
    ap.add_argument("--repo", default=os.environ.get("HARNESS_REPO", ""))
    ap.add_argument("--task", type=int)
    ap.add_argument("--prompt-file")
    ap.add_argument("--workdir", default=".")
    a = ap.parse_args(argv)
    problems = startup_check()
    if problems:
        for p in problems:
            print("STARTUP REFUSED:", p)
        return 3
    if a.check:
        print("startup check: pass")
        return 0
    if a.token:
        write_git_credential(a.repo)
        return 0
    if a.task:
        from .ghapi import GitHub
        write_git_credential(a.repo)
        config = load_json(os.path.join(a.workdir, ".harness", "config.json"))
        gh = GitHub(installation_token(a.repo))
        if not task_is_approved(gh, a.repo, a.task, config):
            print(f"task {a.task}: issue not approved (S6); not loaded")
            return 4
        with open(a.prompt_file, encoding="utf-8") as f:
            prompt = f.read()
        return run_task(prompt, a.workdir, int(config["limits"]["max_run_minutes"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
