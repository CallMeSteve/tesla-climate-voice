#!/usr/bin/env bash
# verify-lockdown.sh: O17 and O20 rule 6. Reads the ruleset of the default branch. Changes nothing.
# Usage: GITHUB_REPOSITORY=owner/repo GITHUB_TOKEN=<read token> .harness/core/verify-lockdown.sh [--initial]
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
PYTHONPATH="$here" exec python3 -m harness.cli lockdown --trusted "$here/../.." "$@"
