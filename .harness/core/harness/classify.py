"""The change-class check (AM2 M3 with KIT-OVERRIDES O13).

Input: the PR file list (GitHub "list pull request files" shape: filename, status, patch,
previous_filename), the config before and after, the policy, and the PR labels.
Output: one class (product, tighten, loosen, revert, core) or a refusal (mixed, ledger, empty).
"""

from __future__ import annotations

TEST_DIRS = ("tests/",)
FIXTURE_DIRS = ("fixtures/",)


def _starts(path: str, prefixes) -> bool:
    return any(path == p.rstrip("/") or path.startswith(p) for p in prefixes)


def is_rule_path(path: str, policy: dict) -> bool:
    if _starts(path, policy["rule_paths"]):
        return True
    return any(path.endswith(sfx) for sfx in policy.get("rule_path_suffixes", []))


def only_added_lines(patch: str | None) -> bool:
    """True if a unified diff patch only adds lines. A missing patch is not trusted."""
    if patch is None:
        return False
    for line in patch.splitlines():
        if line.startswith("-") and not line.startswith("---"):
            return False
    return True


def flatten(obj, prefix=""):
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}{k}."))
    else:
        out[prefix[:-1]] = obj
    return out


def config_change_kind(before: dict | None, after: dict | None, policy: dict) -> str:
    """tighten only if every changed value moves in its `tighten_directions` direction."""
    if before is None or after is None:
        return "loosen"
    fb, fa = flatten(before), flatten(after)
    changed = [k for k in set(fb) | set(fa) if fb.get(k) != fa.get(k)]
    if not changed:
        return "none"
    for key in changed:
        direction = policy["tighten_directions"].get(key)
        old, new = fb.get(key), fa.get(key)
        if direction is None or not isinstance(old, (int, float)) or not isinstance(new, (int, float)):
            return "loosen"
        if direction == "down" and not new < old:
            return "loosen"
        if direction == "up" and not new > old:
            return "loosen"
    return "tighten"


def file_kind(f: dict, policy: dict, config_kind: str) -> tuple[str, str]:
    """Return (kind, reason). kind: core, ledger, product, test-add, tighten, loosen, none."""
    paths = [f["filename"]] + ([f["previous_filename"]] if f.get("previous_filename") else [])
    if any(_starts(p, [policy.get("ledger_path", ".harness/runs/")]) for p in paths):
        return "ledger", f"{f['filename']}: ledger path (L1)"
    if any(_starts(p, policy["core_paths"]) for p in paths):
        return "core", f"{f['filename']}: core path (M6)"
    path = f["filename"]
    if not any(is_rule_path(p, policy) for p in paths):
        return "product", path
    status = f.get("status")
    if path == ".harness/config.json" and status == "modified":
        return config_kind, f"{path}: config {config_kind}"
    if _starts(path, TEST_DIRS) and len(paths) == 1:
        if status == "added" or (status == "modified" and only_added_lines(f.get("patch"))):
            return "test-add", f"{path}: added tests (V2 tier A)"
        return "loosen", f"{path}: changed or removed test lines (V2 tier B)"
    if _starts(path, FIXTURE_DIRS) and len(paths) == 1 and status == "added":
        return "test-add", f"{path}: new fixture"
    return "loosen", f"{path}: rule path change ({status})"


def classify(files: list[dict], config_before, config_after, policy: dict, labels: list[str]) -> dict:
    """Return {"class": ..., "ok": bool, "reasons": [...]}. ok False means the check fails."""
    if "revert" in labels:
        return {"class": "revert", "ok": True, "reasons": ["revert label; revert-check must verify"]}
    if not files:
        return {"class": "empty", "ok": False, "reasons": ["no changed files"]}
    ckind = config_change_kind(config_before, config_after, policy)
    kinds: dict[str, list[str]] = {}
    for f in files:
        kind, reason = file_kind(f, policy, ckind)
        kinds.setdefault(kind, []).append(reason)
    if "ledger" in kinds:
        return {"class": "refused", "ok": False, "reasons": kinds["ledger"]}
    if "core" in kinds:
        return {"class": "core", "ok": True, "reasons": kinds["core"]}
    has_product = "product" in kinds
    if has_product and "loosen" in kinds:
        return {"class": "mixed", "ok": False, "reasons": kinds["loosen"] + ["mixed with product code (M3, O13)"]}
    if has_product and "tighten" in kinds:
        return {"class": "mixed", "ok": False, "reasons": kinds["tighten"] + ["rule change mixed with product code (O13)"]}
    if has_product:
        return {"class": "product", "ok": True, "reasons": kinds.get("test-add", []) + ["product paths only"]}
    if "loosen" in kinds:
        return {"class": "loosen", "ok": True, "reasons": kinds["loosen"]}
    if "tighten" in kinds or "test-add" in kinds:
        return {"class": "tighten", "ok": True, "reasons": kinds.get("tighten", []) + kinds.get("test-add", [])}
    return {"class": "empty", "ok": False, "reasons": ["no effective change"]}


def removed_assertions(files: list[dict]) -> list[str]:
    """V2: changed and removed assertion lines in tests/ (shown to the reviewer)."""
    out = []
    for f in files:
        if not _starts(f["filename"], TEST_DIRS + FIXTURE_DIRS):
            continue
        if f.get("status") == "removed":
            out.append(f"{f['filename']}: file removed")
            continue
        for line in (f.get("patch") or "").splitlines():
            if line.startswith("-") and not line.startswith("---") and "assert" in line:
                out.append(f"{f['filename']}: {line[1:].strip()[:200]}")
    return out


def task_id_from_branch(ref: str) -> int | None:
    if not ref.startswith("task/"):
        return None
    head = ref[len("task/") :].split("-", 1)[0]
    return int(head) if head.isdigit() and "-" in ref[len("task/") :] else None

