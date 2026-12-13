"""Lockdown checks on the ruleset (KIT-OVERRIDES O17, O20 rule 6) and the sandbox startup check
(O20 rule 3)."""

from __future__ import annotations

import os
import re

GH_ACTIONS_APP_ID = 15368
TOKEN = re.compile(r"\b(ghp|gho|ghu)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")


def ruleset_problems(rs: dict | None, required: list[str], final: bool) -> list[str]:
    if not rs:
        return ["no active ruleset on the default branch"]
    out = []
    if rs.get("enforcement") != "active":
        out.append("ruleset not active")
    if rs.get("bypass_actors"):
        out.append("bypass list not empty")
    types = [r["type"] for r in rs.get("rules", [])]
    if "update" in types:
        out.append("Restrict updates is on")
    for t in ("deletion", "non_fast_forward", "pull_request"):
        if t not in types:
            out.append(f"rule {t} missing")
    for r in rs.get("rules", []):
        if r["type"] == "pull_request":
            p = r.get("parameters", {})
            if p.get("required_approving_review_count") != 0 or p.get("allowed_merge_methods") != ["squash"]:
                out.append("pull_request rule must have 0 approvals and squash only")
    if final:
        checks = [r for r in rs.get("rules", []) if r["type"] == "required_status_checks"]
        if not checks:
            out.append("required status checks missing")
        else:
            p = checks[0]["parameters"]
            have = {c["context"]: c.get("integration_id") for c in p.get("required_status_checks", [])}
            for name in ["merge-gate"] + required:
                if name not in have:
                    out.append(f"required check {name} missing")
            if have.get("merge-gate") != GH_ACTIONS_APP_ID:
                out.append("merge-gate not bound to GitHub Actions")
            if not p.get("strict_required_status_checks_policy"):
                out.append("branches need not be up to date")
    return out


def startup_problems(home: str, env: dict, gh_status_text: str, credential_helper: str) -> list[str]:
    """O20 rule 3: refuse to start if an owner credential is in the sandbox."""
    out = []
    if "Logged in to" in gh_status_text:
        out.append("gh has a user sign-in")
    if credential_helper and "harness-app" not in credential_helper:
        out.append(f"git credential.helper is set: {credential_helper}")
    for key, value in env.items():
        if TOKEN.search(str(value)):
            out.append(f"environment variable {key} holds a GitHub user token")
    for d, dirs, files in os.walk(home):
        dirs[:] = [x for x in dirs if x not in (".cache", "node_modules")]
        for name in files:
            p = os.path.join(d, name)
            try:
                if os.path.getsize(p) > 2_000_000:
                    continue
                with open(p, encoding="utf-8", errors="ignore") as f:
                    if TOKEN.search(f.read()):
                        out.append(f"file holds a GitHub user token: {p}")
            except OSError as exc:
                out.append(f"cannot read {p}: {exc}")
    return out
