# Evaluating answers and managing questions

## Execution evidence
Run code only with `run_code.py`. Statuses and what they mean:

| status | meaning | progression |
|---|---|---|
| `executed_passed` | ran, and every test passed | `correct` (when all required tests pass) |
| `executed_failed` | ran, some tests gave the wrong output | `incorrect` |
| `compile_error` | the learner's source did not compile | `incorrect`, but credit syntax-independent logic if assessable |
| `runtime_error` | crashed while running | `incorrect` |
| `time_limit_exceeded`, `memory_limit_exceeded` | hit a limit | `incorrect`, discuss efficiency |
| `static_review_only` | you read it but nothing ran (you set this label yourself) | do not treat as execution evidence |
| `evaluation_unavailable` | toolchain or runner problem | `infrastructure_failure`: no level, XP or counter change; offer retry |

A single sample run with no tests returning `executed_passed` only means it ran without crashing. Keep **execution evidence** (test results) clearly apart from **code review** (your reading of quality and edge cases).

## 5-mark rubric (default)
| Criterion | Marks | Assessed |
|---|---:|---|
| Logic and requirements | 2 | correct algorithm and required behaviour |
| Syntax and implementation | 1 | valid code in the chosen language |
| Edge cases and robustness | 1 | boundaries, empty or invalid input where relevant |
| Code quality | 1 | readability, naming, structure |

Scoring policy (state it to the learner):
- **Logic**: proportional to the test groups that pass when the task is auto-graded; justify with the evidence. Do not double-penalise one defect across unrelated criteria.
- **Syntax**: 1 mark if it compiles or parses. A compile failure does not automatically mean zero everywhere: if the written logic is assessable, give logic credit and explain.
- **Edge cases**: from the explicit edge-case test group, or a documented review if none.
- **Quality**: one consistent rubric, not taste.
- Marks stay separate from XP and level. `correct` for progression needs **all required tests passing**; partial marks still show their value in the feedback.

## Comparison rules for output
Default `lines`: line endings normalised, trailing spaces per line and trailing blank lines ignored, everything else exact. `tokens` ignores all whitespace differences, `exact` ignores nothing. State the rule for output-prediction questions.

## Question schema (what `bank.py validate` checks)
```json
{ "id": "q-topic-slug", "mode": "live_coding", "language": null, "topic": "arrays",
  "subtopics": ["traversal"], "difficulty": 2, "title": "...", "statement": "...",
  "constraints": [], "input_format": "", "output_format": "",
  "examples": [{"input": "5\n2 8 1 4 6", "output": "8", "explanation": "..."}],
  "starter_code": {"python": "..."}, "time_limit_seconds": 900, "marks_total": 5,
  "tags": [], "version": 1,
  "tests": [{"name": "t1", "input": "...", "expected": "...", "group": "basic", "hidden": false}],
  "reference_solutions": {"python": "..."}, "answer_key": {"rubric_notes": "..."} }
```
`language: null` means any language (tests use stdin/stdout). MCQ adds `options` and `answer_key.correct_option_id` plus an explanation per option. Output prediction adds `code` and `answer_key.expected_output`. Interview and concept questions need `answer_key.key_points` (and ideally `follow_ups`, `misconceptions`, `rubric`).

## Generating a new question
Only to fill a gap, a variant, or personalise practice. Specify: language and mode, topic and prerequisites, target band, the learning objective, expected time and marks, exact input and output format, required edge cases, whether starter code is needed, and "no ambiguity, no duplicate of an existing question".

Then **validate before the learner sees it**:
1. Write it to a JSON file and run `bank.py add --file q.json`. It checks required fields and enums, that examples match tests, that there are 3+ tests with at least one hidden, and that coding and output-prediction questions **actually run**: reference solutions must pass all tests and a debugging question's buggy code must fail.
2. If `add` rejects it, fix or discard it. Never trust hidden tests you wrote without this check.
3. Reject anything impossible, ambiguous, unsafe or malformed, or too similar to an existing question.
4. Keep answer keys and hidden tests out of what the learner reads.

## Progress files
- `progress.py export --out file.json` / `import file.json`: import validates a versioned schema, **recomputes** level, XP and streaks from the attempt log (totals in the file are not trusted), shows a preview, and applies only with `--confirm` after backing up the current file.
- `progress.py verify` recomputes everything from the attempt log and reports any mismatch without changing anything.
