"""Tests for the progression engine. Includes every mandatory test from the spec (sections 23.2, 23.3)."""
import contextlib, datetime as dt, io, json, os, sys, tempfile, unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "coding-teacher" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import progress as P  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["ACT_HOME"] = self.tmp.name
        self.n = 0

    def tearDown(self):
        self.tmp.cleanup()

    def run_cmd(self, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = P.main(list(argv))
        out = json.loads(buf.getvalue())
        out["_exit"] = code
        return out

    def rec(self, outcome, topic="arrays", key=None, **kw):
        self.n += 1
        args = ["record", "--key", key or f"k{self.n}", "--question-id", kw.pop("qid", f"q{self.n}"),
                "--mode", "mcq", "--topic", topic, "--difficulty", "2", "--outcome", outcome]
        for k, v in kw.items():
            args += ["--" + k.replace("_", "-"), str(v)]
        return self.run_cmd(*args)

    def prog(self, r):
        return r["progression"]


class LevelRules(Base):
    def test_mandatory_sequence(self):
        r = self.rec("correct");  self.assertEqual((self.prog(r)["level_after"], self.prog(r)["consecutive_correct"]), (1, 1))
        r = self.rec("correct");  self.assertEqual((self.prog(r)["level_after"], self.prog(r)["consecutive_correct"]), (2, 0))
        r = self.rec("incorrect"); self.assertEqual((self.prog(r)["level_after"], self.prog(r)["consecutive_correct"]), (1, 0))
        r = self.rec("correct");  self.assertEqual((self.prog(r)["level_after"], self.prog(r)["consecutive_correct"]), (1, 1))
        r = self.rec("skipped");  self.assertEqual((self.prog(r)["level_after"], self.prog(r)["consecutive_correct"]), (1, 1))
        r = self.rec("infrastructure_failure"); self.assertEqual((self.prog(r)["level_after"], self.prog(r)["consecutive_correct"]), (1, 1))
        r = self.rec("correct");  self.assertEqual((self.prog(r)["level_after"], self.prog(r)["consecutive_correct"]), (2, 0))

    def test_incorrect_at_level_one_stays_one(self):
        self.rec("correct")
        r = self.rec("incorrect")
        self.assertEqual((self.prog(r)["level_after"], self.prog(r)["consecutive_correct"]), (1, 0))

    def test_spec_table_examples(self):
        self.assertEqual(P.apply_level(2, 1, "incorrect"), (1, 0))
        self.assertEqual(P.apply_level(5, 0, "skipped"), (5, 0))
        self.assertEqual(P.apply_level(5, 1, "infrastructure_failure"), (5, 1))

    def test_every_no_effect_outcome_changes_nothing(self):
        self.rec("correct")
        before = self.run_cmd("scoreboard")
        for o in sorted(P.NO_EFFECT):
            r = self.rec(o)
            self.assertEqual(self.prog(r)["xp_delta"], 0, o)
            self.assertEqual(self.prog(r)["level_after"], 1, o)
            self.assertEqual(self.prog(r)["consecutive_correct"], 1, o)
        after = self.run_cmd("scoreboard")
        for f in ("level", "xp", "consecutive_correct", "current_streak", "accuracy_percent"):
            self.assertEqual(before[f], after[f], f)
        self.assertEqual(after["topic_mastery"]["arrays"]["attempts"], 1)


class XPRules(Base):
    def test_tier_boundaries(self):
        for lvl, up, down in [(1, 10, -5), (5, 10, -5), (6, 20, -10), (10, 20, -10), (11, 40, -20), (20, 40, -20),
                              (21, 60, -30), (30, 60, -30), (31, 100, -50), (80, 100, -50)]:
            self.assertEqual(P.xp_delta(lvl, "correct"), up, lvl)
            self.assertEqual(P.xp_delta(lvl, "incorrect"), down, lvl)
        for o in P.NO_EFFECT:
            self.assertEqual(P.xp_delta(40, o), 0)

    def test_xp_uses_level_before_answer(self):
        for _ in range(8):  # 8 correct answers: level 1 -> 5
            self.rec("correct")
        self.assertEqual(self.run_cmd("status")["level"], 5)
        r1 = self.rec("correct")
        r2 = self.rec("correct")  # moves 5 -> 6 but is paid at the level-5 rate
        self.assertEqual(self.prog(r2)["level_before"], 5)
        self.assertEqual(self.prog(r2)["level_after"], 6)
        self.assertEqual(self.prog(r2)["xp_delta"], 10)
        r3 = self.rec("incorrect")  # level 6 tier: -10, level back to 5
        self.assertEqual((self.prog(r3)["xp_delta"], self.prog(r3)["level_after"]), (-10, 5))

    def test_xp_floor_zero(self):
        r = self.rec("incorrect")
        self.assertEqual((self.prog(r)["xp_delta"], self.prog(r)["xp_after"]), (0, 0))
        self.rec("correct")  # +10
        r = self.rec("incorrect")  # -5 -> 5
        self.assertEqual(self.prog(r)["xp_after"], 5)
        r = self.rec("incorrect")  # -5 -> 0
        r = self.rec("incorrect")  # floor
        self.assertEqual(self.prog(r)["xp_after"], 0)

    def test_ledger_entry_per_xp_event_only(self):
        self.rec("correct"); self.rec("skipped"); self.rec("incorrect")
        state = P.load_state()
        self.assertEqual(len(state["xp_ledger"]), 2)
        self.assertEqual([e["balance_after"] for e in state["xp_ledger"]], [10, 5])


class Safety(Base):
    def test_idempotent_submission(self):
        a = self.rec("correct", key="same")
        b = self.rec("correct", key="same")
        self.assertTrue(b["duplicate"])
        self.assertEqual(a["attempt_id"], b["attempt_id"])
        s = self.run_cmd("scoreboard")
        self.assertEqual((s["xp"], s["total_attempted"], s["consecutive_correct"]), (10, 1, 1))

    def test_corrupt_file_is_refused_and_untouched(self):
        self.rec("correct")
        path = P.db_path()
        path.write_text("{ not json")
        r = self.rec("correct")
        self.assertEqual(r["error"]["code"], "PROGRESS_CORRUPT")
        self.assertEqual(path.read_text(), "{ not json")

    def test_init_never_overwrites(self):
        self.rec("correct")
        r = self.run_cmd("init")
        self.assertFalse(r["created"])
        self.assertEqual(self.run_cmd("status")["xp"], 10)

    def test_validation(self):
        self.assertEqual(self.rec("maybe")["error"]["code"], "VALIDATION_ERROR")
        self.assertEqual(self.rec("correct", marks_total=5, marks_awarded=9)["error"]["code"], "VALIDATION_ERROR")

    def test_replay_matches_live_state(self):
        for o in ["correct", "correct", "incorrect", "skipped", "correct", "correct", "correct", "incorrect"]:
            self.rec(o, topic="loops" if self.n % 2 else "arrays")
        self.assertTrue(self.run_cmd("verify")["consistent"])
        state = P.load_state()
        rebuilt = P.replay(state["attempts"])
        for f in ("level", "xp", "consecutive_correct", "current_streak", "best_streak"):
            self.assertEqual(state["profile"][f], rebuilt["profile"][f], f)

    def test_accuracy_excludes_no_effect_and_prefers_not_enough_data(self):
        s = self.run_cmd("scoreboard")
        self.assertEqual((s["accuracy_percent"], s["accuracy_note"]), (None, "Not enough data"))
        self.rec("skipped"); self.rec("infrastructure_failure")
        self.assertIsNone(self.run_cmd("scoreboard")["accuracy_percent"])
        self.rec("correct"); self.rec("incorrect"); self.rec("correct")
        s = self.run_cmd("scoreboard")
        self.assertEqual(s["accuracy_percent"], 66.7)
        self.assertEqual((s["answered"], s["no_effect_attempts"], s["total_attempted"]), (3, 2, 5))


class Mastery(Base):
    def test_formula_and_evidence_weight(self):
        self.assertEqual(P.mastery_update(50, 100), 60.0)
        self.assertEqual(P.mastery_update(50, 0), 40.0)
        self.assertEqual(P.mastery_update(50, 100, low_evidence=True), 55.0)
        self.assertEqual(P.mastery_label(39), "Needs practice"); self.assertEqual(P.mastery_label(40), "Developing")
        self.assertEqual(P.mastery_label(60), "Proficient");    self.assertEqual(P.mastery_label(80), "Strong")

    def test_marks_and_mastery_are_separate_from_level(self):
        r = self.rec("incorrect", marks_awarded=3, marks_total=5)
        self.assertEqual(r["marks"], {"awarded": 3.0, "total": 5.0})
        self.assertEqual(r["topic_mastery"]["score"], 52.0)  # 50*0.8 + 60*0.2
        self.assertEqual(r["progression"]["xp_delta"], 0)    # floor at 0, marks never become XP

    def test_infra_failure_does_not_touch_mastery(self):
        self.rec("infrastructure_failure")
        self.assertEqual(self.run_cmd("scoreboard")["topic_mastery"], {})

    def test_revision_schedule(self):
        r = self.rec("incorrect")
        self.assertEqual(self.run_cmd("revision")["queue"][0]["topic"], "arrays")  # failed recall is due now
        state = P.load_state()
        t0 = P.parse_ts(state["attempts"][0]["created_at"])
        self.rec("correct")
        t = P.load_state()["topic_mastery"]["arrays"]
        self.assertEqual(t["review_step"], 0)
        gap = P.parse_ts(t["next_review_at"]) - P.parse_ts(t["last_correct_at"])
        self.assertEqual(gap, dt.timedelta(days=1))
        self.rec("correct")
        t = P.load_state()["topic_mastery"]["arrays"]
        self.assertEqual(P.parse_ts(t["next_review_at"]) - P.parse_ts(t["last_correct_at"]), dt.timedelta(days=3))

    def test_missed_questions_listed_until_answered_correctly(self):
        self.rec("incorrect", qid="qa")
        self.assertIn("qa", self.run_cmd("revision")["missed_question_ids"])
        self.rec("correct", qid="qa")
        self.assertNotIn("qa", self.run_cmd("revision")["missed_question_ids"])


class Difficulty(Base):
    def test_band_mapping(self):
        for lvl, band in [(1, 1), (2, 1), (3, 2), (5, 2), (6, 3), (10, 3), (11, 4), (20, 4), (21, 5), (99, 5)]:
            self.assertEqual(P.band_for_level(lvl), band, lvl)

    def test_adjustment_never_exceeds_one_band(self):
        for _ in range(4):
            self.rec("incorrect", topic="arrays")
        r = self.run_cmd("next", "--topic", "arrays")
        self.assertEqual((r["base_band"], r["adjustment"], r["band"]), (1, -1, 1))  # floor at band 1
        for _ in range(12):
            self.rec("correct", topic="loops")
        r = self.run_cmd("next", "--topic", "loops")
        self.assertEqual(r["adjustment"], 1)
        self.assertEqual(r["band"], r["base_band"] + 1)

    def test_topic_recommendation_follows_prerequisites_and_weakness(self):
        self.assertEqual(self.run_cmd("next")["topic"], "variables-and-types")
        for _ in range(4):
            self.rec("incorrect", topic="conditionals")
        self.assertEqual(self.run_cmd("next")["topic"], "conditionals")


class Hints(Base):
    def test_ladder_and_solution_lock(self):
        stages = [self.run_cmd("hint", "--question-id", "q1")["stage"] for _ in range(4)]
        self.assertEqual(stages, [1, 2, 3, 4])
        self.assertEqual(self.run_cmd("hint", "--question-id", "q1")["error"]["code"], "SOLUTION_LOCKED")
        self.assertEqual(self.run_cmd("hint", "--question-id", "q1", "--explicit-solution")["stage"], 5)
        self.assertEqual(self.run_cmd("hint", "--question-id", "q1")["error"]["code"], "NO_MORE_HINTS")

    def test_hints_never_change_outcome_or_xp(self):
        self.run_cmd("hint", "--question-id", "qh"); self.run_cmd("hint", "--question-id", "qh")
        r = self.rec("correct", qid="qh")
        self.assertEqual((r["hints_used"], r["outcome"], r["progression"]["xp_delta"]), (2, "correct", 10))


class MockTests(Base):
    def make(self, hints="disallowed", minutes=None):
        args = ["mock-create", "--name", "Mock 1", "--questions", "m1,m2", "--hints", hints]
        if minutes:
            args += ["--minutes", str(minutes)]
        return self.run_cmd(*args)["mock_id"]

    def ans(self, mid, q, outcome, awarded=None, total=5):
        a = ["mock-answer", "--mock-id", mid, "--question-id", q, "--topic", "arrays", "--outcome", outcome,
             "--marks-total", str(total)]
        if awarded is not None:
            a += ["--marks-awarded", str(awarded)]
        return self.run_cmd(*a)

    def test_report_once_and_no_level_xp_effect(self):
        mid = self.make()
        self.ans(mid, "m1", "correct"); self.ans(mid, "m2", "incorrect", awarded=2)
        rep = self.run_cmd("mock-finish", "--mock-id", mid)
        self.assertEqual((rep["score"], rep["total"], rep["percent"]), (7.0, 10.0, 70.0))
        again = self.run_cmd("mock-finish", "--mock-id", mid)
        self.assertTrue(again["duplicate"])
        s = self.run_cmd("scoreboard")
        self.assertEqual((s["level"], s["xp"], s["total_attempted"]), (1, 0, 0))
        self.assertEqual(s["best_mock_percent"], 70.0)
        self.assertEqual(s["topic_mastery"]["arrays"]["attempts"], 2)

    def test_frozen_duplicate_and_closed(self):
        mid = self.make()
        self.assertEqual(self.ans(mid, "zzz", "correct")["error"]["code"], "QUESTION_MISMATCH")
        self.ans(mid, "m1", "correct")
        self.assertEqual(self.ans(mid, "m1", "correct")["error"]["code"], "DUPLICATE_SUBMISSION")
        self.run_cmd("mock-finish", "--mock-id", mid)
        self.assertEqual(self.ans(mid, "m2", "correct")["error"]["code"], "SESSION_CLOSED")

    def test_hints_follow_configuration(self):
        mid = self.make(hints="disallowed")
        self.assertEqual(self.run_cmd("hint", "--question-id", "m1", "--mock-id", mid)["error"]["code"], "HINTS_DISABLED")
        mid2 = self.make(hints="allowed")
        self.assertEqual(self.run_cmd("hint", "--question-id", "m1", "--mock-id", mid2)["stage"], 1)

    def test_expiry(self):
        mid = self.make(minutes=1)
        state = P.load_state()
        state["mock_tests"][mid]["expires_at"] = "2000-01-01T00:00:00Z"
        P.save_state(state)
        self.assertEqual(self.ans(mid, "m1", "correct")["error"]["code"], "SESSION_CLOSED")
        self.assertEqual(self.run_cmd("scoreboard")["topic_mastery"], {})


class ImportExport(Base):
    def seed(self):
        for o in ["correct", "correct", "correct", "incorrect", "correct"]:
            self.rec(o)

    def test_roundtrip_and_preview_changes_nothing(self):
        self.seed()
        out = Path(self.tmp.name) / "export.json"
        self.run_cmd("export", "--out", str(out))
        before = self.run_cmd("scoreboard")
        preview = self.run_cmd("import", str(out))
        self.assertFalse(preview["applied"])
        self.assertEqual(self.run_cmd("scoreboard"), before)
        done = self.run_cmd("import", str(out), "--confirm")
        self.assertTrue(done["applied"]); self.assertTrue(Path(done["backup"]).exists())
        after = self.run_cmd("scoreboard")
        for f in ("level", "xp", "accuracy_percent", "best_streak"):
            self.assertEqual(before[f], after[f])

    def test_tampered_totals_are_recomputed_not_trusted(self):
        self.seed()
        out = Path(self.tmp.name) / "export.json"
        self.run_cmd("export", "--out", str(out))
        data = json.loads(out.read_text())
        real_level, real_xp = data["profile"]["level"], data["profile"]["xp"]
        data["profile"].update(level=99, xp=999999)
        out.write_text(json.dumps(data))
        r = self.run_cmd("import", str(out))
        self.assertIsNotNone(r["preview"]["totals_in_file_that_were_ignored"])
        self.run_cmd("import", str(out), "--confirm")
        s = self.run_cmd("status")
        self.assertEqual((s["level"], s["xp"]), (real_level, real_xp))

    def test_invalid_import_rejected_without_change(self):
        self.seed()
        bad = Path(self.tmp.name) / "bad.json"
        bad.write_text(json.dumps({"schema_version": 1, "attempts": [{"id": "x", "outcome": "winner"}]}))
        before = self.run_cmd("scoreboard")
        r = self.run_cmd("import", str(bad), "--confirm")
        self.assertEqual(r["error"]["code"], "IMPORT_INVALID")
        self.assertEqual(self.run_cmd("scoreboard"), before)


if __name__ == "__main__":
    unittest.main(verbosity=1)
