"""Command line for the harness checks. Workflows call: python -m harness.cli <command> ...

Run it with PYTHONPATH=<trusted>/.harness/core, where <trusted> is a checkout of `main`
(rule V1). The working directory is the PR tree.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import shlex
import subprocess
import sys

from . import approval, classify, gate, lockdown, retry, revert, rules
from .common import ConfigError, config_gate, load_json, load_pair, parse_time, utcnow


def _repo() -> str:
    return os.environ["GITHUB_REPOSITORY"]


def _gh():
    from .ghapi import GitHub
    return GitHub()


def _summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    print(text)


def _check_run(gh, name: str, sha: str, ok: bool, title: str, summary: str) -> None:
    """Create a named check run (needs checks: write). The gate and the reviewer runner read it."""
    gh.post(f"/repos/{_repo()}/check-runs", {
        "name": name, "head_sha": sha, "status": "completed",
        "conclusion": "success" if ok else "failure",
        "output": {"title": title[:250], "summary": summary[:60000] or title, "text": summary[:60000]},
    })


def _pr_files(gh, number: int) -> list[dict]:
    return gh.paginate(f"/repos/{_repo()}/pulls/{number}/files", limit=3000)


def cmd_config_gate(a) -> int:
    problems = config_gate(load_json(os.path.join(a.root, ".harness/config.json")),
                           load_json(os.path.join(a.root, ".harness/core/policy.json")))
    for p in problems:
        print(f"C0: {p}")
    print("config-gate:", "pass" if not problems else "FAIL")
    return 1 if problems else 0


def cmd_lint_rules(a) -> int:
    config, _ = load_pair(a.trusted)
    found = rules.lint_tree(a.root, config)
    for f in found:
        print(f)
    print("lint-rules:", "pass" if not found else f"FAIL ({len(found)})")
    return 1 if found else 0


def cmd_run(a) -> int:
    """Run one configured command from the trusted config (V1)."""
    config, _ = load_pair(a.trusted)
    cmd = config["commands"][a.name]
    if a.name == "test" and a.paths:
        cmd += " " + " ".join(shlex.quote(p) for p in a.paths)
    print(f"$ {cmd}")
    rc = subprocess.run(cmd, shell=True, cwd=a.root).returncode  # noqa: S602 - trusted config from main
    if rc != 0 and a.name == "test" and a.rerun:
        print("V5: one re-run of the failed tests on the same commit")
        rc2 = subprocess.run(cmd + " --lf", shell=True, cwd=a.root).returncode  # noqa: S602
        if rc2 == 0:
            print("::warning title=flaky::the test result changed on a re-run (V5)")
            return 0
    if a.name == "test" and rc == 5:
        print("V1: zero tests discovered is a failure")
    return rc


def cmd_pr_size(a) -> int:
    gh = _gh()
    config, _ = load_pair(a.trusted)
    if a.bootstrap:
        print("pr-size: setup bundle; the size gate is not on main yet (O6 rule 5)")
        return 0
    n, ok = rules.pr_size(_pr_files(gh, a.pr), config["limits"]["max_pr_lines"])
    print(f"pr-size: {n} changed lines, limit {config['limits']['max_pr_lines']}:", "pass" if ok else "FAIL")
    return 0 if ok else 1


def cmd_secret_scan(a) -> int:
    found = rules.scan_added_lines(_pr_files(_gh(), a.pr))
    for f in found:
        print(f"S5: {f}")
    print("secret-scan:", "pass" if not found else "FAIL")
    return 1 if found else 0


def cmd_core_lint(a) -> int:
    found = rules.core_lint(a.root)
    for f in found:
        print(f)
    print("core-lint:", "pass" if not found else "FAIL")
    return 1 if found else 0


def _config_at(gh, ref: str):
    try:
        text = gh.get_raw(f"/repos/{_repo()}/contents/.harness/config.json?ref={ref}",
                          accept="application/vnd.github.raw")
        return json.loads(text)
    except Exception:  # noqa: BLE001 - missing config counts as a loosen change
        return None


def cmd_classify(a) -> int:
    gh = _gh()
    _, policy = load_pair(a.trusted)
    pr = gh.get(f"/repos/{_repo()}/pulls/{a.pr}")
    files = _pr_files(gh, a.pr)
    labels = [lb["name"] for lb in pr.get("labels", [])]
    res = classify.classify(files, _config_at(gh, pr["base"]["sha"]), _config_at(gh, pr["head"]["sha"]),
                            policy, labels)
    summary = "\n".join(f"- {r}" for r in res["reasons"])
    _check_run(gh, "change-class", pr["head"]["sha"], res["ok"], f"class: {res['class']}", summary)
    _summary(f"change-class: class {res['class']} ({'ok' if res['ok'] else 'refused'})\n{summary}")
    return 0 if res["ok"] else 1


def cmd_test_integrity(a) -> int:
    gh = _gh()
    pr = gh.get(f"/repos/{_repo()}/pulls/{a.pr}")
    lines = classify.removed_assertions(_pr_files(gh, a.pr))
    text = "\n".join(lines) if lines else "No changed or removed assertions."
    _check_run(gh, "test-integrity", pr["head"]["sha"], True,
               f"{len(lines)} changed or removed assertions", text)
    _summary(f"test-integrity (V2):\n{text}")
    return 0


def cmd_retry_cap(a) -> int:
    gh = _gh()
    config, _ = load_pair(a.trusted)
    pr = gh.get(f"/repos/{_repo()}/pulls/{a.pr}")
    tid = classify.task_id_from_branch(pr["head"]["ref"])
    if tid is None:
        print("retry-cap: not a task branch; the merge gate refuses it (M2 c)")
        return 0
    runs = gh.paginate(f"/repos/{_repo()}/actions/workflows/ci.yml/runs?event=pull_request",
                       key="workflow_runs", limit=500)
    reds = retry.red_run_times([r for r in runs if r.get("id") != int(os.environ.get("GITHUB_RUN_ID", 0))],
                               _repo(), tid)
    reset_at = None
    try:
        ev = approval.latest_label_event(gh.paginate(f"/repos/{_repo()}/issues/{tid}/events"), "retry-reset")
        if ev and ev["event"] == "labeled" and str(ev["actor"]["id"]) == str(config["owner_github_user_id"]):
            reset_at = parse_time(ev["created_at"])
    except (ValueError, KeyError):
        reset_at = None
    state = retry.retry_state(reds, utcnow(), config["limits"]["max_red_ci_runs"], reset_at)
    print(f"retry-cap: task {tid}, {len(reds)} red runs, state {state}")
    return 0 if state == "ok" else 1


def cmd_revert_check(a) -> int:
    gh = _gh()
    pr = gh.get(f"/repos/{_repo()}/pulls/{a.pr}")
    labels = [lb["name"] for lb in pr.get("labels", [])]
    sha = pr["head"]["sha"]
    if "revert" not in labels:
        _check_run(gh, "revert-check", sha, True, "not a revert", "No revert label.")
        return 0
    head_tree = subprocess.run(["git", "-C", a.repo_dir, "rev-parse", f"{sha}^{{tree}}"],
                               capture_output=True, text=True, check=True).stdout.strip()
    main_commits = set(subprocess.run(["git", "-C", a.repo_dir, "rev-list", "origin/main"],
                                      capture_output=True, text=True, check=True).stdout.split())
    nightly = gh.paginate(f"/repos/{_repo()}/actions/workflows/nightly.yml/runs?branch=main&status=success",
                          key="workflow_runs", limit=200)
    green = {r["head_sha"] for r in nightly}
    ok, why = revert.verify(pr.get("body"), head_tree, pr["base"]["sha"], a.repo_dir, green, main_commits)
    _check_run(gh, "revert-check", sha, ok, why, why)
    print("revert-check:", why)
    return 0 if ok else 1


def _added_test_files(files: list[dict]) -> list[str]:
    return [f["filename"] for f in files if f["filename"].startswith("tests/") and f["filename"].endswith(".py")
            and f.get("status") in ("added", "modified") and os.path.basename(f["filename"]).startswith("test_")]


def cmd_regression_proof(a) -> int:
    gh = _gh()
    config, _ = load_pair(a.trusted)
    pr = gh.get(f"/repos/{_repo()}/pulls/{a.pr}")
    tid = classify.task_id_from_branch(pr["head"]["ref"])
    if tid is None:
        print("regression-proof: not a task branch; the merge gate refuses it")
        return 0
    issue = gh.get(f"/repos/{_repo()}/issues/{tid}")
    if "bug" not in [lb["name"] for lb in issue.get("labels", [])]:
        print("regression-proof: issue has no bug label; not needed")
        return 0
    tests = _added_test_files(_pr_files(gh, a.pr))
    if not tests:
        print("regression-proof: FAIL, a bug PR must add a test (V4)")
        return 1
    for t in tests:
        os.makedirs(os.path.dirname(os.path.join(a.base_dir, t)), exist_ok=True)
        with open(os.path.join(a.root, t), encoding="utf-8") as src, \
                open(os.path.join(a.base_dir, t), "w", encoding="utf-8") as dst:
            dst.write(src.read())
    cmd = config["commands"]["test"] + " " + " ".join(shlex.quote(t) for t in tests)
    base_rc = subprocess.run(cmd, shell=True, cwd=a.base_dir).returncode  # noqa: S602
    head_rc = subprocess.run(cmd, shell=True, cwd=a.root).returncode  # noqa: S602
    ok = base_rc != 0 and head_rc == 0
    print(f"regression-proof: base exit {base_rc} (must fail), head exit {head_rc} (must pass):",
          "pass" if ok else "FAIL")
    return 0 if ok else 1


def _metrics(root: str, config: dict) -> dict:
    """V3 ratchet values: test count, line and branch coverage, mutation score."""
    if not os.path.isdir(os.path.join(root, "src")):
        return {}
    env = dict(os.environ, PYTHONPATH=os.path.join(root, "src"))
    col = subprocess.run("pytest -q --collect-only -p no:cacheprovider", shell=True, cwd=root,  # noqa: S602
                         capture_output=True, text=True, env=env).stdout
    count = sum(1 for line in col.splitlines() if "::" in line)
    test_cmd = config["commands"]["test"].replace("pytest", "coverage run -m pytest", 1)
    subprocess.run(test_cmd, shell=True, cwd=root, env=env, capture_output=True)  # noqa: S602
    subprocess.run("coverage json -o cov.json", shell=True, cwd=root, env=env, capture_output=True)  # noqa: S602
    cov = load_json(os.path.join(root, "cov.json")) or {"totals": {}}
    t = cov["totals"]
    line = 100.0 * t.get("covered_lines", 0) / t["num_statements"] if t.get("num_statements") else 100.0
    branch = 100.0 * t.get("covered_branches", 0) / t["num_branches"] if t.get("num_branches") else 100.0
    subprocess.run(config["commands"]["mutation_test"], shell=True, cwd=root, env=env,  # noqa: S602
                   capture_output=True)
    subprocess.run("mutmut export-cicd-stats", shell=True, cwd=root, env=env, capture_output=True)  # noqa: S602
    st = load_json(os.path.join(root, "mutants", "mutmut-cicd-stats.json")) or {}
    total = st.get("total", 0)
    mutation = 100.0 * st.get("killed", 0) / total if total else 100.0
    return {"tests": count, "line": round(line, 2), "branch": round(branch, 2), "mutation": round(mutation, 2)}


def cmd_ratchets(a) -> int:
    config, _ = load_pair(a.trusted)
    head = _metrics(a.root, config)
    base = _metrics(a.base_dir, config) if a.base_dir else {}
    print("head:", json.dumps(head), "\nbase:", json.dumps(base))
    bad = rules.ratchet_drops(head, base)
    print("ratchets:", "pass" if not bad else f"FAIL (dropped: {', '.join(bad)})")
    return 1 if bad else 0


def cmd_gate(a) -> int:
    gh = _gh()
    config, policy = load_pair(a.trusted)
    env_vars = {"AUTO_MERGE": os.environ.get("AUTO_MERGE", "off"), "RULE_CHANGES": os.environ.get("RULE_CHANGES", "off"),
                "SETUP_END_UTC": os.environ.get("SETUP_END_UTC", "")}
    if a.self_check:
        sha = gh.get(f"/repos/{_repo()}/commits/main")["sha"]
        gh.post(f"/repos/{_repo()}/statuses/{sha}", {"state": "success", "context": gate.GATE_CONTEXT,
                                                     "description": "decision=self-check (O17 smoke test)"})
        print("merge-gate self-check status posted on", sha)
        return 0
    numbers = a.pr or [p["number"] for p in gh.paginate(f"/repos/{_repo()}/pulls?state=open")]
    for n in numbers:
        pr = gh.get(f"/repos/{_repo()}/pulls/{n}")
        if pr["state"] != "open":
            continue
        facts = gate.collect_facts(gh, _repo(), n, config, env_vars, utcnow())
        res = gate.decide(facts, config, policy)
        gate.act(gh, _repo(), n, res, pr["head"]["sha"], pr["node_id"], pr.get("auto_merge") is not None)
        record = {"pr_number": n, "change_class": res["class"], "decision": res["decision"],
                  "reason": res["reasons"], "auto_merge": res["auto_merge"],
                  "timestamp": utcnow().isoformat()}
        _summary(f"PR #{n}: {gate.status_description(res)}")
        _ledger_write(gh, f"gate-{n}-{pr['head']['sha'][:12]}-{int(utcnow().timestamp())}", record)
    return 0


def _ledger_write(gh, name: str, record: dict) -> None:
    """L1: append one fact record to the harness-ledger branch. Never read by a control."""
    import base64
    repo = _repo()
    try:
        gh.get(f"/repos/{repo}/branches/harness-ledger")
    except Exception:  # noqa: BLE001 - create the branch from main once
        sha = gh.get(f"/repos/{repo}/commits/main")["sha"]
        gh.post(f"/repos/{repo}/git/refs", {"ref": "refs/heads/harness-ledger", "sha": sha})
    content = base64.b64encode(json.dumps(record, indent=1).encode()).decode()
    import time
    for attempt in range(5):
        try:
            gh.put(f"/repos/{repo}/contents/.harness/runs/{name}.json",
                   {"message": f"ledger: {name}", "content": content, "branch": "harness-ledger"})
            return
        except Exception:  # noqa: BLE001 - branch head moved (409); retry with backoff
            time.sleep(2 + 3 * attempt)
    print(f"ledger: could not write {name} after 5 tries")


def cmd_ledger(a) -> int:
    gh = _gh()
    run = gh.get(f"/repos/{_repo()}/actions/runs/{a.run_id}")
    if (run.get("head_repository") or {}).get("full_name") != _repo():
        print("ledger: fork run ignored")
        return 0
    jobs = gh.paginate(f"/repos/{_repo()}/actions/runs/{a.run_id}/jobs", key="jobs")
    tid = classify.task_id_from_branch(run.get("head_branch") or "")
    diff_stat = None
    prs = run.get("pull_requests") or []
    if prs:
        p = gh.get(f"/repos/{_repo()}/pulls/{prs[0]['number']}")
        diff_stat = {"additions": p["additions"], "deletions": p["deletions"], "changed_files": p["changed_files"]}
    record = {"run_id": run["id"], "task_id": tid, "commit_sha": run["head_sha"], "diff_stat": diff_stat,
              "check_exit_codes": {j["name"]: j.get("conclusion") for j in jobs},
              "timestamp": run.get("updated_at")}
    _ledger_write(gh, str(run["id"]), record)
    print("ledger:", json.dumps(record))
    return 0


def cmd_nightly_report(a) -> int:
    """M8 + O20 rule 5 + O16 rule 4: open or close main-red, list merges by a person, check the hourly gate."""
    gh = _gh()
    repo = _repo()
    red = gh.paginate(f"/repos/{repo}/issues?state=open&labels={approval.MAIN_RED_LABEL}")
    if a.result != "success" and not red:
        gh.post(f"/repos/{repo}/issues", {"title": "main is red (nightly check failed)",
                                          "labels": [approval.MAIN_RED_LABEL],
                                          "body": f"Nightly run {os.environ.get('GITHUB_RUN_ID')} failed on main."})
    if a.result == "success":
        for issue in red:
            gh.patch(f"/repos/{repo}/issues/{issue['number']}", {"state": "closed"})
    since = utcnow() - _dt.timedelta(hours=24)
    lines = []
    for pr in gate._merged_prs_since(gh, repo, since):
        by = (pr.get("merged_by") or {}).get("login")
        if by and by != "github-actions[bot]":
            lines.append(f"- PR #{pr['number']} merged by a person: {by}")
    runs = gh.get(f"/repos/{repo}/actions/workflows/merge-gate.yml/runs?event=schedule&per_page=1")
    last = (runs.get("workflow_runs") or [{}])[0]
    if not last or not last.get("created_at") or utcnow() - parse_time(last["created_at"]) > _dt.timedelta(hours=3):
        lines.append("- The hourly merge-gate run did not run in the last 3 hours (O16 rule 4).")
    _summary("Nightly report:\n" + ("\n".join(lines) if lines else "- nothing to report"))
    return 0


def cmd_lockdown(a) -> int:
    """O20 rule 6: ruleset active, empty bypass list, Restrict updates off, merge-gate required."""
    gh = _gh()
    _, policy = load_pair(a.trusted)
    found = None
    for rs in gh.get(f"/repos/{_repo()}/rulesets"):
        full = gh.get(f"/repos/{_repo()}/rulesets/{rs['id']}")
        include = full.get("conditions", {}).get("ref_name", {}).get("include", [])
        if full.get("target") == "branch" and ("~DEFAULT_BRANCH" in include or "refs/heads/main" in include):
            found = full
    problems = lockdown.ruleset_problems(found, policy["required_checks"], final=not a.initial)
    for p in problems:
        print("LOCKDOWN:", p)
    print("verify-lockdown:", "pass" if not problems else "FAIL")
    return 1 if problems else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="harness")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("config-gate")
    s.add_argument("--root", default=".")
    s = sub.add_parser("lint-rules")
    s.add_argument("--root", default=".")
    s.add_argument("--trusted", default=".")
    s = sub.add_parser("run")
    s.add_argument("name")
    s.add_argument("paths", nargs="*")
    s.add_argument("--root", default=".")
    s.add_argument("--trusted", default=".")
    s.add_argument("--rerun", action="store_true")
    for name in ("pr-size", "secret-scan", "classify", "test-integrity", "retry-cap", "revert-check",
                 "regression-proof"):
        s = sub.add_parser(name)
        s.add_argument("--pr", type=int, required=True)
        s.add_argument("--trusted", default=".")
        s.add_argument("--root", default=".")
        s.add_argument("--repo-dir", default=".")
        s.add_argument("--base-dir", default="")
        s.add_argument("--bootstrap", action="store_true")
    s = sub.add_parser("core-lint")
    s.add_argument("--root", default=".")
    s = sub.add_parser("ratchets")
    s.add_argument("--root", default=".")
    s.add_argument("--base-dir", default="")
    s.add_argument("--trusted", default=".")
    s = sub.add_parser("gate")
    s.add_argument("--pr", type=int, action="append")
    s.add_argument("--trusted", default=".")
    s.add_argument("--self-check", action="store_true")
    s = sub.add_parser("ledger")
    s.add_argument("--run-id", required=True)
    s = sub.add_parser("lockdown")
    s.add_argument("--trusted", default=".")
    s.add_argument("--initial", action="store_true")
    s = sub.add_parser("nightly-report")
    s.add_argument("--result", required=True)
    a = ap.parse_args(argv)
    fn = {
        "config-gate": cmd_config_gate, "lint-rules": cmd_lint_rules, "run": cmd_run, "pr-size": cmd_pr_size,
        "secret-scan": cmd_secret_scan, "core-lint": cmd_core_lint, "classify": cmd_classify,
        "test-integrity": cmd_test_integrity, "retry-cap": cmd_retry_cap, "revert-check": cmd_revert_check,
        "regression-proof": cmd_regression_proof, "ratchets": cmd_ratchets, "gate": cmd_gate,
        "ledger": cmd_ledger, "nightly-report": cmd_nightly_report, "lockdown": cmd_lockdown,
    }[a.cmd]
    try:
        return fn(a)
    except ConfigError as exc:
        print(f"C0 config gate: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
