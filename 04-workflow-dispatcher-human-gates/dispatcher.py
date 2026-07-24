"""Invoke a workflow's stages via subprocess.

Each workflow folder contains numbered stage subfolders (01_, 02_, ...).
The dispatcher runs them in order, captures the STAGE_RESULT line, and
translates exit codes:

    0 ok        -> continue to next stage
    2 skipped   -> continue (idempotent or nothing-to-do)
    3 partial   -> continue but mark workflow as partial
    1 failed    -> stop the workflow, mark as failed
    4 paused    -> propagate up; caller must halt
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

# `frontmatter` (YAML frontmatter parsing, used to read a workflow's CONTEXT.md config)
# and `paths` (repo-root path constants, e.g. paths.WORKFLOWS) are omitted sibling
# modules — not included in this excerpt.

_STAGE_DIR_RE = re.compile(r"^\d{2}_")
_RESULT_LINE_RE = re.compile(r"^STAGE_RESULT\b")
DEFAULT_STAGE_TIMEOUT = 30 * 60   # 30 minutes


@dataclass
class StageOutcome:
    stage: str
    rc: int
    status: str
    duration_ms: int
    outputs: list[str] = field(default_factory=list)
    stderr_tail: str = ""


@dataclass
class WorkflowOutcome:
    workflow: str
    status: str                  # ok | partial | failed | paused | not-built
    stages: list[StageOutcome] = field(default_factory=list)
    duration_ms: int = 0
    notes: str = ""


def workflow_dir(workflow: str) -> Path:
    return paths.WORKFLOWS / workflow


def stage_dirs(workflow: str) -> list[Path]:
    wd = workflow_dir(workflow)
    if not wd.is_dir():
        return []
    manifest = wd / ".stage-order"
    if manifest.is_file():
        ordered: list[Path] = []
        for raw in manifest.read_text(encoding="utf-8").splitlines():
            name = raw.strip()
            if not name or name.startswith("#"):
                continue
            cand = wd / name
            if cand.is_dir():
                ordered.append(cand)
        if ordered:
            return ordered
    return sorted(p for p in wd.iterdir() if p.is_dir() and _STAGE_DIR_RE.match(p.name))


def workflow_timeout(workflow: str, default: int = DEFAULT_STAGE_TIMEOUT) -> int:
    """Look up `timeout_seconds:` in the workflow's top-level CONTEXT.md frontmatter."""
    ctx = workflow_dir(workflow) / "CONTEXT.md"
    if not ctx.exists():
        return default
    fm = frontmatter.read(ctx).fm
    return int(fm.get("timeout_seconds", default))


def invoke(workflow: str, *, dry_run: bool = False, env: dict | None = None,
           per_stage_timeout: int | None = None) -> WorkflowOutcome:
    timeout = per_stage_timeout or workflow_timeout(workflow)
    stages = stage_dirs(workflow)
    if not stages:
        return WorkflowOutcome(workflow=workflow, status="not-built",
                               notes="no numbered stage subfolders")

    outcomes: list[StageOutcome] = []
    overall = "ok"
    total_ms = 0

    for stage in stages:
        if dry_run:
            outcomes.append(StageOutcome(stage=stage.name, rc=0, status="dry-run", duration_ms=0))
            continue
        outcome = _run_stage(stage, timeout=timeout, env=env)
        outcomes.append(outcome)
        total_ms += outcome.duration_ms

        if outcome.status == "paused":
            overall = "paused"
            break
        if outcome.status == "failed":
            overall = "failed"
            break
        if outcome.status == "partial":
            overall = "partial" if overall == "ok" else overall

    return WorkflowOutcome(workflow=workflow, status=overall, stages=outcomes, duration_ms=total_ms)


def _run_stage(stage_dir: Path, *, timeout: int, env: dict | None) -> StageOutcome:
    runner = _resolve_runner(stage_dir)
    if runner is None:
        return StageOutcome(stage=stage_dir.name, rc=127, status="not-built",
                            duration_ms=0, stderr_tail=f"no run.py or run.sh in {stage_dir}")
    cmd = runner
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    try:
        cp = subprocess.run(cmd, cwd=stage_dir, env=full_env,
                            capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        return StageOutcome(stage=stage_dir.name, rc=124, status="failed",
                            duration_ms=timeout * 1000,
                            stderr_tail=f"timeout after {timeout}s\n{(e.stderr or '')[-400:]}")
    rc = cp.returncode
    status, duration_ms, outputs = _parse_result_line(cp.stdout)
    if not status:
        status = _status_from_rc(rc)
    return StageOutcome(
        stage=stage_dir.name, rc=rc, status=status,
        duration_ms=duration_ms, outputs=outputs,
        stderr_tail=cp.stderr[-400:] if cp.stderr else "",
    )


def _resolve_runner(stage_dir: Path) -> list[str] | None:
    py = stage_dir / "run.py"
    if py.exists():
        return ["python3", str(py)]
    sh = stage_dir / "run.sh"
    if sh.exists():
        return ["bash", str(sh)]
    return None


def _parse_result_line(stdout: str) -> tuple[str, int, list[str]]:
    for line in stdout.splitlines():
        if _RESULT_LINE_RE.match(line):
            fields = dict(part.split("=", 1) for part in line.split() if "=" in part)
            outs = [o for o in fields.get("outputs", "").split(",") if o]
            return fields.get("status", ""), int(fields.get("duration_ms", "0") or 0), outs
    return "", 0, []


def _status_from_rc(rc: int) -> str:
    return {0: "ok", 2: "skipped", 3: "partial", 4: "paused"}.get(rc, "failed")


def _cli() -> int:
    import argparse
    p = argparse.ArgumentParser(prog="dispatcher", description="Invoke a Fridai workflow.")
    p.add_argument("workflow", help="workflow folder name under _workflows/")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    outcome = invoke(args.workflow, dry_run=args.dry_run)
    print(f"WORKFLOW_RESULT workflow={outcome.workflow} status={outcome.status} "
          f"stages={len(outcome.stages)} duration_ms={outcome.duration_ms}")
    for s in outcome.stages:
        print(f"  - {s.stage}: {s.status} (rc={s.rc}, {s.duration_ms}ms)")
        if s.stderr_tail:
            for line in s.stderr_tail.splitlines()[-3:]:
                print(f"      stderr: {line}")
    return {"ok": 0, "skipped": 0, "partial": 0, "paused": 4, "failed": 1, "not-built": 1}.get(outcome.status, 1)


if __name__ == "__main__":
    import sys
    sys.exit(_cli())
