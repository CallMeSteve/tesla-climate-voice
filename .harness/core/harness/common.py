"""Shared helpers: config loading and the config gate (rule C0).

Standard library only. This folder is in the core: the agent cannot change it (M6).
"""

from __future__ import annotations

import datetime as _dt
import json
import os

CONFIG_REQUIRED = [
    "harness_version",
    "project_name",
    "repo_visibility",
    "github_plan",
    "tech_stack",
    "pure_logic_paths",
    "commands.format_check",
    "commands.lint",
    "commands.typecheck",
    "commands.test",
    "commands.mutation_test",
    "invariants_test_path",
    "limits.max_pr_lines",
    "limits.reviewer_line_trigger",
    "limits.max_red_ci_runs",
    "limits.max_run_minutes",
    "model_access_mode",
    "rule_reviewer_location",
    "owner_github_user_id",
    "agent_github_login",
    "reviewer_github_login",
]

POLICY_REQUIRED = [
    "core_policy_version",
    "merge_method",
    "max_auto_merges_per_day",
    "loosen_wait_hours",
    "max_loosen_merges_per_week",
    "rule_reviewer_model",
    "trusted_rule_review_source",
    "core_paths",
    "rule_paths",
    "required_checks",
    "tighten_directions",
]


class ConfigError(Exception):
    """A config file is missing, or a required field is empty."""


def get_path(obj: dict, dotted: str):
    cur = obj
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def is_empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def config_gate(config: dict | None, policy: dict | None) -> list[str]:
    """Return the list of problems. An empty list means the gate passes (C0)."""
    problems = []
    if config is None:
        problems.append("missing .harness/config.json")
    if policy is None:
        problems.append("missing .harness/core/policy.json")
    for name, obj, fields in (("config", config, CONFIG_REQUIRED), ("policy", policy, POLICY_REQUIRED)):
        if obj is None:
            continue
        for field in fields:
            if is_empty(get_path(obj, field)):
                problems.append(f"{name}: empty field {field}")
    return problems


def load_json(path: str):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_pair(root: str) -> tuple[dict, dict]:
    """Load config and policy from a tree. Raise ConfigError if the gate fails."""
    config = load_json(os.path.join(root, ".harness", "config.json"))
    policy = load_json(os.path.join(root, ".harness", "core", "policy.json"))
    problems = config_gate(config, policy)
    if problems:
        raise ConfigError("; ".join(problems))
    return config, policy


def parse_time(text: str | None) -> _dt.datetime | None:
    if not text:
        return None
    return _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def utcnow() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)
