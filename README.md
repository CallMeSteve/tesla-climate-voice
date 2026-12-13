# tesla-climate-voice

An Alexa skill back end that turns three phrases into Tesla Fleet API climate commands for one car:

| Phrase | Intent | Commands |
| --- | --- | --- |
| "Alexa, start the Tesla climate" | `StartClimateIntent` | `wake_up`, `set_temps` 21 °C, `auto_conditioning_start` |
| "Alexa, heat up the car" | `HeatCarIntent` | `wake_up`, `set_temps` 28 °C, `auto_conditioning_start` |
| "Alexa, get the car cold" | `CoolCarIntent` | `wake_up`, `set_temps` 15 °C, `auto_conditioning_start` |

Synthetic data only. No deploy yet: the build proves the commands against a fake Tesla API.

## How changes merge

A coding agent writes all code. Machine checks judge each PR, and GitHub merges only PRs that the
merge gate passes (harness AM2 with kit v0.9). `.github/` and `.harness/core/` are the locked core.
Kill switches: repository variables `AUTO_MERGE` and `RULE_CHANGES`, and the `hold` label.
