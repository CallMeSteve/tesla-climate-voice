"""The merge gate (AM2 M2, M5, M7, M8, M9 with KIT-OVERRIDES O1, O6, O14, O15, O21, O23, O24).

`decide(facts, config, policy)` is pure: it reads only the facts dict. `collect_facts` reads the
GitHub API into that dict. The self-test feeds recorded facts to `decide`.

Facts keys:
  now, pr{number,author,head_repo,base_repo,head_ref,head_sha,body,labels,state},
  pr_events (issue events of the PR), last_push_at, issue_approved (bool),
  vars{AUTO_MERGE,RULE_CHANGES,SETUP_END_UTC}, change_class{class,ok,app},
  checks[{name,conclusion,app}], statuses[{context,state,creator,created_at}],
  merged_agent_24h (int), loosen_merged_7d (int), main_red (bool), revert_verified (bool),
  task_held (bool)
"""

from __future__ import annotations

import datetime as _dt
import re

from . import approval
from .classify import task_id_from_branch
from .common import parse_time

GREEN = ("success", "neutral", "skipped")
GATE_CONTEXT = "merge-gate"
REVIEW_CONTEXT = "rule-review"


def links_issue(body: str | None, number: int) -> bool:
    pat = rf"(?i)\b(close[sd]?|fix(e[sd])?|resolve[sd]?|refs?)\s+#{number}\b"
    return re.search(pat, body or "") is not None


def latest_status(statuses: list[dict], context: str, creator: str | None = None) -> dict | None:
    best = None
    for st in statuses:
        if st.get("context") != context:
            continue
        if creator is not None and st.get("creator") != creator:
            continue
        if best is None or parse_time(st["created_at"]) > parse_time(best["created_at"]):
            best = st
    return best


def decide(facts: dict, config: dict, policy: dict) -> dict:
    """Return {"decision": "would-merge"|"refuse", "reasons": [...], "state": "success"|"failure",
    "auto_merge": bool, "class": str}."""
    reasons: list[str] = []
    owner = config["owner_github_user_id"]
    pr = facts["pr"]
    labels = pr.get("labels", [])
    cls = (facts.get("change_class") or {}).get("class")
    now = facts["now"]
    revert_ok = cls == "revert" and facts.get("revert_verified") is True

    # (a) author, (b) not a fork
    if pr.get("author") != config["agent_github_login"]:
        reasons.append("author-not-agent")
    if pr.get("head_repo") != pr.get("base_repo"):
        reasons.append("fork")
    if "harness-setup" in labels:
        reasons.append("harness-setup-label")  # O6 rule 5
    # (c) branch and linked issue, (d) approved issue
    tid = task_id_from_branch(pr.get("head_ref", ""))
    if tid is None:
        reasons.append("branch-not-task")
    elif not links_issue(pr.get("body"), tid):
        reasons.append("issue-not-linked")
    elif not facts.get("issue_approved"):
        reasons.append("issue-not-approved")
    # (e) hold (O23) and task hold (O24 item 5)
    try:
        hs = approval.hold_state(labels, facts.get("pr_events"), owner)
    except ValueError:
        hs = "timeline-unreadable"
    if hs:
        reasons.append(hs)
    if facts.get("task_held"):
        reasons.append("task-held")
    # (g) change class
    cc = facts.get("change_class") or {}
    if not cc or cc.get("app") != "github-actions":
        reasons.append("class-missing")
    elif not cc.get("ok"):
        reasons.append(f"class-{cls}")
    elif cls == "core":
        try:
            ok = approval.owner_label_active(
                labels, facts.get("pr_events"), "core-change", owner, after=facts.get("last_push_at")
            )
        except ValueError:
            ok = False
        if not ok:
            reasons.append("core-label-not-owner")
        else:
            setup_end = parse_time((facts.get("vars") or {}).get("SETUP_END_UTC"))
            ev = approval.latest_label_event(facts.get("pr_events"), "core-change")
            if setup_end is not None and parse_time(ev["created_at"]) <= setup_end:
                reasons.append("core-label-before-setup-end")
    elif cls == "revert" and not revert_ok:
        reasons.append("revert-not-verified")
    elif cls == "loosen":
        reasons.extend(_loosen_reasons(facts, config, policy, now))
    # (h) daily limit (O15: agent merges only), not for a verified revert
    if not revert_ok and facts.get("merged_agent_24h", 0) >= policy["max_auto_merges_per_day"]:
        reasons.append("daily-limit")
    # (i) main red: only a verified revert
    if facts.get("main_red") and not revert_ok:
        reasons.append("main-red")
    # (j) every other check green, and every required check present
    by_name = {}
    for c in facts.get("checks", []):
        if c.get("name") == GATE_CONTEXT:
            continue
        by_name.setdefault(c["name"], []).append(c)
        if c.get("conclusion") not in GREEN:
            reasons.append(f"check-not-green:{c['name']}")
    for name in policy["required_checks"]:
        runs = by_name.get(name, [])
        if not any(r.get("app") == "github-actions" for r in runs):
            reasons.append(f"check-missing:{name}")
    reasons = sorted(set(reasons))
    decision = "refuse" if reasons else "would-merge"
    auto_on = (facts.get("vars") or {}).get("AUTO_MERGE") == "on"
    state = "success" if decision == "would-merge" and auto_on else "failure"
    return {"decision": decision, "reasons": reasons, "state": state,
            "auto_merge": state == "success", "class": cls or "unknown"}


