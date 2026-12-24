#!/usr/bin/env python3
"""Question bank for the Adaptive Coding Teacher.

  bank.py list   [--mode M] [--language L] [--topic T] [--difficulty N]
  bank.py pick   --mode M [--language L] [--topic T] --difficulty N
  bank.py get    --id ID [--with-key]
  bank.py validate [--file F | --all]
  bank.py selftest [--id ID]     run reference solutions through the real runner
  bank.py add    --file F        validate + selftest, then save to your own bank

`pick` and `get` return the LEARNER VIEW: no answer key, no hidden tests, no
reference solutions. Use `get --with-key` only when grading, and never paste
its contents to the learner before they have answered.

Banks: assets/question-bank/seed.json (shipped) and $ACT_HOME/questions/*.json
(questions you add). Prefer reviewed bank questions; generate new ones only to
fill gaps, and run them through `add` so they are validated before use.
"""
import argparse
import json
import os
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_code  # noqa: E402

SEED = HERE.parent / "assets" / "question-bank" / "seed.json"
MODES = {"mcq", "live_coding", "technical_interview", "concept_practice", "debugging", "output_prediction"}
LANGS = {"cpp", "python", "java", "javascript"}
CODE_MODES = {"live_coding", "debugging"}
REQUIRED = ["id", "mode", "topic", "difficulty", "title", "statement", "marks_total", "version", "answer_key"]
PRIVATE = {"answer_key", "tests", "reference_solutions"}


def home():
    return Path(os.environ.get("ACT_HOME") or (Path.home() / ".adaptive-coding-teacher"))


