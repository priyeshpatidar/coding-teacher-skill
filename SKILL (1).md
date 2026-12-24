---
name: revision
description: Revise weak or due topics using the spaced-repetition queue.
disable-model-invocation: true
---

Run a Revision Mode session with the `coding-teacher` skill. Start with `scripts/progress.py revision` to get the queue (due reviews, weak topics, missed questions, top misconceptions).

If the queue is empty, say so and offer a normal practice session instead. Otherwise work from the most overdue item, prefer questions the learner has not seen, and follow the revision rules in the skill's `references/modes.md`. Briefly explain why each topic is being revisited.
