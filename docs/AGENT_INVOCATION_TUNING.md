# Agent Invocation Tuning

This project uses tuned wrappers for Claude and Gemini to reduce silent hangs and improve reproducibility.

## Scripts

- `scripts/run_claude_task.sh`
- `scripts/run_gemini_task.sh`
- `scripts/run_agent_task.sh` (auto fallback)

All wrappers provide:
- hard per-attempt timeouts (`timeout`)
- retry/backoff for capacity/network failures
- no automatic retry when an attempt hits its timeout (see "Timeouts" below)
- optional full log capture (`--output`)
- fixed non-interactive mode with explicit flags

## Recommended Entry Point

Use the unified wrapper:

```bash
scripts/run_agent_task.sh --provider auto --profile default --prompt-file /tmp/task.txt
```

`auto` tries Claude first, then Gemini if Claude fails, except when Claude hit its
timeout: that exits 124 straight away so the caller can decide.

## Profiles

Limits are per attempt. A run that hits its timeout is killed, so a profile that is
too tight wastes the whole attempt; pick the profile for the task, not for the budget.

Retries below apply to capacity/network failures only.

| Profile | Claude effort | Claude timeout | Gemini timeout | Retries |
|---|---|---|---|---|
| `small` | low | 900 s | 600 s | 1 |
| `default` | medium | 1800 s | 1200 s | 1 |
| `deep` | high | 3600 s | 2400 s | 1 |

- `small`: quick, narrow tasks.
- `default`: balanced for normal implementation tasks.
- `deep`: more time and higher Claude effort for larger refactors.

Effort is the lever for how hard the model thinks: raise `--effort` for harder work
instead of adding "be extra careful" style wording to the prompt.

## Timeouts

When an attempt hits its `--timeout`, the wrapper stops and exits **124** with a
message on stderr. It does not retry on its own: retrying a timed-out run with the
same budget usually times out again. The calling agent or orchestrator decides
whether to retry, for example with a larger `--timeout` or a bigger profile.

To opt in to the old behaviour (retry timeouts like capacity failures), pass
`--retry-on-timeout` or set `RETRY_ON_TIMEOUT=1`. If those retries are used up, the
exit code is still 124.

In `--provider auto`, a Claude timeout is not followed by a Gemini run unless
`--retry-on-timeout` is set.

## Examples

Claude only:

```bash
scripts/run_agent_task.sh \
  --provider claude \
  --profile deep \
  --output-format text \
  --prompt "Summarize pending feature-gating work in 5 bullets."
```

Gemini only:

```bash
scripts/run_agent_task.sh \
  --provider gemini \
  --profile small \
  --output-format text \
  --prompt "Return exactly OK_GEMINI"
```

Auto with log:

```bash
scripts/run_agent_task.sh \
  --provider auto \
  --profile default \
  --prompt-file /tmp/task.txt \
  --output /tmp/agent-run.log
```

## Prompt Structure That Performs Better

For both providers, keep prompts scoped and bounded:

1. the goal, and why it matters (so the agent can make sensible judgment calls)
2. repository path and branch
3. exact file scope
4. behavior constraints
5. completion criteria: the test command(s) and what a pass looks like
6. explicit commit/no-commit instruction
7. the time limit the run actually has, and the expected return format

Avoid broad multi-goal prompts for a single run. Split large work into sequential slices.

## Harness design notes

Measured on agent harnesses (Dec 2026). When writing or editing prompts, skills and
agent definitions in this repo:

- A reviewer that checks every tool call costs about +89% with no gain. Verify the
  finished work once, against the completion criteria, not every step.
- Forcing delegation to a specialist subagent costs about +55%. Delegate when the work
  is genuinely parallel or isolated; otherwise one agent with general tools (shell,
  SQL) is enough.
- "Be extra careful" style boosters cost about +11%. Use the effort setting and clear
  completion criteria instead of emphasis (IMPORTANT / MUST / CRITICAL / ALWAYS).
- A token or time budget that is too tight resolves far fewer late tasks (41% vs 100%
  with enough room). State the real limits and leave headroom.
- What works: give the goal, the why and clear completion criteria; prefer general
  tools over narrow single-purpose ones; show real time and token limits.
- Safety rules (no push, no secrets, scoped writes) stay, stated plainly once.

Claude Code 2.1.x bundles `/claude-api harness-audit`; it runs a model, so it was not
used for this pass.

## Notes

- For local visibility and progress, wrappers default to `stream-json`.
- For human-friendly terminal output, pass `--output-format text`.
- If a task stalls repeatedly, switch to `small` profile and narrow scope.
