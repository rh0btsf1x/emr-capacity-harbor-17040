#!/usr/bin/env python3
"""Full repository audit.

Verifies, in order: starter substance (module count, effective LOC, AST
reachability with zero orphans, no stubs), Dockerfile non-leakage, pinned
permissive dependencies, SHA256SUMS, milestone DAG shape, then behaviour:
untouched starter must FAIL the verifier, reference and alternative
patches must PASS, negative controls must be rejected and the mutation
kill rate must be at least 90 percent.

Use --quick to skip the negative-control and mutation subprocesses.
Use --write-sums to (re)generate SHA256SUMS before verifying it.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IGNORE = shutil.ignore_patterns(".git", "__pycache__", "*.pyc",
                                ".solution_applied")
SUM_EXCLUDED_DIRS = {".git", "__pycache__"}
SUM_EXCLUDED_FILES = {"SHA256SUMS", ".solution_applied"}


def effective_loc(path: Path) -> int:
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    docstring_lines = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(
                    getattr(body[0], "value", None), ast.Constant) and \
                    isinstance(body[0].value.value, str):
                for line_no in range(body[0].lineno, body[0].end_lineno + 1):
                    docstring_lines.add(line_no)
    count = 0
    for line_no, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line_no in docstring_lines:
            continue
        count += 1
    return count


def module_graph() -> tuple[set[str], dict[str, set[str]]]:
    modules = {}
    for path in sorted((ROOT / "emr_platform").glob("*.py")):
        modules[path.stem] = path
    graph: dict[str, set[str]] = {name: set() for name in modules}
    for name, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.ImportFrom) and node.level >= 1:
                if node.module:
                    targets.append(node.module.split(".")[0])
                else:
                    targets.extend(alias.name.split(".")[0]
                                   for alias in node.names)
            elif isinstance(node, ast.Import):
                targets.extend(alias.name.split(".")[0]
                               for alias in node.names)
            for target in targets:
                if target in modules and target != name:
                    graph[name].add(target)
    return set(modules), graph


def reachable_modules() -> tuple[set[str], set[str]]:
    modules, graph = module_graph()
    seen: set[str] = set()
    stack = ["cli", "api_server", "__init__"]
    while stack:
        current = stack.pop()
        if current in seen or current not in modules:
            continue
        seen.add(current)
        stack.extend(graph.get(current, set()))
    return modules, seen


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def summed_files() -> list[Path]:
    files = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in SUM_EXCLUDED_DIRS for part in rel.parts):
            continue
        if rel.name in SUM_EXCLUDED_FILES or path.suffix == ".pyc":
            continue
        files.append(path)
    return files


def write_sums() -> int:
    lines = [f"{sha256_of(path)}  {path.relative_to(ROOT).as_posix()}"
             for path in summed_files()]
    (ROOT / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


def verify_sums() -> tuple[bool, str]:
    sums_path = ROOT / "SHA256SUMS"
    if not sums_path.exists():
        return False, "SHA256SUMS missing"
    recorded = {}
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, _, rel = line.partition("  ")
        recorded[rel.strip()] = digest.strip()
    current = {path.relative_to(ROOT).as_posix(): sha256_of(path)
               for path in summed_files()}
    if recorded == current:
        return True, f"{len(current)} files match"
    missing = sorted(set(current) - set(recorded))
    extra = sorted(set(recorded) - set(current))
    changed = sorted(k for k in set(current) & set(recorded)
                     if current[k] != recorded[k])
    return False, f"missing={missing} extra={extra} changed={changed}"


def run_tests_in(tree: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=tree, capture_output=True, text=True, timeout=600)


def behaviour_checks() -> dict:
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        nop = base / "nop"
        shutil.copytree(ROOT, nop, ignore=IGNORE)
        proc = run_tests_in(nop)
        results["nop_starter_fails"] = proc.returncode != 0
        results["nop_tail"] = [
            re.sub(r" in [0-9.]+s", "", line)
            for line in (proc.stderr or "").strip().splitlines()[-2:]]
        for label, patch in (("reference", "solution/reference.patch"),
                             ("alternative", "solution/alt_impl.patch")):
            tree = base / label
            shutil.copytree(ROOT, tree, ignore=IGNORE)
            apply_proc = subprocess.run(
                [sys.executable, "solution/apply_patch.py", patch],
                cwd=tree, capture_output=True, text=True, timeout=120)
            if apply_proc.returncode != 0:
                results[f"{label}_passes"] = False
                results[f"{label}_error"] = apply_proc.stderr[-400:]
                continue
            proc = run_tests_in(tree)
            results[f"{label}_passes"] = proc.returncode == 0
            results[f"{label}_tail"] = [
                re.sub(r" in [0-9.]+s", "", line)
                for line in (proc.stderr or "").strip().splitlines()[-2:]]
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true",
                        help="skip negative controls and mutants")
    parser.add_argument("--write-sums", action="store_true",
                        help="regenerate SHA256SUMS first")
    args = parser.parse_args()

    checks: dict[str, bool] = {}
    details: dict = {}

    if args.write_sums:
        details["sha256sums_written"] = write_sums()

    business_files = [p for p in sorted((ROOT / "emr_platform").glob("*.py"))
                      if p.name != "__init__.py"]
    loc_by_file = {p.name: effective_loc(p) for p in business_files}
    total_loc = sum(loc_by_file.values())
    details["business_modules"] = len(business_files)
    details["effective_business_loc"] = total_loc
    details["loc_by_file"] = loc_by_file
    checks["module_count_14_to_17"] = 14 <= len(business_files) <= 17
    checks["effective_loc_at_least_1400"] = total_loc >= 1400

    modules, reachable = reachable_modules()
    orphans = sorted(modules - reachable)
    details["orphan_modules"] = orphans
    checks["zero_orphan_modules"] = not orphans

    stub_hits = []
    for path in business_files:
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                body = [n for n in node.body
                        if not (isinstance(n, ast.Expr) and isinstance(
                            getattr(n, "value", None), ast.Constant)
                            and isinstance(n.value.value, str))]
                if len(body) == 1 and isinstance(body[0], ast.Pass):
                    stub_hits.append(f"{path.name}:{node.name}")
        for pattern in ("NotImplemented" + "Error", "TODO" + ": stub", "FIXME" + ": stub"):
            if pattern in text:
                stub_hits.append(f"{path.name}:{pattern}")
    details["stub_hits"] = stub_hits
    checks["zero_stubs"] = not stub_hits

    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    leaked = [token for token in ("COPY tests", "COPY solution",
                                  "COPY checkpoints", "COPY audit", "COPY . ")
              if token in dockerfile]
    details["dockerfile_leak_tokens"] = leaked
    checks["dockerfile_non_leakage"] = not leaked
    checks["dockerfile_pinned_python"] = \
        "python:3.12.7-slim-bookworm" in dockerfile

    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    checks["compose_internal_network"] = "internal: true" in compose
    checks["compose_pinned_postgres"] = "postgres:16.4-alpine" in compose
    checks["compose_pinned_redis"] = "redis:7.2-alpine" in compose
    checks["compose_live_verify"] = "REQUIRE_LIVE_INFRA" in compose

    lock_lines = [line.strip() for line in
                  (ROOT / "requirements.lock").read_text().splitlines()
                  if line.strip()]
    details["requirements_lock"] = lock_lines
    checks["requirements_pinned_permissive_only"] = lock_lines == [
        "pg8000==1.31.2", "redis==5.2.1"]

    test_count = 0
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        test_count += sum(
            1 for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name.startswith("test_"))
    details["test_count"] = test_count
    checks["at_least_45_tests"] = test_count >= 45

    dag = json.loads((ROOT / "milestones" / "DAG.json").read_text())
    milestone_ids = [m["id"] for m in dag["milestones"]]
    deps_ok = all(dep in milestone_ids
                  for m in dag["milestones"] for dep in m["depends_on"])
    checkpoints_ok = all(
        (ROOT / m["checkpoint_dir"] / "verify.sh").exists()
        for m in dag["milestones"])
    details["milestones"] = milestone_ids
    checks["milestone_dag_shape"] = deps_ok and checkpoints_ok and \
        len(milestone_ids) == 4

    sums_ok, sums_detail = verify_sums()
    details["sha256sums"] = sums_detail
    checks["sha256sums_match"] = sums_ok

    behaviour = behaviour_checks()
    details["behaviour"] = behaviour
    checks["nop_starter_fails"] = bool(behaviour.get("nop_starter_fails"))
    checks["reference_passes"] = bool(behaviour.get("reference_passes"))
    checks["alternative_passes"] = bool(behaviour.get("alternative_passes"))

    if not args.quick:
        for label, script in (
                ("negative_controls_rejected",
                 "audit/run_negative_controls.py"),
                ("mutation_kill_rate_at_least_90",
                 "audit/run_mutants.py")):
            proc = subprocess.run([sys.executable, script], cwd=ROOT,
                                  capture_output=True, text=True,
                                  timeout=900)
            checks[label] = proc.returncode == 0
            details[label + "_tail"] = proc.stdout.strip().splitlines()[-6:]

    ok = all(checks.values())
    print(json.dumps({"ok": ok, "checks": checks, "details": details},
                     indent=2, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
