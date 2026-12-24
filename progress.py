#!/usr/bin/env python3
"""Authoritative progress engine for the Adaptive Coding Teacher.

Every number the learner sees (level, XP, accuracy, mastery, revision dates)
comes from this script, never from the model's head. It keeps one JSON file
(default ~/.adaptive-coding-teacher/progress.json, override with $ACT_HOME).

Rules implemented exactly as specified:
  * Level (Option A): start at 1; two consecutive eligible correct answers = +1
    level and counter reset; an eligible incorrect answer = -1 level (min 1)
    and counter reset. Skips, unanswered, cancelled, infrastructure failures
    and invalid state change neither level, counter, XP nor mastery.
  * XP: tier chosen from the level BEFORE the answer; floor 0; immutable ledger.
  * Idempotent submissions: the same --key never applies progression twice.
  * Never silently overwrites: a corrupt file is refused, writes are atomic,
    one rolling .bak is kept, imports preview first and back up before applying.

All commands print JSON. Errors print {"error": {...}} and exit 1.
Python 3.8+, standard library only.
"""
import argparse
import contextlib
import datetime as dt
import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path

try:
    import fcntl  # POSIX file locking
except ImportError:  # pragma: no cover (Windows)
    fcntl = None

SCHEMA_VERSION = 1
MODES = ["mcq", "live_coding", "technical_interview", "concept_practice",
         "debugging", "output_prediction", "mock_test", "revision"]
LANGS = ["cpp", "python", "java", "javascript"]
ELIGIBLE = {"correct", "incorrect"}
NO_EFFECT = {"skipped", "unanswered", "cancelled", "infrastructure_failure", "invalid_state"}
OUTCOMES = sorted(ELIGIBLE | NO_EFFECT)
EXEC_STATUSES = ["executed_passed", "executed_failed", "compile_error", "runtime_error",
                 "time_limit_exceeded", "memory_limit_exceeded", "static_review_only",
                 "evaluation_unavailable", "not_applicable"]

# (highest level in tier or None, XP for correct, XP for incorrect)
XP_TIERS = [(5, 10, -5), (10, 20, -10), (20, 40, -20), (30, 60, -30), (None, 100, -50)]
# (highest level in band or None, difficulty band) - configurable default
BAND_MAP = [(2, 1), (5, 2), (10, 3), (20, 4), (None, 5)]
REVIEW_DAYS = [1, 3, 7, 14, 30]
ALPHA, ALPHA_LOW_EVIDENCE, INITIAL_MASTERY = 0.2, 0.1, 50.0
HINT_STAGES = {1: "conceptual clue", 2: "directional hint", 3: "step-by-step guidance",
               4: "partial implementation", 5: "full solution"}
TOPIC_ORDER = [
    ("variables-and-types", []), ("input-output", ["variables-and-types"]),
    ("conditionals", ["variables-and-types"]), ("loops", ["conditionals"]),
    ("functions", ["loops"]), ("arrays", ["loops"]), ("strings", ["arrays"]),
    ("recursion", ["functions"]), ("sorting-and-searching", ["arrays", "functions"]),
    ("object-oriented-programming", ["functions"]), ("stacks-and-queues", ["arrays"]),
    ("linked-lists", ["object-oriented-programming"]), ("hash-maps", ["arrays"]),
    ("trees", ["recursion", "linked-lists"]), ("complexity-analysis", ["sorting-and-searching"]),
    ("dynamic-programming", ["recursion", "hash-maps"]), ("graphs", ["trees", "stacks-and-queues"]),
]
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,98}$")


class ActError(Exception):
    def __init__(self, code, message, retryable=False):
        super().__init__(message)
        self.code, self.message, self.retryable = code, message, retryable


# ----------------------------------------------------------------- pure rules
def apply_level(level, counter, outcome):
    """Option A. Returns (new_level, new_counter)."""
    if outcome == "correct":
        counter += 1
        if counter >= 2:
            return level + 1, 0
        return level, counter
    if outcome == "incorrect":
        return max(1, level - 1), 0
    return level, counter  # no-effect outcomes


def xp_delta(level_before, outcome):
    """Nominal XP change, tier chosen from the level BEFORE the answer."""
    if outcome not in ELIGIBLE:
        return 0
    for cap, up, down in XP_TIERS:
        if cap is None or level_before <= cap:
            return up if outcome == "correct" else down
    return 0


def apply_xp(xp, delta):
    return max(0, xp + delta)


