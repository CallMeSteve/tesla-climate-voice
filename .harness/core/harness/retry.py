"""Retry cap (AM2 L2 with KIT-OVERRIDES O24 item 2). The count is computed, never stored."""

from __future__ import annotations

import datetime as _dt

from .common import parse_time

PARK = _dt.timedelta(hours=24)


def red_run_times(runs: list[dict], repo: str, tid: int) -> list[_dt.datetime]:
    """Red = a completed CI run that is not success (a cancelled run counts as red), for a
    branch task/<tid>-*, from this repository (fork runs are ignored)."""
    out = []
    for r in runs:
        ref = r.get("head_branch") or ""
        if not ref.startswith(f"task/{tid}-"):
            continue
        if (r.get("head_repository") or {}).get("full_name") != repo:
            continue
        if r.get("status") != "completed" or r.get("conclusion") == "success":
            continue
        out.append(parse_time(r["created_at"]))
    return sorted(out)


def retry_state(red_times: list[_dt.datetime], now: _dt.datetime, cap: int,
                reset_at: _dt.datetime | None = None) -> str:
    """Return "ok", "parked" (cap hit, wait 24 h, then one automatic reset) or "abandoned"."""
    reds = [t for t in red_times if reset_at is None or t > reset_at]
    if len(reds) < cap:
        return "ok"
    t_cap = reds[cap - 1]
    if now < t_cap + PARK:
        return "parked"
    after = [t for t in reds if t > t_cap + PARK]
    return "abandoned" if len(after) >= cap else "ok"