def _loosen_reasons(facts: dict, config: dict, policy: dict, now: _dt.datetime) -> list[str]:
    out = []
    if (facts.get("vars") or {}).get("RULE_CHANGES") != "on":
        out.append("rule-changes-off")
    # O1: only a status by the Reviewer App counts
    st = latest_status(facts.get("statuses", []), REVIEW_CONTEXT, creator=policy["trusted_rule_review_source"])
    if st is None or st.get("state") == "pending":
        out.append("rule-review-missing")
    elif st.get("state") != "success":
        out.append("rule-review-reject")
    else:
        passed_at = parse_time(st["created_at"])
        if now - passed_at < _dt.timedelta(hours=policy["loosen_wait_hours"]):
            out.append("loosen-wait")
    if facts.get("loosen_merged_7d", 0) >= policy["max_loosen_merges_per_week"]:
        out.append("loosen-weekly-limit")
    return out


def status_description(result: dict) -> str:
    text = f"decision={result['decision']} class={result['class']}"
    if result["reasons"]:
        text += " reason=" + ",".join(result["reasons"])
    elif not result["auto_merge"]:
        text += " auto_merge=off"
    return text[:140]


# ---------------- Live GitHub ----------------

def _check_runs(gh, repo, sha):
    runs = gh.paginate(f"/repos/{repo}/commits/{sha}/check-runs", key="check_runs")
    return [{"name": r["name"], "conclusion": r.get("conclusion") if r.get("status") == "completed" else "pending",
             "app": (r.get("app") or {}).get("slug"), "title": (r.get("output") or {}).get("title") or ""}
            for r in runs]


def _change_class(runs):
    for r in runs:
        if r["name"] == "change-class" and r["app"] == "github-actions":
            m = re.search(r"class:\s*(\w+)", r["title"])
            if m:
                return {"class": m.group(1), "ok": r["conclusion"] == "success", "app": r["app"]}
    return {}


def _merged_prs_since(gh, repo, since):
    out = []
    for pr in gh.paginate(f"/repos/{repo}/pulls?state=closed&base=main&sort=updated&direction=desc", limit=200):
        merged = parse_time(pr.get("merged_at"))
        if merged and merged >= since:
            out.append(pr)
    return out


def last_push_time(gh, repo, sha):
    """Push time = the earliest check suite created for the head commit."""
    suites = gh.get(f"/repos/{repo}/commits/{sha}/check-suites").get("check_suites", [])
    times = [parse_time(s["created_at"]) for s in suites if s.get("created_at")]
    return min(times) if times else None


