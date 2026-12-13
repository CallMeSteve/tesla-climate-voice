from tesla_climate_voice.core.climate import (
    COOL_INTENT,
    HEAT_INTENT,
    START_INTENT,
    Command,
    clamp_temp,
    plan_commands,
)


def test_start_plan_is_exact() -> None:
    assert plan_commands(START_INTENT) == (
        Command("wake_up"),
        Command("set_temps", (("driver_temp", 21.0), ("passenger_temp", 21.0))),
        Command("auto_conditioning_start"),
    )


def test_heat_and_cool_targets() -> None:
    assert plan_commands(HEAT_INTENT)[1].params == (("driver_temp", 28.0), ("passenger_temp", 28.0))
    assert plan_commands(COOL_INTENT)[1].params == (("driver_temp", 15.0), ("passenger_temp", 15.0))


def test_unknown_intent_has_no_commands() -> None:
    assert plan_commands("UnlockDoorsIntent") == ()


def test_clamp_edges() -> None:
    assert clamp_temp(14.9) == 15.0
    assert clamp_temp(28.1) == 28.0
    assert clamp_temp(20.0) == 20.0
    assert clamp_temp(15.0) == 15.0
    assert clamp_temp(28.0) == 28.0
