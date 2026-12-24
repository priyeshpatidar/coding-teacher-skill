"""Tests for the code runner and question bank. Tests for a missing toolchain are skipped, not faked."""
import json, os, shutil, sys, tempfile, unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "coding-teacher" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import run_code as R  # noqa: E402
import bank as B  # noqa: E402

TESTS = [{"name": "a", "input": "3\n1 5 2", "expected": "5", "group": "basic"},
         {"name": "neg", "input": "2\n-4 -1", "expected": "-1", "group": "edge"},
         {"name": "h", "input": "1\n7", "expected": "7", "group": "edge", "hidden": True}]
GOOD = "n=int(input())\nprint(max(map(int,input().split())))\n"
WRONG = "n=int(input())\nprint(max(max(map(int,input().split())),0))\n"


class Runner(unittest.TestCase):
    def test_pass_and_fail_are_real(self):
        self.assertEqual(R.execute("python", GOOD, tests=TESTS)["status"], "executed_passed")
        bad = R.execute("python", WRONG, tests=TESTS)
        self.assertEqual((bad["status"], bad["tests_passed"], bad["tests_total"]), ("executed_failed", 2, 3))
        self.assertEqual(bad["groups"]["edge"], {"passed": 1, "total": 2})

    def test_hidden_tests_reveal_only_pass_fail(self):
        res = R.execute("python", "print('nope')", tests=TESTS)
        hidden = [t for t in res["tests"] if t["hidden"]][0]
        self.assertEqual(set(hidden), {"name", "group", "hidden", "status", "execution_time_ms"})
        visible = [t for t in res["tests"] if not t["hidden"]][0]
        self.assertIn("expected", visible)

    def test_runtime_error_and_timeout_and_memory(self):
        self.assertEqual(R.execute("python", "print(1/0)")["status"], "runtime_error")
        t = R.execute("python", "while True: pass", limits={"wall_time_ms": 1500, "cpu_ms": 1000})
        self.assertEqual(t["status"], "time_limit_exceeded")
        self.assertEqual(R.execute("python", "a=[0]*10**10")["status"], "memory_limit_exceeded")

    @unittest.skipUnless(shutil.which("g++"), "g++ not installed")
    def test_compile_error_is_not_runtime_error(self):
        self.assertEqual(R.execute("cpp", "int main(){ return x }")["status"], "compile_error")

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_javascript(self):
        src = "const l=require('fs').readFileSync(0,'utf8').split('\\n');console.log(Math.max(...l[1].split(' ').map(Number)));"
        self.assertEqual(R.execute("javascript", src, tests=TESTS)["status"], "executed_passed")

    @unittest.skipUnless(shutil.which("java"), "java not installed")
    def test_java(self):
        src = "import java.util.*;public class Main{public static void main(String[] a){Scanner s=new Scanner(System.in);int n=s.nextInt();int m=Integer.MIN_VALUE;while(n-->0)m=Math.max(m,s.nextInt());System.out.println(m);}}"
        self.assertEqual(R.execute("java", src, tests=TESTS)["status"], "executed_passed")
        self.assertEqual(R.execute("java", "public class Main{ int x = \"s\"; }")["status"], "compile_error")

    def test_missing_toolchain_is_infrastructure_not_wrong_answer(self):
        real = shutil.which
        try:
            R.shutil.which = lambda name, *a, **k: None if name == "node" else real(name, *a, **k)
            res = R.execute("javascript", "console.log(1)")
        finally:
            R.shutil.which = real
        self.assertEqual(res["status"], "evaluation_unavailable")
        self.assertFalse(res["executed"])

    def test_limits_can_be_lowered_never_raised(self):
        res = R.execute("python", "print(1)", limits={"wall_time_ms": 10**9, "memory_mb": 10**6, "cpu_ms": 500})
        self.assertEqual(res["limits"]["wall_time_ms"], 5000)
        self.assertEqual(res["limits"]["memory_mb"], 256)
        self.assertEqual(res["limits"]["cpu_ms"], 500)

    def test_output_cap_and_cleanup(self):
        res = R.execute("python", "print('x'*10**6)")
        self.assertTrue(res["output_truncated"])
        self.assertLessEqual(len(res["stdout"]), R.DEFAULTS["output_bytes"])
        leftovers = [p for p in Path(tempfile.gettempdir()).glob("act-run-*")]
        self.assertEqual(leftovers, [])

    def test_oversized_source_rejected(self):
        self.assertEqual(R.execute("python", "#" * 60000)["status"], "evaluation_unavailable")

    def test_comparators(self):
        self.assertEqual(R.normalise("a  \r\nb\n\n", "lines"), "a\nb")
        self.assertEqual(R.normalise("a \n b", "tokens"), "a b")
        self.assertNotEqual(R.normalise("a \n", "exact"), R.normalise("a\n", "exact"))


class Bank(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["ACT_HOME"] = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_seed_bank_is_valid_and_covers_all_six_content_modes(self):
        bank = B.load_all()
        for q in bank:
            self.assertEqual(B.validate_question(q), [], q["id"])
        self.assertEqual({q["mode"] for q in bank}, B.MODES)

    def test_reference_solutions_really_pass_and_buggy_code_really_fails(self):
        for q in B.load_all():
            ok, details = B.selftest_question(q)
            self.assertTrue(ok, (q["id"], details))

    def test_learner_view_never_leaks_keys(self):
        for q in B.load_all():
            view = B.learner_view(q, "python")
            self.assertFalse(B.PRIVATE & set(view), q["id"])
            self.assertNotIn("hidden", json.dumps(view.get("examples", [])))

    def test_validation_catches_bad_questions(self):
        q = json.loads(json.dumps([x for x in B.load_all() if x["id"] == "q-arrays-largest-element"][0]))
        q["tests"] = [t for t in q["tests"] if not t.get("hidden")]
        self.assertTrue(any("hidden" in e for e in B.validate_question(q)))
        m = json.loads(json.dumps([x for x in B.load_all() if x["mode"] == "mcq"][0]))
        m["answer_key"]["correct_option_id"] = "zzz"
        self.assertTrue(B.validate_question(m))

    def test_add_rejects_a_question_whose_reference_solution_fails(self):
        q = json.loads(json.dumps([x for x in B.load_all() if x["id"] == "q-loops-sum-even"][0]))
        q["id"] = "q-bad-generated"
        q["reference_solutions"] = {"python": "print(12345)\n"}
        f = Path(self.tmp.name) / "bad.json"
        f.write_text(json.dumps(q))

        class A: file = str(f)
        res = B.cmd_add(A, B.load_all())
        self.assertEqual(res["added"], 0)
        self.assertFalse((Path(self.tmp.name) / "questions").exists())

    def test_pick_prefers_unseen_and_never_returns_private_fields(self):
        class A: mode, language, topic, difficulty = "mcq", None, "arrays", 1
        res = B.cmd_pick(A, B.load_all())
        self.assertEqual(res["question"]["id"], "q-arrays-mcq-last-index")
        self.assertFalse(B.PRIVATE & set(res["question"]))


if __name__ == "__main__":
    unittest.main(verbosity=1)
