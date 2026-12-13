from tesla_climate_voice.core.intents import CLIMATE_INTENTS


def test_three_intents() -> None:
    assert CLIMATE_INTENTS == ("StartClimateIntent", "HeatCarIntent", "CoolCarIntent")