def band_for_level(level):
    for cap, band in BAND_MAP:
        if cap is None or level <= cap:
            return band
    return 5


def mastery_label(score):
    if score < 40:
        return "Needs practice"
    if score < 60:
        return "Developing"
    if score < 80:
        return "Proficient"
    return "Strong"


def mastery_update(old, score, low_evidence=False):
    alpha = ALPHA_LOW_EVIDENCE if low_evidence else ALPHA
    return round(old * (1 - alpha) + score * alpha, 2)


# -------------------------------------------------------------------- storage
def home():
    return Path(os.environ.get("ACT_HOME") or (Path.home() / ".adaptive-coding-teacher"))


def db_path():
    return home() / "progress.json"


def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_ts(ts):
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))


def fmt_ts(d):
    return d.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def new_state():
    t = now_iso()
    return {"schema_version": SCHEMA_VERSION,
            "profile": {"level": 1, "xp": 0, "consecutive_correct": 0, "current_streak": 0,
                        "best_streak": 0, "preferred_language": None, "created_at": t, "updated_at": t},
            "attempts": [], "xp_ledger": [], "topic_mastery": {}, "hints": [], "mock_tests": {}}


@contextlib.contextmanager
def locked():
    home().mkdir(parents=True, exist_ok=True)
    handle = open(home() / ".lock", "a")
    try:
        if fcntl:
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        if fcntl:
            fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


def load_state():
    path = db_path()
    if not path.exists():
        return new_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ActError("PROGRESS_CORRUPT",
                       f"{path} is not valid JSON ({exc}). Nothing was changed. Restore "
                       f"{path.name}.bak or an export, or move the file aside deliberately.")
    if not isinstance(data, dict) or data.get("schema_version", 0) > SCHEMA_VERSION:
        raise ActError("PROGRESS_VERSION", "Progress file is from a newer, unsupported version.")
    for key in ("profile", "attempts", "xp_ledger", "topic_mastery", "hints", "mock_tests"):
        if key not in data:
            raise ActError("PROGRESS_CORRUPT", f"Progress file is missing '{key}'. Nothing was changed.")
    return data


def save_state(state):
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    if path.exists():
        shutil.copy2(path, path.with_suffix(".json.bak"))
    os.replace(tmp, path)


# ---------------------------------------------------------- applying attempts
def _topic_entry(state, topic):
    return state["topic_mastery"].setdefault(topic, {
        "mastery_score": INITIAL_MASTERY, "attempt_count": 0, "last_attempt_at": None,
        "last_correct_at": None, "next_review_at": None, "review_step": -1, "misconceptions": {}})


def apply_attempt(state, att):
    """Apply one attempt to state in place. Used for live recording AND replay,
    so stored totals can always be re-derived from the attempt log."""
    p = state["profile"]
    practice = att.get("context", "practice") == "practice"
    outcome = att["outcome"]
    att["level_before"], att["xp_before"] = p["level"], p["xp"]
    applied = 0
    if outcome in ELIGIBLE and practice:
        nominal = xp_delta(att["level_before"], outcome)  # tier uses level BEFORE this answer
        p["level"], p["consecutive_correct"] = apply_level(p["level"], p["consecutive_correct"], outcome)
        new_xp = apply_xp(att["xp_before"], nominal)
        applied = new_xp - att["xp_before"]
        p["xp"] = new_xp
        if outcome == "correct":
            p["current_streak"] += 1
            p["best_streak"] = max(p["best_streak"], p["current_streak"])
        else:
            p["current_streak"] = 0
        state["xp_ledger"].append({"id": "xp-" + att["id"], "attempt_id": att["id"], "delta": applied,
                                   "nominal_delta": nominal, "balance_after": new_xp,
                                   "reason": outcome, "created_at": att["created_at"]})
    if outcome in ELIGIBLE:  # mastery also learns from mock questions
        t = _topic_entry(state, att["topic"])
        t["mastery_score"] = mastery_update(t["mastery_score"], att["score"], att.get("low_evidence", False))
        t["attempt_count"] += 1
        t["last_attempt_at"] = att["created_at"]
        when = parse_ts(att["created_at"])
        if outcome == "correct":
            t["last_correct_at"] = att["created_at"]
            t["review_step"] = min(t["review_step"] + 1, len(REVIEW_DAYS) - 1)
            t["next_review_at"] = fmt_ts(when + dt.timedelta(days=REVIEW_DAYS[t["review_step"]]))
        else:
            t["review_step"] = -1
            t["next_review_at"] = att["created_at"]  # failed recall: due immediately
        for tag in att.get("misconceptions", []):
            t["misconceptions"][tag] = t["misconceptions"].get(tag, 0) + 1
    att["level_after"] = p["level"]
    att["xp_delta"] = applied
    att["xp_after"] = p["xp"]
    att["consecutive_correct_after"] = p["consecutive_correct"]
    p["updated_at"] = att["created_at"]
    state["attempts"].append(att)
    return att


