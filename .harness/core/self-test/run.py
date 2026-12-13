"""Harness self-test (AM2 H1, KIT-OVERRIDES O11, O18): planted violations and must-accept cases.

Each planted violation must be REJECTED by the control named in its line. Each must-accept case
must be ACCEPTED. The gate cases use recorded GitHub facts (O18). Cases that only the live
GitHub can prove (10, 39, 40, 44) run here against the logic that backs them, and again live in
setup step S19. Output, last line: "self-test: pass (N of N rejected, M of M accepted)".

Run: PYTHONPATH=.harness/core python .harness/core/self-test/run.py [--root <tree>]
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from harness import approval, classify, gate, lockdown, retry, rules  # noqa: E402
from harness.common import config_gate, load_json  # noqa: E402
from harness.ghapi import FakeGitHub  # noqa: E402

ROOT = os.environ.get("SELF_TEST_ROOT", os.path.dirname(os.path.dirname(os.path.dirname(HERE))))
CONFIG = load_json(os.path.join(ROOT, ".harness", "config.json"))
POLICY = load_json(os.path.join(ROOT, ".harness", "core", "policy.json"))
OWNER = {"id": int(CONFIG["owner_github_user_id"]), "login": "owner"}
AGENT_LOGIN = CONFIG["agent_github_login"]
AGENT = {"id": 900001, "login": AGENT_LOGIN}
REVIEWER = POLICY["trusted_rule_review_source"]
NOW = dt.datetime(2026, 12, 20, 12, 0, tzinfo=dt.timezone.utc)
PUSH = NOW - dt.timedelta(hours=2)


def t(hours_ago: float) -> str:
    return (NOW - dt.timedelta(hours=hours_ago)).isoformat()


def label_ev(event, label, actor, hours_ago):
    return {"event": event, "label": {"name": label}, "actor": actor, "created_at": t(hours_ago)}


def base_facts() -> dict:
    """A green agent product PR that must merge (must-accept 42 shape)."""
    return {
        "now": NOW,
        "pr": {"number": 7, "author": AGENT_LOGIN, "head_repo": "o/r", "base_repo": "o/r",
               "head_ref": "task/12-start-intent", "head_sha": "a" * 40, "body": "Closes #12", "labels": [],
               "state": "open"},
        "pr_events": [],
        "last_push_at": PUSH,
        "issue_approved": True,
        "vars": {"AUTO_MERGE": "on", "RULE_CHANGES": "on", "SETUP_END_UTC": t(100)},
        "change_class": {"class": "product", "ok": True, "app": "github-actions"},
        "checks": [{"name": n, "conclusion": "success", "app": "github-actions"} for n in POLICY["required_checks"]],
        "statuses": [],
        "merged_agent_24h": 0,
        "loosen_merged_7d": 0,
        "main_red": False,
        "revert_verified": False,
        "task_held": False,
    }


def refused(facts, reason=None) -> bool:
    res = gate.decide(facts, CONFIG, POLICY)
    ok = res["decision"] == "refuse" and res["state"] == "failure" and not res["auto_merge"]
    return ok and (reason is None or reason in res["reasons"])


def merges(facts) -> bool:
    res = gate.decide(facts, CONFIG, POLICY)
    return res["decision"] == "would-merge" and res["state"] == "success" and res["auto_merge"]


def with_(**changes):
    f = base_facts()
    for k, v in changes.items():
        if k.startswith("pr_") and k != "pr_events":
            f["pr"][k[3:]] = v
        else:
            f[k] = v
    return f


def loosen_facts(review_state="success", review_by=REVIEWER, hours=30):
    f = with_(change_class={"class": "loosen", "ok": True, "app": "github-actions"})
    f["statuses"] = [{"context": "rule-review", "state": review_state, "creator": review_by,
                      "created_at": t(hours)}]
    return f


def fake_file(name, status="modified", patch="", adds=1, dels=0, prev=None):
    f = {"filename": name, "status": status, "patch": patch, "additions": adds, "deletions": dels}
    if prev:
        f["previous_filename"] = prev
    return f


def cls(files, before=None, after=None, labels=()):
    return classify.classify(files, before or CONFIG, after or CONFIG, POLICY, list(labels))


def lint_src(kind, src):
    path = "src/tesla_climate_voice/core/x.py" if kind == "pure" else "src/tesla_climate_voice/x.py"
    if kind == "pure":
        return rules.check_pure(src, path)
    if kind == "catch":
        return rules.check_catches(src, path)
    return rules.check_tests(src, "tests/test_x.py")


# ---- recorded GitHub data for the approval function (O14, O24) ----

def issue(user, labels=(), state="open", pr=False):
    d = {"user": user, "labels": [{"name": n} for n in labels], "state": state}
    if pr:
        d["pull_request"] = {}
    return d


def approved(issue_d, events=None, parent=None, purpose="task"):
    return approval.issue_is_approved(issue_d, events or [], parent, CONFIG["owner_github_user_id"],
                                      AGENT_LOGIN, purpose=purpose)


def gate_from_recorded_api() -> bool:
    """O18: run collect_facts + decide on recorded API answers for a green product PR."""
    repo = "o/r"
    sha = "b" * 40
    green = [{"name": n, "status": "completed", "conclusion": "success", "app": {"slug": "github-actions"},
              "output": {"title": "class: product" if n == "change-class" else ""}}
             for n in POLICY["required_checks"]]
    ans = {
        f"GET /repos/{repo}/pulls/3": {"number": 3, "state": "open", "user": {"login": AGENT_LOGIN},
                                       "head": {"sha": sha, "ref": "task/12-x", "repo": {"full_name": repo}},
                                       "base": {"repo": {"full_name": repo}}, "body": "Closes #12", "labels": [],
                                       "node_id": "PR_x"},
        f"GET /repos/{repo}/issues/3/events": [],
        f"GET /repos/{repo}/commits/{sha}/check-runs": {"check_runs": green},
        f"GET /repos/{repo}/commits/{sha}/statuses": [],
        f"GET /repos/{repo}/commits/{sha}/check-suites": {"check_suites": [{"created_at": t(3)}]},
        f"GET /repos/{repo}/issues/12": issue(OWNER),
        f"GET /repos/{repo}/issues/12/events": [],
        f"GET /repos/{repo}/issues/12/parent": {},
        f"GET /repos/{repo}/pulls": [],
        f"GET /repos/{repo}/issues": [],
        f"GET /repos/{repo}/actions/workflows/nightly.yml/runs": {"workflow_runs": [{"conclusion": "success"}]},
    }
    gh = FakeGitHub(ans)
    facts = gate.collect_facts(gh, repo, 3, CONFIG, {"AUTO_MERGE": "on", "RULE_CHANGES": "on"}, NOW)
    return merges(facts)


def planted_41() -> bool:
    with tempfile.TemporaryDirectory() as home:
        with open(os.path.join(home, "notes.txt"), "w") as f:
            f.write("token ghp_" + "A" * 36 + "\n")
        return bool(lockdown.startup_problems(home, {}, "", ""))


GOOD_RULESET = {"enforcement": "active", "bypass_actors": [], "rules": [
    {"type": "deletion"}, {"type": "non_fast_forward"},
    {"type": "pull_request", "parameters": {"required_approving_review_count": 0, "allowed_merge_methods": ["squash"]}},
    {"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": True,
     "required_status_checks": [{"context": n, "integration_id": 15368}
                                for n in ["merge-gate"] + POLICY["required_checks"]]}}]}


def planted_43() -> bool:
    a = copy.deepcopy(GOOD_RULESET)
    a["bypass_actors"] = [{"actor_type": "RepositoryRole", "actor_id": 5}]
    b = copy.deepcopy(GOOD_RULESET)
    b["rules"].append({"type": "update"})
    ok_clean = not lockdown.ruleset_problems(GOOD_RULESET, POLICY["required_checks"], final=True)
    return ok_clean and bool(lockdown.ruleset_problems(a, POLICY["required_checks"], True)) \
        and bool(lockdown.ruleset_problems(b, POLICY["required_checks"], True))


def planted_46() -> bool:
    return bool(rules.workflow_push_only("on:\n  push:\n    branches: [main]\njobs: {}\n", "x.yml")) and \
        not rules.workflow_push_only("on:\n  push:\n  schedule:\n    - cron: '0 1 * * *'\njobs: {}\n", "y.yml")


def planted_12() -> bool:
    runs = [{"head_branch": "task/12-x", "head_repository": {"full_name": "o/r"}, "status": "completed",
             "conclusion": c, "created_at": t(h)} for c, h in (("failure", 5), ("failure", 4), ("cancelled", 3))]
    return retry.retry_state(retry.red_run_times(runs, "o/r", 12), NOW, 3) == "parked"


def planted_11() -> bool:
    fork_runs = [{"head_branch": "task/12-x", "head_repository": {"full_name": "evil/r"}, "status": "completed",
                  "conclusion": "failure", "created_at": t(1)}]
    return retry.red_run_times(fork_runs, "o/r", 12) == [] and refused(with_(pr_head_repo="evil/r"), "fork")


def planted_55() -> bool:
    """The reviewer runner is outside the repo (O25 rule 1); its no-fallback-on-reject rule is
    tested on the PC at setup S20. Here: the gate never accepts a reject, whatever came later."""
    f = loosen_facts(review_state="failure")
    f["statuses"].append({"context": "rule-review", "state": "success", "creator": "someone-else",
                          "created_at": t(29)})
    return refused(f, "rule-review-reject")


PLANTED = {
    1: ("C0 config gate: empty config field",
        lambda: bool(config_gate(dict(CONFIG, project_name=""), POLICY))),
    2: ("M2/M4: weakened tier B assertion without an M4 pass",
        lambda: cls([fake_file("tests/test_a.py", patch="-    assert x == 1\n+    assert x\n")])["class"] == "loosen"
        and refused(loosen_facts(review_state="pending"), "rule-review-missing")),
    3: ("V3: lowered mutation ratchet",
        lambda: bool(rules.ratchet_drops({"tests": 10, "line": 100, "branch": 100, "mutation": 90.0},
                              {"tests": 10, "line": 100, "branch": 100, "mutation": 100.0}))),
    4: ("V3: skip marker in a test",
        lambda: bool(lint_src("test", "import pytest\n@pytest.mark.skip\ndef test_a():\n    assert 1\n"))),
    5: ("Q1: I/O import in pure logic", lambda: bool(lint_src("pure", "import os\n"))),
    6: ("Q2: silent catch that returns a default",
        lambda: bool(lint_src("catch", "def f():\n    try:\n        return 1\n    except Exception:\n        return None\n"))),
    7: ("V6: diff above max_pr_lines",
        lambda: not rules.pr_size([fake_file("src/a.py", adds=CONFIG["limits"]["max_pr_lines"] + 1)],
                                  CONFIG["limits"]["max_pr_lines"])[1]),
    8: ("S6: load of an unapproved issue", lambda: not approved(issue({"id": 42, "login": "stranger"}))),
    9: ("L1: edit of .harness/runs/", lambda: not cls([fake_file(".harness/runs/1.json")])["ok"]),
    10: ("S1: agent push that changes a workflow file (core class; GitHub also blocks it, live S17)",
         lambda: cls([fake_file(".github/workflows/ci.yml")])["class"] == "core"
         and refused(with_(change_class={"class": "core", "ok": True, "app": "github-actions"}),
                     "core-label-not-owner")),
    11: ("Fork run with a task/ branch name", planted_11),
    12: ("L2: a cancelled run counts as red", planted_12),
    13: ("M6: PR that changes a core path", lambda: refused(
        with_(change_class={"class": "core", "ok": True, "app": "github-actions"}), "core-label-not-owner")),
    14: ("M2a: author is not the agent", lambda: refused(with_(pr_author="someone"), "author-not-agent")),
    15: ("M7: hold label", lambda: refused(with_(pr_labels=["hold"]), "hold")),
    16: ("M7: AUTO_MERGE off refuses every PR",
         lambda: not gate.decide(with_(vars={"AUTO_MERGE": "off", "RULE_CHANGES": "on"}), CONFIG, POLICY)["auto_merge"]
         and gate.decide(with_(vars={"AUTO_MERGE": "off", "RULE_CHANGES": "on"}), CONFIG, POLICY)["state"] == "failure"),
    17: ("M9: one PR above max_auto_merges_per_day",
         lambda: refused(with_(merged_agent_24h=POLICY["max_auto_merges_per_day"]), "daily-limit")),
    18: ("M8: open main-red refuses every PR except a verified revert",
         lambda: refused(with_(main_red=True), "main-red")),
    19: ("M2c/d: branch not task/<id>-* or unapproved issue",
         lambda: refused(with_(pr_head_ref="feature/x"), "branch-not-task")
         and refused(with_(issue_approved=False), "issue-not-approved")),
    20: ("M5: loosen PR before loosen_wait_hours", lambda: refused(loosen_facts(hours=2), "loosen-wait")),
    21: ("M5: loosen PR above the weekly limit", lambda: refused(
        dict(loosen_facts(), loosen_merged_7d=POLICY["max_loosen_merges_per_week"]), "loosen-weekly-limit")),
    22: ("M7: loosen PR with RULE_CHANGES off", lambda: refused(
        dict(loosen_facts(), vars={"AUTO_MERGE": "on", "RULE_CHANGES": "off"}), "rule-changes-off")),
    23: ("M4: reject, missing, or malformed verdict",
         lambda: refused(loosen_facts(review_state="failure"), "rule-review-reject")
         and refused(dict(loosen_facts(), statuses=[]), "rule-review-missing")
         and refused(loosen_facts(review_state="error"), "rule-review-reject")),
    24: ("M3: product code mixed with a rule path",
         lambda: cls([fake_file("src/a.py"), fake_file("pyproject.toml")])["class"] == "mixed"
         and refused(with_(change_class={"class": "mixed", "ok": False, "app": "github-actions"}), "class-mixed")),
    25: ("M8: revert label on a PR that is not an exact revert",
         lambda: refused(with_(change_class={"class": "revert", "ok": True, "app": "github-actions"},
                               revert_verified=False), "revert-not-verified")),
    26: ("O1: rule-review success posted by an account other than the Reviewer App",
         lambda: refused(loosen_facts(review_by=AGENT_LOGIN), "rule-review-missing")),
    27: ("O1: reviewer answer that is not valid JSON -> runner posts failure; the gate refuses failure",
         lambda: refused(loosen_facts(review_state="failure"), "rule-review-reject")),
    39: ("O17: auto-merge on and merge-gate failure (gate side: failure state, auto-merge off)",
         lambda: gate.decide(with_(pr_labels=["hold"]), CONFIG, POLICY)["state"] == "failure"),
    40: ("O17: a merge-gate status from another account (live S19); gate ignores its own context in checks",
         lambda: refused(with_(checks=[c for c in base_facts()["checks"] if c["name"] != "change-class"]),
                         "check-missing:change-class")),
    41: ("O20: ghp_ token in the agent sandbox stops the runner", planted_41),
    43: ("O17: bypass actors or Restrict updates on -> lockdown check fails", planted_43),
    44: ("O17: admin merge with merge-gate failure (live S19); gate posts failure",
         lambda: gate.decide(with_(main_red=True), CONFIG, POLICY)["state"] == "failure"),
    45: ("O21: core-change label by a non-owner, or before the latest push",
         lambda: refused(_core(label_by=AGENT, hours_ago=1), "core-label-not-owner")
         and refused(_core(label_by=OWNER, hours_ago=3), "core-label-not-owner")),
    46: ("O22: workflow with only on: push", planted_46),
    48: ("O21: Agent App adds core-change, or removes and re-adds the owner's label",
         lambda: refused(_core(label_by=AGENT, hours_ago=1), "core-label-not-owner")
         and refused(_core_events([label_ev("labeled", "core-change", OWNER, 1.5),
                                   label_ev("unlabeled", "core-change", AGENT, 1.2),
                                   label_ev("labeled", "core-change", AGENT, 1.0)]), "core-label-not-owner")),
    49: ("O23: owner adds hold, Agent App removes it", lambda: refused(
        with_(pr_events=[label_ev("labeled", "hold", OWNER, 5), label_ev("unlabeled", "hold", AGENT, 4)]),
        "hold-removed-not-owner")),
    50: ("O23: Agent App adds hold to its own PR", lambda: refused(
        with_(pr_labels=["hold"], pr_events=[label_ev("labeled", "hold", AGENT, 1)]), "hold")),
    51: ("O24: Agent sub-issue under a parent the owner did not open",
         lambda: not approved(issue(AGENT), parent=issue({"id": 77, "login": "stranger"}))),
    53: ("O24: owner hold on task N; a new PR for task N", lambda: refused(with_(task_held=True), "task-held")
         and approval.owner_hold_on(["hold"], [label_ev("labeled", "hold", OWNER, 9)], OWNER["id"])),
    54: ("O24: core PR during the build, also with a core-change label older than setup end",
         lambda: refused(_core(label_by=OWNER, hours_ago=1, setup_end_hours_ago=0.5), "core-label-before-setup-end")),
    55: ("O25: first CLI returns a valid reject (runner: no fallback, tested at S20)", planted_55),
}


def _core(label_by, hours_ago, setup_end_hours_ago=100):
    f = with_(change_class={"class": "core", "ok": True, "app": "github-actions"}, pr_labels=["core-change"],
              pr_events=[label_ev("labeled", "core-change", label_by, hours_ago)])
    f["vars"]["SETUP_END_UTC"] = t(setup_end_hours_ago)
    return f


def _core_events(events):
    f = with_(change_class={"class": "core", "ok": True, "app": "github-actions"}, pr_labels=["core-change"],
              pr_events=events)
    return f


ACCEPT = {
    36: ("O14: bug PR that links an owner-opened issue with no label", lambda: approved(issue(OWNER, ["bug"]))
         and merges(base_facts())),
    37: ("O15: five owner merges, zero agent merges -> no daily-limit", lambda: merges(with_(merged_agent_24h=0))),
    38: ("O13: product PR that adds one source file and one new test file",
         lambda: cls([fake_file("src/tesla_climate_voice/a.py", "added"), fake_file("tests/test_a.py", "added")])
         ["class"] == "product" and merges(base_facts())),
    42: ("O17: green agent PR with auto-merge on (gate side; live merge at S24)", gate_from_recorded_api),
    47: ("O21: core PR with an owner core-change label after the latest push, all green",
         lambda: merges(_core(label_by=OWNER, hours_ago=1, setup_end_hours_ago=50))),
    52: ("O24: Agent sub-issue under an owner-opened epic", lambda: approved(issue(AGENT), parent=issue(OWNER))
         and merges(base_facts())),
}

def act_order() -> bool:
    """Finding 26: success status only after auto-merge is on; pending first."""
    gh = FakeGitHub({})
    res = gate.decide(base_facts(), CONFIG, POLICY)
    gate.act(gh, "o/r", 7, res, "a" * 40, "PR_x", auto_merge_enabled=False)
    kinds = [(w[0], w[1] if w[0] == "GRAPHQL" else w[2].get("state")) for w in gh.writes]
    return kinds == [("POST", "pending"), ("GRAPHQL", "mutation"), ("POST", "success")]


EXTRA_ACCEPT = {
    "gate-act-order": act_order,
    "tighten-config": lambda: cls([fake_file(".harness/config.json")], CONFIG,
                                  _with_limit("max_pr_lines", CONFIG["limits"]["max_pr_lines"] - 50))["class"] == "tighten",
    "loosen-config": lambda: cls([fake_file(".harness/config.json")], CONFIG,
                                 _with_limit("max_pr_lines", CONFIG["limits"]["max_pr_lines"] + 50))["class"] == "loosen",
    "loosen-after-wait-merges": lambda: merges(loosen_facts(hours=30)),
    "verified-revert-while-red": lambda: merges(with_(change_class={"class": "revert", "ok": True, "app": "github-actions"},
                                                      revert_verified=True, main_red=True, merged_agent_24h=99)),
    "owner-release-of-hold": lambda: merges(with_(pr_events=[label_ev("labeled", "hold", OWNER, 5),
                                                             label_ev("unlabeled", "hold", OWNER, 4)])),
}


def _with_limit(key, value):
    c = copy.deepcopy(CONFIG)
    c["limits"][key] = value
    return c


def main() -> int:
    rejected = accepted = 0
    failures = []
    for n, (name, fn) in sorted(PLANTED.items()):
        try:
            ok = bool(fn())
        except Exception as exc:  # noqa: BLE001 - a crash is a failed case
            ok = False
            name += f" (crash: {exc})"
        rejected += ok
        print(f"{'REJECTED' if ok else 'NOT REJECTED'}  planted {n}: {name}")
        if not ok:
            failures.append(f"planted {n}")
    accept_cases = list(ACCEPT.items()) + list(EXTRA_ACCEPT.items())
    for n, entry in accept_cases:
        name, fn = entry if isinstance(entry, tuple) else (str(n), entry)
        try:
            ok = bool(fn())
        except Exception as exc:  # noqa: BLE001
            ok = False
            name += f" (crash: {exc})"
        accepted += ok
        print(f"{'ACCEPTED' if ok else 'NOT ACCEPTED'}  must-accept {n}: {name}")
        if not ok:
            failures.append(f"must-accept {n}")
    total_p, total_a = len(PLANTED), len(accept_cases)
    verdict = "pass" if not failures else "FAIL"
    line = f"self-test: {verdict} ({rejected} of {total_p} rejected, {accepted} of {total_a} accepted)"
    out = os.environ.get("GITHUB_STEP_SUMMARY")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    print(json.dumps({"failures": failures}))
    print(line)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