def collect_facts(gh, repo: str, number: int, config: dict, env_vars: dict, now) -> dict:
    pr = gh.get(f"/repos/{repo}/pulls/{number}")
    sha = pr["head"]["sha"]
    labels = [lb["name"] for lb in pr.get("labels", [])]
    try:
        events = gh.paginate(f"/repos/{repo}/issues/{number}/events")
    except Exception:  # noqa: BLE001 - unreadable timeline means refuse
        events = None
    runs = _check_runs(gh, repo, sha)
    statuses = [{"context": s["context"], "state": s["state"], "creator": (s.get("creator") or {}).get("login"),
                 "created_at": s["created_at"]}
                for s in gh.paginate(f"/repos/{repo}/commits/{sha}/statuses")]
    cc = _change_class(runs)
    tid = task_id_from_branch(pr["head"]["ref"])
    purpose = "revert" if cc.get("class") == "revert" else "task"
    approved = False
    if tid is not None:
        approved = approval.issue_is_approved(*approval.load_issue_facts(gh, repo, tid),
                                              config["owner_github_user_id"], config["agent_github_login"],
                                              purpose=purpose)
    day = _merged_prs_since(gh, repo, now - _dt.timedelta(hours=24))
    week = _merged_prs_since(gh, repo, now - _dt.timedelta(days=7))
    merged_agent = 0
    for p in day:
        if p["user"]["login"] == config["agent_github_login"]:
            pc = _change_class(_check_runs(gh, repo, p["head"]["sha"]))
            if pc.get("class") != "revert":
                merged_agent += 1
    loosen7 = sum(1 for p in week if _change_class(_check_runs(gh, repo, p["head"]["sha"])).get("class") == "loosen")
    red_issues = gh.paginate(f"/repos/{repo}/issues?state=open&labels={approval.MAIN_RED_LABEL}")
    nightly = gh.get(f"/repos/{repo}/actions/workflows/nightly.yml/runs?branch=main&status=completed&per_page=1")
    last = (nightly.get("workflow_runs") or [{}])[0]
    main_red = bool(red_issues) or last.get("conclusion") == "failure"
    task_held = False
    if tid is not None:
        for other in gh.paginate(f"/repos/{repo}/pulls?state=all&per_page=100", limit=300):
            if task_id_from_branch(other["head"]["ref"]) != tid or other["number"] == number:
                continue
            olabels = [lb["name"] for lb in other.get("labels", [])]
            if "hold" in olabels:
                try:
                    oev = gh.paginate(f"/repos/{repo}/issues/{other['number']}/events")
                    if approval.owner_hold_on(olabels, oev, config["owner_github_user_id"]):
                        task_held = True
                except Exception:  # noqa: BLE001 - unreadable: treat as held (safe)
                    task_held = True
    revert_verified = any(r["name"] == "revert-check" and r["app"] == "github-actions"
                          and r["conclusion"] == "success" and "verified" in r["title"] for r in runs)
    return {
        "now": now,
        "pr": {"number": number, "author": pr["user"]["login"], "head_repo": pr["head"]["repo"]["full_name"]
               if pr["head"].get("repo") else None, "base_repo": pr["base"]["repo"]["full_name"],
               "head_ref": pr["head"]["ref"], "head_sha": sha, "body": pr.get("body"), "labels": labels,
               "state": pr["state"]},
        "pr_events": events,
        "last_push_at": last_push_time(gh, repo, sha),
        "issue_approved": approved,
        "vars": env_vars,
        "change_class": cc,
        "checks": [r for r in runs if r["name"] not in ("merge-gate",)],
        "statuses": statuses,
        "merged_agent_24h": merged_agent,
        "loosen_merged_7d": loosen7,
        "main_red": main_red,
        "revert_verified": revert_verified,
        "task_held": task_held,
    }


ENABLE = ("mutation($id: ID!) { enablePullRequestAutoMerge(input: {pullRequestId: $id, mergeMethod: SQUASH}) "
          "{ clientMutationId } }")
DISABLE = "mutation($id: ID!) { disablePullRequestAutoMerge(input: {pullRequestId: $id}) { clientMutationId } }"


def act(gh, repo: str, number: int, result: dict, sha: str, node_id: str, auto_merge_enabled: bool) -> None:
    """Turn auto-merge on or off, and post the merge-gate status.

    Order for a pass: post `pending`, turn on auto-merge, then post `success`. GitHub refuses to turn on
    auto-merge for a PR that is already mergeable ("clean status"), so the success status must come
    last (finding 26). If auto-merge cannot be turned on, the status is `failure`.
    """
    def post(state: str, desc: str) -> None:
        gh.post(f"/repos/{repo}/statuses/{sha}", {"state": state, "context": GATE_CONTEXT, "description": desc[:140]})

    desc = status_description(result)
    if not result["auto_merge"]:
        post(result["state"], desc)
        if auto_merge_enabled:
            gh.graphql(DISABLE, {"id": node_id})
        return
    if not auto_merge_enabled:
        post("pending", desc)
        try:
            gh.graphql(ENABLE, {"id": node_id})
        except Exception as exc:  # noqa: BLE001 - never leave a success status without auto-merge
            post("failure", f"decision=refuse reason=auto-merge-not-enabled {str(exc)[:60]}")
            raise
    post("success", desc)
