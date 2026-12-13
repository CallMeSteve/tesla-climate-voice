"""The one approval function (KIT-OVERRIDES O14) and the label-actor checks (O21, O23, O24).

Every check that needs an approved issue calls `issue_is_approved`. The core lint
(`core_lint.py`) fails if the label name of the approval label appears in another core script.
"""

from __future__ import annotations

from .common import parse_time

APPROVED_LABEL = "approved"
MAIN_RED_LABEL = "main-red"


def _same_id(actor: dict | None, user_id: str | int) -> bool:
    return actor is not None and str(actor.get("id")) == str(user_id)


def latest_label_event(events: list[dict] | None, label: str) -> dict | None:
    """Latest `labeled` or `unlabeled` event for one label, or None.

    Raise ValueError if the events cannot be read (missing field): callers refuse then.
    """
    if events is None:
        raise ValueError("timeline unreadable")
    latest = None
    for ev in events:
        if ev.get("event") not in ("labeled", "unlabeled"):
            continue
        if (ev.get("label") or {}).get("name") != label:
            continue
        if "created_at" not in ev or "actor" not in ev:
            raise ValueError("label event without actor or time")
        if latest is None or parse_time(ev["created_at"]) >= parse_time(latest["created_at"]):
            latest = ev
    return latest


def owner_label_active(labels_now: list[str], events, label: str, owner_id, after=None) -> bool:
    """True if `label` is on the item now, and its latest `labeled` event is by the owner
    (numeric id) and later than `after` (for example the latest push). Used for
    `core-change` (O21) and `approved` (O14)."""
    if label not in labels_now:
        return False
    ev = latest_label_event(events, label)
    if ev is None or ev["event"] != "labeled" or not _same_id(ev.get("actor"), owner_id):
        return False
    return not (after is not None and parse_time(ev["created_at"]) <= after)


def hold_state(labels_now: list[str], events, owner_id) -> str | None:
    """O23: a hold from anyone stops; only the owner's removal releases.

    Return None (no hold), "hold", or "hold-removed-not-owner".
    """
    if "hold" in labels_now:
        return "hold"
    ev = latest_label_event(events, "hold")
    if ev is not None and ev["event"] == "unlabeled" and not _same_id(ev.get("actor"), owner_id):
        return "hold-removed-not-owner"
    return None


def owner_hold_on(labels_now: list[str], events, owner_id) -> bool:
    """O24 item 5: the owner's hold is on this PR now (open or closed)."""
    if "hold" not in labels_now:
        return False
    ev = latest_label_event(events, "hold")
    return ev is not None and ev["event"] == "labeled" and _same_id(ev.get("actor"), owner_id)


def issue_is_approved(
    issue: dict | None,
    events: list[dict] | None,
    parent: dict | None,
    owner_id,
    agent_login: str,
    purpose: str = "task",
) -> bool:
    """O14 + O24: an issue is approved if
    - the owner (numeric id) opened it, or
    - the owner applied the approval label (latest labeled event, label still on), or
    - the Agent App opened it as a sub-issue of an issue that the owner opened (depth 1), or
    - purpose is "revert" and it is an open `main-red` issue opened by GitHub Actions (M8).
    Any missing data means not approved.
    """
    if not issue or "user" not in issue:
        return False
    user = issue["user"] or {}
    labels = [lb.get("name") for lb in issue.get("labels", [])]
    if purpose == "revert" and MAIN_RED_LABEL in labels:
        return user.get("login") == "github-actions[bot]" and issue.get("state") == "open"
    if issue.get("pull_request"):
        return False
    if _same_id(user, owner_id):
        return True
    try:
        if owner_label_active(labels, events, APPROVED_LABEL, owner_id):
            return True
    except ValueError:
        return False
    if user.get("login") == agent_login and parent and parent.get("user"):
        return _same_id(parent["user"], owner_id) and not parent.get("pull_request")
    return False


def load_issue_facts(gh, repo: str, number: int) -> tuple[dict | None, list | None, dict | None]:
    """Read an issue, its events, and its parent (sub-issues API). Missing data -> None."""
    try:
        issue = gh.get(f"/repos/{repo}/issues/{number}")
    except Exception:  # noqa: BLE001 - unreadable means not approved
        return None, None, None
    try:
        events = gh.paginate(f"/repos/{repo}/issues/{number}/events")
    except Exception:  # noqa: BLE001
        events = None
    parent = None
    try:
        parent = gh.get(f"/repos/{repo}/issues/{number}/parent")
    except Exception:  # noqa: BLE001 - no parent
        parent = None
    return issue, events, parent
