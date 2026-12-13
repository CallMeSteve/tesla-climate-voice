from tesla_climate_voice.core.climate import HEAT_INTENT, plan_commands


def test_spaces_around_intent_name() -> None:
    assert plan_commands(" HeatCarIntent ") == plan_commands(HEAT_INTENT)