def replay(attempts):
    """Rebuild every derived number from the raw attempt log."""
    state = new_state()
    if attempts:
        state["profile"]["created_at"] = attempts[0]["created_at"]
    for raw in sorted(attempts, key=lambda a: a["created_at"]):
        att = {k: v for k, v in raw.items()
               if k not in ("level_before", "level_after", "xp_before", "xp_after",
                            "xp_delta", "consecutive_correct_after")}
        apply_attempt(state, att)
    return state


def recent_eligible(state, topic=None, n=3):
    rows = [a for a in state["attempts"] if a["outcome"] in ELIGIBLE
            and a.get("context", "practice") == "practice" and (topic is None or a["topic"] == topic)]
    return rows[-n:]


# ------------------------------------------------------------ recommendations
def recommend_topic(state):
    mastery = state["topic_mastery"]
    order = [t for t, _ in TOPIC_ORDER]
    weak = [t for t in order if t in mastery and mastery[t]["attempt_count"] >= 1
            and mastery[t]["mastery_score"] < 60]
    if weak:
        return {"topic": weak[0], "reason": f"weakest early topic (mastery {mastery[weak[0]]['mastery_score']}, "
                                            f"{mastery_label(mastery[weak[0]]['mastery_score'])})"}
    for topic, prereqs in TOPIC_ORDER:
        if topic not in mastery and all(mastery.get(p, {}).get("mastery_score", 0) >= 60 for p in prereqs):
            return {"topic": topic, "reason": "next unseen topic whose prerequisites are proficient"}
    if mastery:
        low = min(mastery, key=lambda t: mastery[t]["mastery_score"])
        return {"topic": low, "reason": "lowest mastery among attempted topics"}
    return {"topic": TOPIC_ORDER[0][0], "reason": "starting point"}


def next_difficulty(state, topic):
    base = band_for_level(state["profile"]["level"])
    adj, reasons = 0, []
    t = state["topic_mastery"].get(topic)
    if t and t["attempt_count"] >= 2:
        if t["mastery_score"] < 40:
            adj -= 1
            reasons.append(f"mastery {t['mastery_score']} in {topic} is 'Needs practice'")
        elif t["mastery_score"] >= 80:
            adj += 1
            reasons.append(f"mastery {t['mastery_score']} in {topic} is 'Strong'")
    last = recent_eligible(state, topic, 3)
    if len(last) == 3:
        if all(a["outcome"] == "incorrect" for a in last):
            adj -= 1
            reasons.append("last 3 answers in this topic were incorrect")
        elif all(a["outcome"] == "correct" for a in last):
            adj += 1
            reasons.append("last 3 answers in this topic were correct")
    adj = max(-1, min(1, adj))  # never move more than one band
    band = max(1, min(5, base + adj))
    return {"topic": topic, "band": band, "base_band": base, "adjustment": adj,
            "reason": "; ".join(reasons) or f"level {state['profile']['level']} maps to band {base}"}


