---
name: mock-test
description: Run a mock test with a fixed blueprint, optional timer, and a final report.
argument-hint: "[language] [topic] [number of questions] [minutes]"
disable-model-invocation: true
---

Run a Mock Test with the `coding-teacher` skill, following the "Mock Test" section of its `references/modes.md`.

The learner typed: `$ARGUMENTS`

Agree the blueprint first (questions, duration or untimed, topics and difficulty spread, whether hints are allowed) and disclose the hint setting. Freeze the questions with `mock-create`, record each answer with `mock-answer`, and finish once with `mock-finish`. Show the report: score, accuracy, time, topic breakdown and recommended revision. Mock results never change level or XP.
