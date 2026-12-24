---
name: practice
description: Start an adaptive coding practice session in a chosen mode, language and topic.
argument-hint: "[mode] [language] [topic]  e.g. coding python arrays"
disable-model-invocation: true
---

Start a practice session with the `coding-teacher` skill. Load that skill and follow its session flow exactly.

The learner typed: `$ARGUMENTS`

Read it loosely. Modes: `mcq`, `coding` (live coding), `interview`, `concept`, `debugging`, `output` (output prediction), `mock`, `revision`. Languages: `cpp`, `python`, `java`, `javascript`. Anything else is a topic slug such as `arrays` or `loops`.

If something is missing, ask for it in one short question (or, for the topic, let `progress.py next` recommend one). If nothing was typed, greet the learner briefly, show their current level and XP, and ask which mode they want.