def revision_queue(state, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    queue, seen = [], set()
    due = [(t, d) for t, d in state["topic_mastery"].items()
           if d["next_review_at"] and parse_ts(d["next_review_at"]) <= now]
    for topic, d in sorted(due, key=lambda x: x[1]["next_review_at"]):
        overdue = (now - parse_ts(d["next_review_at"])).total_seconds() / 86400
        queue.append({"topic": topic, "why": "review due", "overdue_days": round(overdue, 1),
                      "mastery": d["mastery_score"], "label": mastery_label(d["mastery_score"])})
        seen.add(topic)
    for topic, d in sorted(state["topic_mastery"].items(), key=lambda x: x[1]["mastery_score"]):
        if topic not in seen and d["attempt_count"] >= 1 and d["mastery_score"] < 60:
            queue.append({"topic": topic, "why": "weak topic", "overdue_days": 0,
                          "mastery": d["mastery_score"], "label": mastery_label(d["mastery_score"])})
    latest = {}
    for a in state["attempts"]:
        if a["outcome"] in ELIGIBLE and a.get("context", "practice") == "practice":
            latest[a["question_id"]] = a["outcome"]
    missed = [q for q, o in reversed(list(latest.items())) if o == "incorrect"][:10]
    tags = {}
    for d in state["topic_mastery"].values():
        for k, v in d["misconceptions"].items():
            tags[k] = tags.get(k, 0) + v
    return {"queue": queue, "missed_question_ids": missed,
            "top_misconceptions": sorted(tags, key=tags.get, reverse=True)[:5]}


def scoreboard(state):
    p, att = state["profile"], state["attempts"]
    practice = [a for a in att if a.get("context", "practice") == "practice"]
    elig = [a for a in practice if a["outcome"] in ELIGIBLE]
    correct = sum(1 for a in elig if a["outcome"] == "correct")
    durations = [a["duration_seconds"] for a in att if a.get("duration_seconds")]
    mocks = [m for m in state["mock_tests"].values() if m["status"] == "finalised"]
    topics = {t: {"mastery": d["mastery_score"], "label": mastery_label(d["mastery_score"]),
                  "attempts": d["attempt_count"], "next_review_at": d["next_review_at"]}
              for t, d in state["topic_mastery"].items()}
    return {
        "level": p["level"], "xp": p["xp"],
        "progress_to_next_level": f"{p['consecutive_correct']}/2 consecutive correct",
        "consecutive_correct": p["consecutive_correct"],
        "total_attempted": len(practice), "answered": len(elig), "correct": correct,
        "incorrect": len(elig) - correct,
        "no_effect_attempts": len(practice) - len(elig),
        "accuracy_percent": round(correct / len(elig) * 100, 1) if elig else None,
        "accuracy_note": None if elig else "Not enough data",
        "current_streak": p["current_streak"], "best_streak": p["best_streak"],
        "topic_mastery": topics,
        "weak_topics": [t for t, d in topics.items() if d["mastery"] < 60 and d["attempts"] >= 2],
        "recent": [{"at": a["created_at"], "mode": a["mode"], "topic": a["topic"],
                    "outcome": a["outcome"], "marks": f"{a.get('marks_awarded')}/{a.get('marks_total')}"
                    if a.get("marks_total") else None, "xp_delta": a["xp_delta"]} for a in practice[-10:]],
        "mock_tests": [{"name": m["name"], "score": m["report"]["score"], "total": m["report"]["total"],
                        "percent": m["report"]["percent"], "finalised_at": m["finalised_at"]} for m in mocks],
        "best_mock_percent": max((m["report"]["percent"] for m in mocks), default=None),
        "time_spent_seconds": sum(durations) if durations else None,
        "time_note": "only counts attempts where a duration was recorded",
        "revision_items": len(revision_queue(state)["queue"]),
        "levels_note": "level, XP, marks, mastery and mock scores are separate metrics",
    }


# ------------------------------------------------------------------- commands
def _check(cond, code, msg):
    if not cond:
        raise ActError(code, msg)


def cmd_record(a):
    _check(a.outcome in OUTCOMES, "VALIDATION_ERROR", f"outcome must be one of {OUTCOMES}")
    _check(a.mode in MODES and a.mode != "mock_test", "VALIDATION_ERROR",
           "mode must be one of " + ", ".join(m for m in MODES if m != "mock_test"))
    _check(a.language in LANGS + ["none"], "VALIDATION_ERROR", f"language must be one of {LANGS} or none")
    _check(SLUG.match(a.topic or ""), "VALIDATION_ERROR", "topic must be a lowercase slug like 'arrays'")
    _check(1 <= a.difficulty <= 5, "VALIDATION_ERROR", "difficulty must be 1-5")
    _check(a.key and len(a.key) <= 128, "VALIDATION_ERROR", "--key (idempotency key) is required")
    _check(a.execution_status in EXEC_STATUSES, "VALIDATION_ERROR", f"execution-status must be in {EXEC_STATUSES}")
    if a.marks_total is not None:
        _check(a.marks_total > 0 and a.marks_awarded is not None and 0 <= a.marks_awarded <= a.marks_total,
               "VALIDATION_ERROR", "marks-awarded must be between 0 and marks-total")
    with locked():
        state = load_state()
        for old in state["attempts"]:
            if old.get("idempotency_key") == a.key:
                return _summary(state, old, duplicate=True)
        if a.score is not None:
            score = a.score
        elif a.outcome == "correct":
            score = 100.0
        elif a.marks_total:
            score = round(a.marks_awarded / a.marks_total * 100, 2)
        else:
            score = 0.0
        _check(0 <= score <= 100, "VALIDATION_ERROR", "score must be 0-100")
        hints_used = sum(1 for h in state["hints"] if h["question_id"] == a.question_id and h["session_id"] == a.session)
        att = {"id": "att-" + uuid.uuid4().hex[:12], "session_id": a.session, "question_id": a.question_id,
               "mode": a.mode, "language": a.language, "topic": a.topic, "difficulty": a.difficulty,
               "outcome": a.outcome, "execution_status": a.execution_status, "marks_awarded": a.marks_awarded,
               "marks_total": a.marks_total, "score": score, "low_evidence": a.low_evidence,
               "misconceptions": a.misconception or [], "hints_used": hints_used,
               "duration_seconds": a.duration, "idempotency_key": a.key, "context": "practice",
               "created_at": now_iso()}
        if a.language != "none":
            state["profile"]["preferred_language"] = a.language
        apply_attempt(state, att)
        save_state(state)
        return _summary(state, att)


def _summary(state, att, duplicate=False):
    out = {"attempt_id": att["id"], "duplicate": duplicate, "outcome": att["outcome"],
           "eligible_for_progression": att["outcome"] in ELIGIBLE and att.get("context", "practice") == "practice",
           "execution_status": att["execution_status"],
           "marks": {"awarded": att["marks_awarded"], "total": att["marks_total"]},
           "hints_used": att["hints_used"],
           "progression": {"level_before": att["level_before"], "level_after": att["level_after"],
                           "consecutive_correct": att["consecutive_correct_after"],
                           "xp_before": att["xp_before"], "xp_delta": att["xp_delta"], "xp_after": att["xp_after"]}}
    t = state["topic_mastery"].get(att["topic"])
    if t:
        out["topic_mastery"] = {"topic": att["topic"], "score": t["mastery_score"],
                                "label": mastery_label(t["mastery_score"]), "next_review_at": t["next_review_at"]}
    if att["outcome"] in NO_EFFECT:
        out["note"] = "No effect on level, XP, counter or mastery."
    return out


def cmd_hint(a):
    _check(a.question_id and len(a.question_id) <= 128, "VALIDATION_ERROR", "bad question id")
    with locked():
        state = load_state()
        if a.mock_id:
            m = state["mock_tests"].get(a.mock_id)
            _check(m is not None, "SESSION_NOT_FOUND", "unknown mock test")
            if not m["hints_allowed"]:
                raise ActError("HINTS_DISABLED", "Hints are disabled for this mock test (disclosed at start).")
        given = [h["stage"] for h in state["hints"] if h["question_id"] == a.question_id and h["session_id"] == a.session]
        nxt = (max(given) if given else 0) + 1
        if nxt > 5:
            raise ActError("NO_MORE_HINTS", "All five hint stages have been used.")
        if nxt == 5 and not a.explicit_solution:
            raise ActError("SOLUTION_LOCKED", "Stage 5 (full solution) is only released when the learner explicitly "
                                              "asks for it. Re-run with --explicit-solution then.")
        state["hints"].append({"question_id": a.question_id, "session_id": a.session, "stage": nxt,
                               "created_at": now_iso()})
        save_state(state)
        return {"question_id": a.question_id, "stage": nxt, "stage_name": HINT_STAGES[nxt],
                "stages_remaining": 5 - nxt,
                "note": "Hint usage is recorded but never changes correctness, level or XP."}


def cmd_next(a):
    state = load_state()
    topic = a.topic
    rec = None
    if not topic:
        rec = recommend_topic(state)
        topic = rec["topic"]
    out = next_difficulty(state, topic)
    out["level"] = state["profile"]["level"]
    if rec:
        out["topic_recommended"] = rec["reason"]
    out["preferred_language"] = state["profile"]["preferred_language"]
    out["avoid_question_ids"] = [x["question_id"] for x in state["attempts"][-5:]]
    return out


def cmd_mock_create(a):
    qids = [q for q in a.questions.split(",") if q]
    _check(qids and len(qids) == len(set(qids)), "VALIDATION_ERROR", "--questions needs unique, comma-separated ids")
    with locked():
        state = load_state()
        mid = "mock-" + uuid.uuid4().hex[:8]
        started = now_iso()
        expires = fmt_ts(parse_ts(started) + dt.timedelta(minutes=a.minutes)) if a.minutes else None
        state["mock_tests"][mid] = {
            "id": mid, "name": a.name, "status": "active", "started_at": started, "expires_at": expires,
            "hints_allowed": a.hints == "allowed", "affects_progression": False,
            "items": [{"question_id": q, "result": None} for q in qids], "finalised_at": None, "report": None}
        save_state(state)
        return {"mock_id": mid, "frozen_items": qids, "started_at": started, "expires_at": expires,
                "hints_allowed": a.hints == "allowed",
                "policy": "Questions are frozen. Individual answers update topic mastery only; they do not change level or XP."}


def cmd_mock_answer(a):
    _check(a.outcome in OUTCOMES, "VALIDATION_ERROR", f"outcome must be one of {OUTCOMES}")
    _check(SLUG.match(a.topic or ""), "VALIDATION_ERROR", "topic must be a lowercase slug")
    with locked():
        state = load_state()
        m = state["mock_tests"].get(a.mock_id)
        _check(m is not None, "SESSION_NOT_FOUND", "unknown mock test")
        if m["status"] != "active":
            raise ActError("SESSION_CLOSED", "This mock test is already finalised.")
        item = next((i for i in m["items"] if i["question_id"] == a.question_id), None)
        if item is None:
            raise ActError("QUESTION_MISMATCH", "That question is not in the frozen test.")
        if item["result"] is not None:
            raise ActError("DUPLICATE_SUBMISSION", "This question was already answered in this mock test.")
        if m["expires_at"] and dt.datetime.now(dt.timezone.utc) > parse_ts(m["expires_at"]):
            item["result"] = {"outcome": "unanswered", "marks_awarded": 0, "marks_total": a.marks_total, "expired": True}
            save_state(state)
            raise ActError("SESSION_CLOSED", "Time expired; this answer was not counted.")
        awarded = a.marks_awarded if a.marks_awarded is not None else (a.marks_total if a.outcome == "correct" else 0)
        _check(0 <= awarded <= a.marks_total, "VALIDATION_ERROR", "marks-awarded must be 0..marks-total")
        score = round(awarded / a.marks_total * 100, 2)
        att = {"id": "att-" + uuid.uuid4().hex[:12], "session_id": a.mock_id, "question_id": a.question_id,
               "mode": "mock_test", "language": "none", "topic": a.topic, "difficulty": 3,
               "outcome": a.outcome, "execution_status": "not_applicable", "marks_awarded": awarded,
               "marks_total": a.marks_total, "score": score, "low_evidence": False, "misconceptions": [],
               "hints_used": 0, "duration_seconds": a.duration, "idempotency_key": f"{a.mock_id}:{a.question_id}",
               "context": "mock", "created_at": now_iso()}
        apply_attempt(state, att)
        item["result"] = {"outcome": a.outcome, "marks_awarded": awarded, "marks_total": a.marks_total,
                          "topic": a.topic, "duration_seconds": a.duration, "attempt_id": att["id"]}
        save_state(state)
        return {"recorded": True, "answered": sum(1 for i in m["items"] if i["result"]),
                "remaining": sum(1 for i in m["items"] if not i["result"]),
                "level_xp_changed": False}


def cmd_mock_finish(a):
    with locked():
        state = load_state()
        m = state["mock_tests"].get(a.mock_id)
        _check(m is not None, "SESSION_NOT_FOUND", "unknown mock test")
        if m["status"] == "finalised":
            return {**m["report"], "duplicate": True, "note": "Already finalised; saved report returned."}
        score = total = right = answered = 0
        topics, secs = {}, 0
        for i in m["items"]:
            r = i["result"]
            if not r:
                continue
            total += r["marks_total"]
            score += r["marks_awarded"]
            if r["outcome"] in ELIGIBLE:
                answered += 1
                right += r["outcome"] == "correct"
            secs += r.get("duration_seconds") or 0
            tb = topics.setdefault(r["topic"], {"score": 0, "total": 0})
            tb["score"] += r["marks_awarded"]
            tb["total"] += r["marks_total"]
        unanswered_total = sum(1 for i in m["items"] if not i["result"])
        for tb in topics.values():
            tb["percent"] = round(tb["score"] / tb["total"] * 100, 1) if tb["total"] else None
        weakest = [t for t, tb in sorted(topics.items(), key=lambda x: x[1]["percent"] or 0) if (tb["percent"] or 0) < 60]
        report = {"mock_id": m["id"], "score": score, "total": total,
                  "percent": round(score / total * 100, 1) if total else 0.0,
                  "questions": len(m["items"]), "answered": answered, "unanswered": unanswered_total,
                  "accuracy_percent": round(right / answered * 100, 1) if answered else None,
                  "time_seconds": secs or None, "topic_breakdown": topics, "recommended_revision": weakest}
        m.update(status="finalised", finalised_at=now_iso(), report=report)
        save_state(state)
        return {**report, "duplicate": False,
                "note": "Mock score is separate from XP and level; nothing was applied to them."}


def validate_import(data):
    errs = []
    if not isinstance(data, dict):
        return ["top level must be an object"]
    if data.get("schema_version") != SCHEMA_VERSION:
        errs.append(f"schema_version must be {SCHEMA_VERSION}")
    atts = data.get("attempts")
    if not isinstance(atts, list):
        return errs + ["attempts must be a list"]
    ids, keys = set(), set()
    for i, a in enumerate(atts):
        where = f"attempts[{i}]"
        if not isinstance(a, dict):
            errs.append(f"{where}: not an object")
            continue
        for f in ("id", "question_id", "topic", "outcome", "created_at", "score"):
            if f not in a:
                errs.append(f"{where}: missing {f}")
        if a.get("outcome") not in OUTCOMES:
            errs.append(f"{where}: bad outcome {a.get('outcome')!r}")
        if not isinstance(a.get("topic"), str) or not SLUG.match(a.get("topic", "")):
            errs.append(f"{where}: bad topic slug")
        if not isinstance(a.get("score"), (int, float)) or not 0 <= a["score"] <= 100:
            errs.append(f"{where}: score must be 0-100")
        try:
            parse_ts(a.get("created_at", ""))
        except (ValueError, AttributeError):
            errs.append(f"{where}: bad created_at")
        if a.get("id") in ids:
            errs.append(f"{where}: duplicate id")
        ids.add(a.get("id"))
        k = a.get("idempotency_key")
        if k:
            if k in keys:
                errs.append(f"{where}: duplicate idempotency_key")
            keys.add(k)
    if not isinstance(data.get("mock_tests", {}), dict):
        errs.append("mock_tests must be an object")
    if not isinstance(data.get("hints", []), list):
        errs.append("hints must be a list")
    return errs


def cmd_export(a):
    state = load_state()
    if a.out:
        Path(a.out).write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
        return {"exported_to": a.out, "attempts": len(state["attempts"]), "level": state["profile"]["level"]}
    return state


def cmd_import(a):
    try:
        data = json.loads(Path(a.file).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ActError("VALIDATION_ERROR", f"cannot read {a.file}: {exc}")
    errs = validate_import(data)
    if errs:
        raise ActError("IMPORT_INVALID", "Import rejected, nothing changed: " + "; ".join(errs[:8]))
    rebuilt = replay(data["attempts"])
    rebuilt["hints"] = data.get("hints", [])
    rebuilt["mock_tests"] = data.get("mock_tests", {})
    for k in ("preferred_language",):
        rebuilt["profile"][k] = data.get("profile", {}).get(k)
    claimed = data.get("profile", {})
    diffs = {f: {"file_says": claimed.get(f), "recomputed": rebuilt["profile"][f]}
             for f in ("level", "xp", "consecutive_correct", "best_streak")
             if claimed.get(f) != rebuilt["profile"][f]}
    with locked():
        current = load_state()
        preview = {"importing_attempts": len(rebuilt["attempts"]), "recomputed_level": rebuilt["profile"]["level"],
                   "recomputed_xp": rebuilt["profile"]["xp"],
                   "existing_attempts": len(current["attempts"]), "existing_level": current["profile"]["level"],
                   "existing_xp": current["profile"]["xp"],
                   "totals_in_file_that_were_ignored": diffs or None}
        if not a.confirm:
            return {"applied": False, "preview": preview,
                    "next": "Nothing was changed. Show this to the learner and re-run with --confirm only if they agree."}
        backup = None
        if db_path().exists():
            backup = home() / f"progress.before-import-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
            shutil.copy2(db_path(), backup)
        save_state(rebuilt)
        return {"applied": True, "preview": preview, "backup": str(backup) if backup else None}


def cmd_verify(a):
    state = load_state()
    rebuilt = replay(state["attempts"])
    bad = {f: {"stored": state["profile"][f], "recomputed": rebuilt["profile"][f]}
           for f in ("level", "xp", "consecutive_correct", "current_streak", "best_streak")
           if state["profile"][f] != rebuilt["profile"][f]}
    for t, d in rebuilt["topic_mastery"].items():
        s = state["topic_mastery"].get(t, {}).get("mastery_score")
        if s != d["mastery_score"]:
            bad[f"mastery:{t}"] = {"stored": s, "recomputed": d["mastery_score"]}
    return {"consistent": not bad, "mismatches": bad or None,
            "note": "Nothing was changed. The attempt log is the source of truth."}


def build_parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create an empty progress file if none exists (never overwrites)")
    sub.add_parser("status", help="level, XP and progress (same data as scoreboard)")
    sub.add_parser("scoreboard", help="full personal scoreboard")
    sub.add_parser("revision", help="due reviews, weak topics, missed questions")
    sub.add_parser("verify", help="recompute everything from the attempt log and compare")
    r = sub.add_parser("record", help="record one evaluated answer and apply progression once")
    r.add_argument("--key", required=True, help="idempotency key, unique per submission")
    r.add_argument("--session", default="default")
    r.add_argument("--question-id", required=True)
    r.add_argument("--mode", required=True)
    r.add_argument("--language", default="none")
    r.add_argument("--topic", required=True)
    r.add_argument("--difficulty", type=int, required=True)
    r.add_argument("--outcome", required=True, help=", ".join(OUTCOMES))
    r.add_argument("--execution-status", default="not_applicable")
    r.add_argument("--marks-awarded", type=float)
    r.add_argument("--marks-total", type=float)
    r.add_argument("--score", type=float, help="0-100 mastery evidence; default derived")
    r.add_argument("--low-evidence", action="store_true", help="ambiguous AI-only judgement: smaller mastery weight")
    r.add_argument("--misconception", action="append", help="repeatable tag")
    r.add_argument("--duration", type=int, help="seconds spent, only if measured")
    h = sub.add_parser("hint", help="release the next hint stage (1-5) for a question")
    h.add_argument("--question-id", required=True)
    h.add_argument("--session", default="default")
    h.add_argument("--mock-id")
    h.add_argument("--explicit-solution", action="store_true", help="learner explicitly asked for the full solution")
    n = sub.add_parser("next", help="recommended topic and difficulty band for the next question")
    n.add_argument("--topic")
    mc = sub.add_parser("mock-create", help="freeze a mock test")
    mc.add_argument("--name", required=True)
    mc.add_argument("--questions", required=True, help="comma-separated question ids")
    mc.add_argument("--minutes", type=int, help="omit for untimed")
    mc.add_argument("--hints", choices=["allowed", "disallowed"], default="disallowed")
    ma = sub.add_parser("mock-answer", help="record one mock answer (no level/XP effect)")
    ma.add_argument("--mock-id", required=True)
    ma.add_argument("--question-id", required=True)
    ma.add_argument("--topic", required=True)
    ma.add_argument("--outcome", required=True)
    ma.add_argument("--marks-awarded", type=float)
    ma.add_argument("--marks-total", type=float, required=True)
    ma.add_argument("--duration", type=int)
    mf = sub.add_parser("mock-finish", help="finalise once and return the report")
    mf.add_argument("--mock-id", required=True)
    e = sub.add_parser("export", help="print or write progress as JSON")
    e.add_argument("--out")
    i = sub.add_parser("import", help="validate and preview an export; apply only with --confirm")
    i.add_argument("file")
    i.add_argument("--confirm", action="store_true")
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        if a.cmd == "init":
            with locked():
                existed = db_path().exists()
                state = load_state()
                if not existed:
                    save_state(state)
            out = {"created": not existed, "path": str(db_path()), "level": state["profile"]["level"]}
        elif a.cmd in ("status", "scoreboard"):
            out = scoreboard(load_state())
            if a.cmd == "status":
                out = {k: out[k] for k in ("level", "xp", "progress_to_next_level", "accuracy_percent",
                                           "accuracy_note", "current_streak", "best_streak")}
        elif a.cmd == "revision":
            out = revision_queue(load_state())
        elif a.cmd == "verify":
            out = cmd_verify(a)
        else:
            out = {"record": cmd_record, "hint": cmd_hint, "next": cmd_next, "mock-create": cmd_mock_create,
                   "mock-answer": cmd_mock_answer, "mock-finish": cmd_mock_finish, "export": cmd_export,
                   "import": cmd_import}[a.cmd](a)
        print(json.dumps(out, indent=2))
        return 0
    except ActError as exc:
        print(json.dumps({"error": {"code": exc.code, "message": exc.message, "retryable": exc.retryable}}, indent=2))
        return 1


if __name__ == "__main__":
    sys.exit(main())
