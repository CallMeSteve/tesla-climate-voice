"""Change a climate intent into the ordered list of Tesla Fleet API commands."""

from dataclasses import dataclass

MIN_TEMP_C = 15.0
MAX_TEMP_C = 28.0

START_INTENT = "StartClimateIntent"
HEAT_INTENT = "HeatCarIntent"
COOL_INTENT = "CoolCarIntent"

TARGET_TEMP_C: dict[str, float] = {
    START_INTENT: 21.0,
    HEAT_INTENT: MAX_TEMP_C,
    COOL_INTENT: MIN_TEMP_C,
}

ALLOWED_COMMANDS = frozenset({"wake_up", "set_temps", "auto_conditioning_start"})


@dataclass(frozen=True)
class Command:
    """One Fleet API command with its parameters."""

    name: str
    params: tuple[tuple[str, float], ...] = ()


def clamp_temp(value: float) -> float:
    """Keep a temperature in the range that the car accepts."""
    return min(MAX_TEMP_C, max(MIN_TEMP_C, value))


def plan_commands(intent_name: str) -> tuple[Command, ...]:
    """Return the commands for one intent. An unknown intent gives no command."""
    target = TARGET_TEMP_C.get(intent_name.strip())
    if target is None:
        return ()
    temp = clamp_temp(target)
    return (
        Command("wake_up"),
        Command("set_temps", (("driver_temp", temp), ("passenger_temp", temp))),
        Command("auto_conditioning_start"),
    )