def load_all():
    bank = json.loads(SEED.read_text(encoding="utf-8")) if SEED.exists() else []
    user_dir = home() / "questions"
    if user_dir.is_dir():
        for f in sorted(user_dir.glob("*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                bank.extend(data if isinstance(data, list) else [data])
            except json.JSONDecodeError:
                print(f"warning: skipped unreadable {f}", file=sys.stderr)
    return [q for q in bank if q.get("is_active", True)]


def learner_view(q, language=None):
    v = {k: val for k, val in q.items() if k not in PRIVATE}
    if q["mode"] in CODE_MODES:
        v["tests_note"] = (f"{sum(1 for t in q.get('tests', []) if not t.get('hidden'))} visible and "
                           f"{sum(1 for t in q.get('tests', []) if t.get('hidden'))} hidden test(s) will be run on submit")
    if isinstance(v.get("starter_code"), dict):
        v["starter_code"] = v["starter_code"].get(language) if language else v["starter_code"]
    if q["mode"] == "mcq":
        opts = list(q["options"])
        random.shuffle(opts)
        v["options"] = opts
    return v


def progress_seen():
    path = home() / "progress.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        ids = [a["question_id"] for a in data.get("attempts", [])]
        return set(ids), set(ids[-5:])
    except (OSError, json.JSONDecodeError, KeyError):
        return set(), set()


def matches(q, a):
    if a.mode and q["mode"] != a.mode:
        return False
    if a.topic and q["topic"] != a.topic:
        return False
    if a.language and q.get("language") not in (None, a.language):
        return False
    return True


def cmd_list(a, bank):
    rows = [q for q in bank if matches(q, a) and (not a.difficulty or q["difficulty"] == a.difficulty)]
    return [{"id": q["id"], "mode": q["mode"], "language": q.get("language"), "topic": q["topic"],
             "difficulty": q["difficulty"], "title": q["title"]} for q in rows]


def cmd_pick(a, bank):
    seen, recent = progress_seen()
    pool = [q for q in bank if matches(q, a)]
    for width in (0, 1, 2):  # exact band first, then widen by one band at a time
        near = [q for q in pool if abs(q["difficulty"] - a.difficulty) <= width]
        fresh = [q for q in near if q["id"] not in seen]
        later = [q for q in near if q["id"] not in recent]
        choice = fresh or later
        if choice:
            q = random.choice(choice)
            why = "unseen" if q["id"] not in seen else "seen before but not among the last 5 asked"
            reason = f"{why}; difficulty {q['difficulty']} (asked {a.difficulty}, widened by {width})"
            return {"selection_reason": reason, "question": learner_view(q, a.language)}
    return {"error": {"code": "NO_QUESTION", "retryable": False,
            "message": "No bank question fits. Generate one following references/evaluation.md, "
                       "then run `bank.py add` so it is validated before the learner sees it."}}


def cmd_get(a, bank):
    q = next((x for x in bank if x["id"] == a.id), None)
    if not q:
        return {"error": {"code": "QUESTION_MISMATCH", "message": f"unknown question {a.id}", "retryable": False}}
    return q if a.with_key else learner_view(q)


def validate_question(q):
    errs = []
    for f in REQUIRED:
        if f not in q:
            errs.append(f"missing field: {f}")
    if errs:
        return errs
    if q["mode"] not in MODES:
        errs.append(f"bad mode {q['mode']!r}")
    if q.get("language") not in (None, *LANGS):
        errs.append(f"bad language {q.get('language')!r}")
    if not isinstance(q["difficulty"], int) or not 1 <= q["difficulty"] <= 5:
        errs.append("difficulty must be an integer 1-5")
    if not (isinstance(q["marks_total"], (int, float)) and q["marks_total"] > 0):
        errs.append("marks_total must be positive")
    if not isinstance(q["version"], int) or q["version"] < 1:
        errs.append("version must be a positive integer")
    if q["mode"] == "mcq":
        ids = [o.get("id") for o in q.get("options", [])]
        if len(ids) < 2 or len(set(ids)) != len(ids):
            errs.append("mcq needs 2+ options with unique ids")
        if q["answer_key"].get("correct_option_id") not in ids:
            errs.append("correct_option_id must match exactly one option id")
        missing = [i for i in ids if i not in q["answer_key"].get("explanations", {})]
        if missing:
            errs.append(f"missing explanations for options {missing}")
    if q["mode"] in CODE_MODES:
        tests = q.get("tests") or []
        if len(tests) < 3:
            errs.append("coding questions need at least 3 tests")
        if not any(t.get("hidden") for t in tests):
            errs.append("coding questions need at least one hidden test")
        if not q.get("reference_solutions"):
            errs.append("coding questions need a reference solution")
        if not q.get("examples"):
            errs.append("coding questions need at least one example")
        for ex in q.get("examples", []):
            if not any(t["input"] == ex["input"] and t["expected"].strip() == ex["output"].strip() for t in tests):
                errs.append(f"example {ex['input'][:20]!r} is not backed by a matching test")
    if q["mode"] == "output_prediction":
        if not q.get("code") or q["language"] is None:
            errs.append("output_prediction needs code and a language")
        if "expected_output" not in q["answer_key"]:
            errs.append("answer_key.expected_output is required")
    if q["mode"] in {"technical_interview", "concept_practice"} and not q["answer_key"].get("key_points"):
        errs.append("answer_key.key_points is required")
    return errs


def selftest_question(q):
    """Run the question through the real runner. Returns (ok, details)."""
    details = []
    if q["mode"] in CODE_MODES:
        for lang, src in q["reference_solutions"].items():
            res = run_code.execute(lang, src, tests=q["tests"])
            if res["status"] == "evaluation_unavailable":
                details.append({"language": lang, "result": "skipped", "why": res.get("reason")})
            else:
                details.append({"language": lang, "result": res["status"],
                                "passed": f"{res.get('tests_passed')}/{res.get('tests_total')}"})
        if q["mode"] == "debugging":
            res = run_code.execute(q["language"], q["code"], tests=q["tests"])
            details.append({"language": q["language"], "result": "buggy_code_" + res["status"]})
            if res["status"] == "executed_passed":
                return False, details + [{"problem": "the buggy code already passes every test"}]
        ran = [d for d in details if d["result"] not in ("skipped",) and not d["result"].startswith("buggy")]
        if not ran:
            return False, details + [{"problem": "no reference solution could be executed here"}]
        return all(d["result"] == "executed_passed" for d in ran), details
    if q["mode"] == "output_prediction":
        res = run_code.execute(q["language"], q["code"])
        if res["status"] == "evaluation_unavailable":
            return True, [{"result": "skipped", "why": res.get("reason")}]
        got = run_code.normalise(res.get("stdout", ""), "lines")
        want = run_code.normalise(q["answer_key"]["expected_output"], "lines")
        details.append({"result": res["status"], "actual": got, "expected": want})
        return res["status"] == "executed_passed" and got == want, details
    return True, [{"result": "no executable content"}]


def cmd_validate(a, bank):
    if a.file:
        data = json.loads(Path(a.file).read_text(encoding="utf-8"))
        bank = data if isinstance(data, list) else [data]
    out = {q.get("id", "?"): validate_question(q) for q in bank}
    bad = {k: v for k, v in out.items() if v}
    ids = [q.get("id") for q in bank]
    if len(ids) != len(set(ids)):
        bad["_duplicates"] = ["duplicate question ids"]
    return {"checked": len(bank), "valid": not bad, "problems": bad or None}


def cmd_selftest(a, bank):
    rows = [q for q in bank if not a.id or q["id"] == a.id]
    res = {}
    for q in rows:
        ok, details = selftest_question(q)
        res[q["id"]] = {"ok": ok, "details": details}
    return {"all_ok": all(r["ok"] for r in res.values()), "results": res}


def cmd_add(a, bank):
    data = json.loads(Path(a.file).read_text(encoding="utf-8"))
    qs = data if isinstance(data, list) else [data]
    existing = {q["id"] for q in bank}
    for q in qs:
        errs = validate_question(q)
        if q.get("id") in existing:
            errs.append("id already exists")
        if errs:
            return {"added": 0, "rejected": q.get("id"), "problems": errs}
        ok, details = selftest_question(q)
        if not ok:
            return {"added": 0, "rejected": q["id"], "problems": ["self-test failed"], "details": details}
        q.setdefault("source", "generated")
    target = home() / "questions"
    target.mkdir(parents=True, exist_ok=True)
    dest = target / f"added-{qs[0]['id']}.json"
    dest.write_text(json.dumps(qs, indent=1), encoding="utf-8")
    return {"added": len(qs), "saved_to": str(dest), "ids": [q["id"] for q in qs]}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("list", "pick"):
        s = sub.add_parser(name)
        s.add_argument("--mode", required=(name == "pick"), choices=sorted(MODES))
        s.add_argument("--language", choices=sorted(LANGS))
        s.add_argument("--topic")
        s.add_argument("--difficulty", type=int, required=(name == "pick"))
    g = sub.add_parser("get")
    g.add_argument("--id", required=True)
    g.add_argument("--with-key", action="store_true")
    v = sub.add_parser("validate")
    v.add_argument("--file")
    v.add_argument("--all", action="store_true")
    t = sub.add_parser("selftest")
    t.add_argument("--id")
    ad = sub.add_parser("add")
    ad.add_argument("--file", required=True)
    a = p.parse_args(argv)
    bank = load_all()
    out = {"list": cmd_list, "pick": cmd_pick, "get": cmd_get, "validate": cmd_validate,
           "selftest": cmd_selftest, "add": cmd_add}[a.cmd](a, bank)
    print(json.dumps(out, indent=2))
    return 1 if isinstance(out, dict) and "error" in out else 0


if __name__ == "__main__":
    sys.exit(main())
