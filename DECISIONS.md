# DECISIONS

One line for each decision. A new line is a loosen change (M3).

- 2026-12-13: The ledger branch `harness-ledger` is a fact record only. No control reads it: the daily limit, the weekly loosen limit and the retry cap read GitHub API facts (merged PRs, check runs, workflow runs), because the Agent App can push to any branch except `main`.
