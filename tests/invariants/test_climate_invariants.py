"""Key invariants from PURPOSE.md, as property tests (rule Q3)."""

from hypothesis import given
from hypothesis import strategies as st

from tesla_climate_voice.core.climate import (
    ALLOWED_COMMANDS,
    COOL_INTENT,
    HEAT_INTENT,
    MAX_TEMP_C,
    MIN_TEMP_C,
    START_INTENT,
    clamp_temp,
    plan_commands,
)

KNOWN = st.sampled_from([START_INTENT, HEAT_INTENT, COOL_INTENT])
ANY_NAME = st.one_of(KNOWN, st.text(max_size=40))


def _temps(intent: str) -> dict[str, float]:
    return dict(plan_commands(intent)[1].params)


@given(ANY_NAME)
def test_only_allowed_commands(intent: str) -> None:
    """Invariant 1: only wake_up, set_temps, auto_conditioning_start."""
    assert {c.name for c in plan_commands(intent)} <= ALLOWED_COMMANDS


@given(KNOWN)
def test_wake_first_climate_last(intent: str) -> None:
    """Invariant 2: wake_up first, auto_conditioning_start last."""
    cmds = plan_commands(intent)
    assert cmds[0].name == "wake_up"
    assert cmds[-1].name == "auto_conditioning_start"


@given(KNOWN)
def test_temps_in_range_and_equal(intent: str) -> None:
    """Invariant 3: 15.0 to 28.0 C, driver equals passenger."""
    temps = _temps(intent)
    assert set(temps) == {"driver_temp", "passenger_temp"}
    assert temps["driver_temp"] == temps["passenger_temp"]
    assert MIN_TEMP_C <= temps["driver_temp"] <= MAX_TEMP_C


def test_heat_above_start_above_cool() -> None:
    """Invariant 4: heat > start > cool."""
    heat = _temps(HEAT_INTENT)["driver_temp"]
    start = _temps(START_INTENT)["driver_temp"]
    cool = _temps(COOL_INTENT)["driver_temp"]
    assert heat > start > cool


@given(st.text(max_size=40).filter(lambda s: s not in {START_INTENT, HEAT_INTENT, COOL_INTENT}))
def test_unknown_intent_sends_nothing(intent: str) -> None:
    """Invariant 5 (first part): an unknown intent sends zero commands."""
    assert plan_commands(intent) == ()


@given(st.floats(allow_nan=False, allow_infinity=False, min_value=-1e6, max_value=1e6))
def test_clamp_always_in_range(value: float) -> None:
    assert MIN_TEMP_C <= clamp_temp(value) <= MAX_TEMP_C
