# Adaptive Coding Teacher

A Claude plugin that teaches programming in C++, Python, Java and JavaScript. It adapts question difficulty to how you actually perform, gives hints before answers, runs your code for real, and keeps a personal scoreboard of level, XP, mastery and revision.

Built from the *Adaptive Coding Teacher: Implementation Specification*.

## What you get

- **Eight practice modes:** MCQ, Live Coding, Technical Interview, Concept Practice, Debugging, Output Prediction, Mock Test, Revision.
- **Exact progression rules** (spec section 11, "Option A"): you start at Level 1; two correct answers in a row raise your level by 1; a wrong answer lowers it by 1 (never below 1) and resets the run. Skips, cancellations and tool failures never count against you.
- **XP by tier** (spec section 12), paid at the level you held *before* the answer, never below 0, with an immutable ledger.
- **Hint ladder:** conceptual clue, directional hint, step-by-step, partial code, and only on request the full solution.
- **Honest code execution:** real runs with labels like `executed_passed`, `compile_error`, `time_limit_exceeded`, `evaluation_unavailable`. If code did not run, it says so.
- **Separate metrics:** level, XP, marks, topic mastery and mock-test score never mix.
- **Question bank** of 12 reviewed questions (every reference solution is executed in the test suite), plus a validator so new questions are checked before you see them.
- **Persistent progress** in a JSON file with atomic writes, a rolling backup, duplicate-submission protection, and validated export/import.

## Use it

Slash commands (Claude Code shows them with the plugin prefix):

| Command | Does |
|---|---|
| `/adaptive-coding-teacher:practice [mode] [language] [topic]` | start a session |
| `/adaptive-coding-teacher:scoreboard` | your level, XP, accuracy, mastery |
| `/adaptive-coding-teacher:revision` | work through due and weak topics |
| `/adaptive-coding-teacher:mock-test [language] [topic] [questions] [minutes]` | timed or untimed mock test |

You can also just talk: "teach me recursion in Python", "quiz me on arrays", "what's my level?".

## Install

**Claude Code, try it out:** `claude --plugin-dir ./adaptive-coding-teacher`, then `/reload-plugins` after edits. Check the structure with `claude plugin validate ./adaptive-coding-teacher`.

**claude.ai or Cowork:** zip the `adaptive-coding-teacher` folder, then in your plugins choose Add > Upload plugin and select the zip. Turn on code execution so Claude can run the scripts.

## Where your progress lives

`~/.adaptive-coding-teacher/progress.json` (set `ACT_HOME` to move it). On a hosted chat whose files disappear between sessions, ask Claude to export your progress at the end (`progress.py export --out progress.json`) and import it next time. Imports show a preview first, recompute your totals from the attempt log instead of trusting the file, and keep a backup.

## Requirements

- Python 3.8+ for the scripts (standard library only).
- To run your code: `python3`, `node`, `g++`, and `java` (JDK 11+; `javac` is optional because single-file Java runs without it). A missing toolchain only disables that language and is reported as `evaluation_unavailable`, never as a wrong answer.

## Layout

```
adaptive-coding-teacher/
├── .claude-plugin/plugin.json
├── skills/
│   ├── coding-teacher/        the tutor (SKILL.md, references/, scripts/, assets/question-bank/)
│   ├── practice/  scoreboard/  revision/  mock-test/    slash commands
└── tests/                     48 tests: python3 -m unittest discover -s tests
```

## How the spec maps to this plugin

This is a plugin that runs inside Claude, not a standalone web app, so some parts of the spec are adapted:

| Spec | In this plugin |
|---|---|
| Server-authoritative level, XP, mastery | `progress.py` is the only thing that changes them; Claude reads its JSON |
| PostgreSQL, 17 endpoints, auth | one JSON progress file; the scripts' commands play the role of the endpoints; single learner per machine |
| Idempotent transactional submissions | idempotency key + file lock + atomic write; duplicates return the saved result |
| Isolated execution service | best-effort local sandbox (limits, throwaway directory, network cut when the host allows, reported honestly). Not a container or microVM boundary |
| Question bank + AI generation + validation | seed bank, `bank.py validate/selftest/add`, generated questions must run before use |
| Provider adapter, circuit breakers, observability | not applicable: Claude is the model |
| Frontend, editor, timer UI | chat; the timer is enforced when answers are recorded |
| Hidden tests and answer keys "server-side" | withheld from learner-facing output; tool calls in a chat may still be visible |

## Decisions the spec left open (change them if you disagree)

- A coding answer is `correct` for progression only when **all** required tests pass; partial results get partial marks but count as `incorrect` for level and XP.
- Interview and concept answers are `correct` at 70% of marks or more with no key misconception.
- A compile error in the learner's own code is `incorrect`; a missing compiler is `infrastructure_failure`.
- Mock-test questions update topic mastery but never level or XP (the spec's recommended default).
- New topics start at mastery 50; failed recalls are due for review immediately.
- XP ledger records the applied change (0 when the floor absorbs a penalty) and the nominal one.

## License

No license is set yet. Add a `LICENSE` file (and a `license` field in `plugin.json`) before you publish or share it.
