---
name: scoreboard
description: Show the learner's personal scoreboard: level, XP, accuracy, streaks, topic mastery and recent activity.
disable-model-invocation: true
---

Show the learner's personal scoreboard using the `coding-teacher` skill's `scripts/progress.py scoreboard` (run `init` first if there is no progress file yet).

Present the numbers exactly as returned, with each metric labelled so level, XP, accuracy, mastery and mock-test scores are never confused. Suggested layout: progress header (level, XP, progress to next level), performance cards (answered, correct, accuracy, best streak), topic mastery with labels, weak topics, recent activity, mock-test history, and how many revision items are due.

If accuracy says "Not enough data", say that rather than showing 0%. End by suggesting one sensible next step (a weak topic, or a due revision).
