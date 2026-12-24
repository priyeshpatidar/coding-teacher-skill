#!/usr/bin/env python3
"""Run learner code for real and report what actually happened.

Languages: cpp, python, java, javascript (one adapter each).

Honest labels, exactly one of:
  executed_passed, executed_failed, compile_error, runtime_error,
  time_limit_exceeded, memory_limit_exceeded, evaluation_unavailable
(static_review_only is never produced here: if this script did not run the
code, say so yourself and use that label.)

evaluation_unavailable means a compiler/runtime is missing or the runner broke.
That is an infrastructure problem: never count it as a wrong answer.

ISOLATION IS BEST-EFFORT. Each run gets a throwaway directory, a stripped
environment, CPU/memory/file-size/process rlimits, a wall-clock kill and an
output cap, and network is cut with `unshare -n` when the host allows it. The
result says whether network isolation was really applied. This is NOT a
container or microVM boundary; do not use it for hostile code on a shared host.

Usage:
  run_code.py --language python --source sol.py --stdin "5\\n1 2 3 4 5"
  run_code.py --language cpp --source sol.cpp --tests tests.json [--comparator lines]
tests.json: [{"name":"t1","input":"3\\n1 2 3","expected":"6","hidden":false,"group":"basic"}, ...]
Hidden tests report only pass/fail, never their input, expected or actual output.
Limits can be lowered with flags but never raised above the defaults.
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    import resource
except ImportError:  # pragma: no cover (Windows)
    resource = None

DEFAULTS = {"cpu_ms": 2000, "wall_time_ms": 5000, "memory_mb": 256, "output_bytes": 65536}
MAX_SOURCE_BYTES = 50_000
COMPILE_WALL_S = 30
LANGUAGES = {
    "python": {"file": "main.py", "tools": ["python3"], "vm": False},
    "javascript": {"file": "main.js", "tools": ["node"], "vm": True},
    "cpp": {"file": "main.cpp", "tools": ["g++"], "vm": False},
    "java": {"file": "Main.java", "tools": ["java"], "vm": True},  # javac optional: see build_commands
}
OOM_MARKERS = ("MemoryError", "std::bad_alloc", "OutOfMemoryError", "heap out of memory", "Cannot allocate memory")


def network_prefix():
    """['unshare','-n'] if the host lets us drop the network namespace, else []."""
    if not shutil.which("unshare"):
        return []
    try:
        ok = subprocess.run(["unshare", "-n", "true"], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    return ["unshare", "-n"] if ok else []


def make_preexec(limits, language, for_run):
    def apply():
        os.setsid()
        if resource is None:
            return
        cpu_s = max(1, -(-limits["cpu_ms"] // 1000)) if for_run else COMPILE_WALL_S
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 1))
        if for_run:
            cap = limits["output_bytes"] * 4
            resource.setrlimit(resource.RLIMIT_FSIZE, (cap, cap))
            if not LANGUAGES[language]["vm"]:
                mem = limits["memory_mb"] * 1024 * 1024
                resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
                resource.setrlimit(resource.RLIMIT_NPROC, (256, 256))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return apply


def clean_env(workdir):
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(workdir), "TMPDIR": str(workdir),
            "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}


def run_proc(cmd, workdir, stdin_text, limits, language, for_run, wall_s):
    """Returns (returncode, stdout, stderr, elapsed_ms, timed_out, truncated)."""
    out_p, err_p = workdir / ".stdout", workdir / ".stderr"
    start = time.monotonic()
    timed_out = False
    with open(out_p, "wb") as out_f, open(err_p, "wb") as err_f:
        proc = subprocess.Popen(cmd, cwd=workdir, stdin=subprocess.PIPE, stdout=out_f, stderr=err_f,
                                env=clean_env(workdir), preexec_fn=make_preexec(limits, language, for_run))
        try:
            proc.communicate(stdin_text.encode("utf-8", "replace"), timeout=wall_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            proc.communicate()
        except BrokenPipeError:
            proc.wait()
    elapsed = int((time.monotonic() - start) * 1000)
    cap = limits["output_bytes"]
    raw_out, raw_err = out_p.read_bytes(), err_p.read_bytes()
    truncated = len(raw_out) > cap or len(raw_err) > cap
    return (proc.returncode, raw_out[:cap].decode("utf-8", "replace"),
            raw_err[:cap].decode("utf-8", "replace"), elapsed, timed_out, truncated)


def classify(rc, stderr, timed_out):
    if timed_out or rc == -signal.SIGXCPU:
        return "time_limit_exceeded"
    if any(m in stderr for m in OOM_MARKERS):
        return "memory_limit_exceeded"
    if rc == 0:
        return "ok"
    return "runtime_error"


def normalise(text, comparator):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if comparator == "exact":
        return text
    if comparator == "tokens":
        return " ".join(text.split())
    return "\n".join(line.rstrip() for line in text.rstrip("\n").split("\n")).rstrip()  # lines


def prepare(language, source, workdir):
    spec = LANGUAGES[language]
    name = spec["file"]
    if language == "java":
        m = re.search(r"public\s+(?:final\s+)?class\s+(\w+)", source)
        if m:
            name = m.group(1) + ".java"
    (workdir / name).write_text(source, encoding="utf-8")
    return name


def build_commands(language, name, limits):
    mem = limits["memory_mb"]
    if language == "python":
        return None, ["python3", "-B", name]
    if language == "javascript":
        return None, ["node", f"--max-old-space-size={mem}", name]
    if language == "cpp":
        return ["g++", "-std=c++17", "-O1", "-o", "prog", name], ["./prog"]
    cls = name[:-5]
    flags = [f"-Xmx{mem}m", "-Xss16m", "-XX:+UseSerialGC"]
    if shutil.which("javac"):
        return ["javac", name], ["java"] + flags + [cls]
    # No javac: JDK 11+ can compile and run a single file in one step.
    return None, ["java"] + flags + [name]


def execute(language, source, stdin_text="", tests=None, comparator="lines", limits=None):
    limits = {**DEFAULTS, **{k: min(v, DEFAULTS[k]) for k, v in (limits or {}).items() if v}}
    base = {"language": language, "executed": False, "limits": limits, "network_isolated": False,
            "isolation": "best_effort_local_process"}
    spec = LANGUAGES[language]
    missing = [t for t in spec["tools"] if not shutil.which(t)]
    if missing:
        return {**base, "status": "evaluation_unavailable",
                "reason": "missing on this machine: " + ", ".join(missing),
                "note": "Infrastructure problem, not a wrong answer. Do not apply level or XP."}
    if len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        return {**base, "status": "evaluation_unavailable", "reason": f"source exceeds {MAX_SOURCE_BYTES} bytes"}
    prefix = network_prefix()
    base["network_isolated"] = bool(prefix)
    workdir = Path(tempfile.mkdtemp(prefix="act-run-"))
    try:
        name = prepare(language, source, workdir)
        compile_cmd, run_cmd = build_commands(language, name, limits)
        if compile_cmd:
            rc, out, err, ms, to, _ = run_proc(compile_cmd, workdir, "", limits, language, False, COMPILE_WALL_S)
            if to or rc != 0:
                return {**base, "executed": True, "status": "compile_error", "exit_code": rc,
                        "stdout": out, "stderr": (err or out)[:4000],
                        "reason": "compile timed out" if to else "compiler rejected the source"}
        run_cmd = prefix + run_cmd
        wall_s = limits["wall_time_ms"] / 1000
        if tests is None:
            rc, out, err, ms, to, trunc = run_proc(run_cmd, workdir, stdin_text, limits, language, True, wall_s)
            if language == "java" and not compile_cmd and rc != 0 and "compilation failed" in err:
                return {**base, "executed": True, "status": "compile_error", "exit_code": rc, "stderr": err[:4000],
                        "reason": "compiler rejected the source"}
            kind = classify(rc, err, to)
            status = {"ok": "executed_passed"}.get(kind, kind)
            return {**base, "executed": True, "status": status, "exit_code": rc, "stdout": out, "stderr": err,
                    "execution_time_ms": ms, "output_truncated": trunc,
                    "note": "Single run: 'executed_passed' means it ran cleanly, not that it is correct."}
        results, groups, order = [], {}, []
        for i, t in enumerate(tests):
            rc, out, err, ms, to, trunc = run_proc(run_cmd, workdir, t.get("input", ""), limits, language, True, wall_s)
            if language == "java" and not compile_cmd and rc != 0 and "compilation failed" in err:
                return {**base, "executed": True, "status": "compile_error", "exit_code": rc, "stderr": err[:4000],
                        "reason": "compiler rejected the source"}
            kind = classify(rc, err, to)
            ok = kind == "ok" and normalise(out, comparator) == normalise(t.get("expected", ""), comparator)
            status = "executed_passed" if ok else ("executed_failed" if kind == "ok" else kind)
            r = {"name": t.get("name", f"test{i + 1}"), "group": t.get("group", "default"),
                 "hidden": bool(t.get("hidden")), "status": status, "execution_time_ms": ms}
            if not r["hidden"] and not ok:
                r.update(input=t.get("input", "")[:500], expected=t.get("expected", "")[:500],
                         actual=out[:500], stderr=err[:500])
            results.append(r)
            g = groups.setdefault(r["group"], {"passed": 0, "total": 0})
            g["total"] += 1
            g["passed"] += ok
        passed = sum(r["status"] == "executed_passed" for r in results)
        failing = [r["status"] for r in results if r["status"] != "executed_passed"]
        if not failing:
            status = "executed_passed"
        else:
            status = next((s for s in ("time_limit_exceeded", "memory_limit_exceeded", "runtime_error")
                           if s in failing), "executed_failed")
        return {**base, "executed": True, "status": status, "tests_passed": passed, "tests_total": len(results),
                "groups": groups, "comparator": comparator, "tests": results}
    except OSError as exc:
        return {**base, "status": "evaluation_unavailable", "reason": f"runner error: {exc.__class__.__name__}"}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--language", required=True, choices=sorted(LANGUAGES))
    p.add_argument("--source", required=True, help="path to the source file, or - for stdin")
    p.add_argument("--stdin", default="", help="input for a single run (\\n is expanded)")
    p.add_argument("--tests", help="tests.json for graded runs")
    p.add_argument("--comparator", choices=["lines", "tokens", "exact"], default="lines")
    for k in DEFAULTS:
        p.add_argument("--" + k.replace("_", "-"), type=int, help="lower only; cannot exceed %d" % DEFAULTS[k])
    a = p.parse_args(argv)
    source = sys.stdin.read() if a.source == "-" else Path(a.source).read_text(encoding="utf-8")
    tests = json.loads(Path(a.tests).read_text(encoding="utf-8")) if a.tests else None
    limits = {k: getattr(a, k) for k in DEFAULTS}
    res = execute(a.language, source, a.stdin.replace("\\n", "\n"), tests, a.comparator, limits)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
