"""Static checks on the PR tree: Q1, Q2, V3 lint bans, V6 size, S5 secret scan, core lint (O14, O22)."""

from __future__ import annotations

import ast
import os
import re

PURE_BANNED_MODULES = {
    "os", "sys", "io", "socket", "time", "random", "secrets", "datetime", "pathlib", "shutil",
    "subprocess", "urllib", "http", "requests", "httpx", "sqlite3", "pickle", "shelve", "tempfile",
    "asyncio", "threading", "multiprocessing", "logging", "boto3", "json",
}
PURE_BANNED_CALLS = {"open", "input", "print", "eval", "exec", "__import__"}
SKIP_MARKERS = {"skip", "skipif", "xfail", "only", "focus"}
TYPED_ERROR = re.compile(r"(Error|Reject|Rejection|Failure)$")


def _py_files(root: str, rel_dirs: list[str]):
    for rel in rel_dirs:
        base = os.path.join(root, rel)
        if os.path.isfile(base) and base.endswith(".py"):
            yield os.path.relpath(base, root).replace(os.sep, "/")
            continue
        for d, _, files in os.walk(base):
            for name in files:
                if name.endswith(".py"):
                    yield os.path.relpath(os.path.join(d, name), root).replace(os.sep, "/")


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def check_pure(source: str, path: str) -> list[str]:
    """Q1: no I/O, network, clock, randomness, storage imports, no exception handlers."""
    out = []
    tree = ast.parse(source, path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in PURE_BANNED_MODULES:
                    out.append(f"{path}:{node.lineno}: Q1 banned import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if node.level == 0 and mod in PURE_BANNED_MODULES:
                out.append(f"{path}:{node.lineno}: Q1 banned import {node.module}")
        elif isinstance(node, (ast.Try, getattr(ast, "TryStar", ast.Try))):
            out.append(f"{path}:{node.lineno}: Q1 exception handler in pure logic")
        elif isinstance(node, ast.Call) and _call_name(node.func) in PURE_BANNED_CALLS \
                and isinstance(node.func, ast.Name):
            out.append(f"{path}:{node.lineno}: Q1 banned call {node.func.id}()")
    return out


def _handler_ok(handler: ast.ExceptHandler) -> bool:
    for node in ast.walk(handler):
        if isinstance(node, ast.Raise):
            return True
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Call) \
                and TYPED_ERROR.search(_call_name(node.value.func)):
            return True
    return False


def check_catches(source: str, path: str) -> list[str]:
    """Q2: each catch rethrows or returns a typed error."""
    out = []
    for node in ast.walk(ast.parse(source, path)):
        if isinstance(node, ast.ExceptHandler) and not _handler_ok(node):
            out.append(f"{path}:{node.lineno}: Q2 catch must re-raise or return a typed error")
    return out


def check_tests(source: str, path: str) -> list[str]:
    """V3: no skip or focus markers, no empty test bodies."""
    out = []
    for node in ast.walk(ast.parse(source, path)):
        if isinstance(node, ast.Attribute) and node.attr in SKIP_MARKERS:
            out.append(f"{path}:{node.lineno}: V3 skip or focus marker .{node.attr}")
        if isinstance(node, ast.Call) and _call_name(node.func) in ("skip", "skipTest", "importorskip", "xfail"):
            out.append(f"{path}:{node.lineno}: V3 skip call")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            body = [b for b in node.body if not (isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant))]
            if not body or all(isinstance(b, ast.Pass) for b in body):
                out.append(f"{path}:{node.lineno}: V3 empty test body {node.name}")
    return out


def lint_tree(root: str, config: dict) -> list[str]:
    out = []
    pure = config["pure_logic_paths"]
    for rel in _py_files(root, ["src", "tests"]):
        with open(os.path.join(root, rel), encoding="utf-8") as f:
            src = f.read()
        if any(rel.startswith(p) for p in pure):
            out += check_pure(src, rel)
        else:
            out += check_catches(src, rel)
        if rel.startswith("tests/"):
            out += check_tests(src, rel)
    return out


LOCK_SUFFIXES = (".lock", "-lock.json", ".lockfile")


def pr_size(files: list[dict], max_lines: int) -> tuple[int, bool]:
    """V6: changed lines, lock files excluded."""
    n = sum(f.get("additions", 0) + f.get("deletions", 0) for f in files
            if not f["filename"].endswith(LOCK_SUFFIXES))
    return n, n <= max_lines


SECRET_PATTERNS = [
    ("github token", re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}")),
    ("anthropic token", re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai key", re.compile(r"\bsk-(proj-)?[A-Za-z0-9]{32,}")),
    ("aws key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("email", re.compile(r"(?<![\\A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@(?!example\.(com|org|net)\b)"
                        r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")),
    ("vin (real-looking)", re.compile(r"\b(?!TEST)[A-HJ-NPR-Z0-9]{17}\b")),
    ("phone", re.compile(r"\b\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b")),
]


def scan_added_lines(files: list[dict]) -> list[str]:
    """S5: scan the added lines of the PR for secrets and personal data. Synthetic VINs start
    with TEST; synthetic emails use example.com."""
    out = []
    for f in files:
        for line in (f.get("patch") or "").splitlines():
            if not line.startswith("+") or line.startswith("+++"):
                continue
            for name, pat in SECRET_PATTERNS:
                m = pat.search(line)
                if m and not (name.startswith("vin") and not re.search(r"\d", m.group(0))):
                    out.append(f"{f['filename']}: {name}")
    return sorted(set(out))


def core_lint(root: str) -> list[str]:
    """O14 rule 3 and O22 rule 2."""
    out = []
    label_word = re.compile(r"[\"']" + "appro" + r"ved[\"']")
    core = os.path.join(root, ".harness", "core", "harness")
    for name in sorted(os.listdir(core)) if os.path.isdir(core) else []:
        if name.endswith(".py") and name != "approval.py":
            with open(os.path.join(core, name), encoding="utf-8") as f:
                if label_word.search(f.read()):
                    out.append(f".harness/core/harness/{name}: approval label used outside approval.py (O14)")
    wf = os.path.join(root, ".github", "workflows")
    for name in sorted(os.listdir(wf)) if os.path.isdir(wf) else []:
        if name.endswith((".yml", ".yaml")):
            with open(os.path.join(wf, name), encoding="utf-8") as f:
                out += workflow_push_only(f.read(), name)
    return out


def workflow_push_only(text: str, name: str) -> list[str]:
    """O22: a workflow must not have `push` (to main) as its only trigger."""
    m = re.search(r"(?ms)^on:[ \t]*\n(.*?)^(?=\S)", text + "\nEND:\n")
    block = m.group(1) if m else ""
    inline = re.search(r"(?m)^on:[ \t]*(\[.*\]|\w+)[ \t]*$", text)
    triggers = set()
    if inline and inline.group(1).strip():
        triggers = {t.strip() for t in inline.group(1).strip("[]").split(",") if t.strip()}
    else:
        triggers = set(re.findall(r"(?m)^  ([a-z_]+):?", block))
    if triggers == {"push"}:
        return [f".github/workflows/{name}: only trigger is push (O22)"]
    return []


RATCHET_KEYS = ("tests", "line", "branch", "mutation")


def ratchet_drops(head: dict, base: dict) -> list[str]:
    """V3: a value that is lower on the PR than on main. A drop is never allowed."""
    out = [k for k in RATCHET_KEYS if k in base and head.get(k, -1) < base[k]]
    if head.get("tests", 0) == 0:
        out.append("zero tests")
    return out
