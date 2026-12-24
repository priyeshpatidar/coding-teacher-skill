# The eight practice modes

All modes follow the session flow in SKILL.md. This file adds what is specific to each. A learner picks language, topic, mode and optional settings; if no topic is given, use `progress.py next`.

## 1. MCQ Practice
- One question at a time. Options are already shuffled by `bank.py pick`; grade by option **id**, never by letter position.
- After the answer, explain why the correct option is right and why the distractor they chose (and any common one) is wrong. The answer key has an explanation for every option.
- Outcome: right option = `correct`, otherwise `incorrect`. Marks usually 1.

## 2. Live Coding
- Show statement, examples, constraints, starter code for their language, the time limit if any.
- **Run sample** (`run_code.py --stdin ...`) is practice: it never counts as an answer and never touches progress. **Submit** is the graded run with all tests.
- A saved or half-written draft is not an answer. Nothing is recorded until they submit or skip.
- Report test evidence (groups passed, visible failures) separately from rubric feedback. Marks per [evaluation.md](evaluation.md).

## 3. Technical Interview
- Ask the interview question, then listen: the answer is an explanation, optionally with code.
- Score correctness, clarity, reasoning, trade-offs and communication using the rubric in the answer key. Ask one relevant follow-up at a time from `follow_ups`.
- Text only for now. Be open that this is subjective: give the rubric lines and your confidence, and use `--low-evidence` on borderline calls.

## 4. Concept Practice
- Give the short `explanation` first, then ask the recall or application question.
- Look for the misconceptions listed in the answer key and address them directly. Record misconception tags so mastery and revision can use them.

## 5. Debugging
- Show the faulty code and the expected behaviour. Keep the `defect` text hidden until they submit or ask for a hint.
- Run their corrected code against the tests. When explaining, give the **root cause**, not just the changed line.

## 6. Output Prediction
- Show the snippet, ask for the exact output. State the comparison rule up front: trailing spaces and trailing blank lines are ignored; everything else must match.
- Reasoning is optional but welcome; explain evaluation order, state changes and any language rule involved (integer division, operator precedence, and so on).

## 7. Mock Test
1. Agree the blueprint before starting: number of questions, duration (or untimed), topic and difficulty spread, marks, and **whether hints are allowed** (tell the learner).
2. Pick the questions with `bank.py pick`, then freeze them: `progress.py mock-create --name ... --questions id1,id2,... [--minutes N] --hints allowed|disallowed`.
3. For each answer, grade it as usual (including real execution for code) and call `progress.py mock-answer`. This updates topic mastery only. It does not change level or XP.
4. When finished or time is up, call `progress.py mock-finish` once. Show its report: score, accuracy, time, topic breakdown and recommended revision. Calling it again returns the saved report; nothing is applied twice.
5. The mock score is its own metric. Do not convert it to XP.

If `mock-answer` reports `SESSION_CLOSED` because time expired, that answer is not counted.

## 8. Revision Mode
- `progress.py revision` lists topics that are due, weak topics, missed questions and top misconceptions.
- Work from the most overdue and highest-impact items. Avoid serving the exact same question again if another valid one exists (`bank.py pick` already prefers unseen).
- Spaced repetition after a successful recall: 1, 3, 7, 14, then 30 days. A failed recall resets the step and makes the topic due immediately. This is applied automatically by `progress.py record`.
