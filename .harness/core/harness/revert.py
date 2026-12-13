"""Revert check (AM2 M8 with KIT-OVERRIDES O24 item 3).

Two forms, named in the PR body:
  "Reverts <sha>"   the PR head tree must equal: base + `git revert <sha>`, and nothing else.
  "Restores <sha>"  the PR head tree must equal the tree of <sha>, a commit that passed the nightly check.
"""

from __future__ import annotations

import re
import subprocess

REVERTS = re.compile(r"(?m)^Reverts ([0-9a-f]{40})\s*$")
RESTORES = re.compile(r"(?m)^Restores ([0-9a-f]{40})\s*$")


def _git(repo_dir: str, *args: str) -> str:
    return subprocess.run(["git", "-C", repo_dir, *args], capture_output=True, text=True, check=True).stdout.strip()


def expected_revert_tree(repo_dir: str, base_sha: str, target_sha: str) -> str | None:
    """Tree of base + revert(target). None if the revert does not apply cleanly."""
    _git(repo_dir, "checkout", "-q", "--detach", base_sha)
    proc = subprocess.run(["git", "-C", repo_dir, "revert", "--no-commit", "--no-edit", target_sha],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        subprocess.run(["git", "-C", repo_dir, "revert", "--abort"], capture_output=True)
        return None
    tree = _git(repo_dir, "write-tree")
    _git(repo_dir, "reset", "-q", "--hard", base_sha)
    return tree


def verify(body: str | None, head_tree: str, base_sha: str, repo_dir: str, green_shas: set[str],
           merge_commits_on_main: set[str]) -> tuple[bool, str]:
    body = body or ""
    m = REVERTS.search(body)
    if m:
        target = m.group(1)
        if target not in merge_commits_on_main:
            return False, f"{target} is not a commit on main"
        want = expected_revert_tree(repo_dir, base_sha, target)
        if want is None:
            return False, "the revert does not apply cleanly"
        return (head_tree == want), ("verified exact revert of " + target if head_tree == want
                                     else "tree differs from an exact revert")
    m = RESTORES.search(body)
    if m:
        target = m.group(1)
        if target not in green_shas:
            return False, f"{target} did not pass the nightly check"
        want = _git(repo_dir, "rev-parse", f"{target}^{{tree}}")
        return (head_tree == want), ("verified restore of " + target if head_tree == want
                                     else "tree differs from the green tree")
    return False, "no 'Reverts <sha>' or 'Restores <sha>' line"
