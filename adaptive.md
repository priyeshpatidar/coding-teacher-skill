# Difficulty, mastery, revision and the scoreboard

## Bands (configurable default)
| Level | Band | Meaning |
|---|---|---|
| 1-2 | 1 Beginner | recognition, basic syntax, one-step tasks |
| 3-5 | 2 Easy | direct application, simple conditions and loops |
| 6-10 | 3 Intermediate | several concepts, common edge cases |
| 11-20 | 4 Advanced | complex logic, data structures, trade-offs |
| 21+ | 5 Expert | multi-stage problems, optimisation, subtle edge cases |

`progress.py next` applies the topic adjustment for you: at most one band up or down, from topic mastery (below 40 moves down, 80 or more moves up, once there are 2+ attempts) and the last three answers in the topic (all wrong moves down, all right moves up). One lucky or unlucky question cannot cause a jump. A learner can be advanced overall and still get beginner questions in a weak topic.

Selection order: explicit topic and mode first, then band, then prefer unseen questions, and avoid repeating the last five.

## Mastery (per topic, 0-100)
Weighted moving average: `new = old * (1 - alpha) + attempt_score * alpha`, alpha 0.2 (0.1 when the judgement is low-evidence, such as an AI-only call). Starts at 50 for a first-seen topic. Only genuinely evaluated answers move it; skips and infrastructure failures do not.

Labels: 0-39 Needs practice, 40-59 Developing, 60-79 Proficient, 80-100 Strong. Mastery is its own metric and never changes the level by itself.

## Revision
After each correct answer the topic's next review is 1, 3, 7, 14, then 30 days out. A failed recall resets the step and the topic is due immediately. Misconception tags are counted and surface in `progress.py revision`.

## Scoreboard (personal, never shared)
`progress.py scoreboard` returns: level, XP, progress to next level (x/2), attempts, correct, incorrect, accuracy, current and best correct streak, topic mastery and weak topics, recent history, mock-test history and best, time spent (only when durations were recorded), and revision items.

- `accuracy = correct / evaluated answers`. Skipped, unanswered, cancelled and infrastructure-failed attempts are excluded. With no evaluated answers it reads "Not enough data".
- Mock-test marks are never mixed into XP. Label every metric so the learner can tell them apart.
- Suggested layout: progress header (level, XP, next level), performance cards, topic mastery list, recent activity, revision queue, mock-test performance.

## Level and XP at a glance (for explaining, not calculating)
- Two correct answers in a row raise the level by 1; a wrong answer lowers it by 1 (never below 1) and resets the run. Skips and failures change nothing.
- XP per correct / incorrect answer, by the level held **before** the answer: 1-5 +10/-5, 6-10 +20/-10, 11-20 +40/-20, 21-30 +60/-30, 31+ +100/-50. XP never goes below 0.
