#!/usr/bin/env python3
"""Bridge a LoopForge run workspace into a repository-local Harness change.

The command is designed for a LoopForge command gate with repository scope:

    python3 adapters/loopforge/run_gate.py acceptance "$AGENTFLOW_WORKSPACE"

It does not run deployment commands.  The release-readiness mode reaches the
Harness release gate and checks its pinned candidate through ``verify.sh``.
"""
from __future__ import annotations

import argparse
import json
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile
import re


CHANGE_ID = "LF-RUN"
FULL_STAGES = (
    "clarification", "proposal", "impact", "requirements", "design", "readiness",
    "planning", "implementation", "integration", "acceptance", "review",
    "security-review", "business-acceptance", "release-preparation",
    "release-readiness", "release",
)
ARTIFACTS = {
    "request.md", "clarification.md", "clarification.json", "decisions.md", "proposal.md",
    "impact-analysis.md", "requirements.md", "spec-delta.md", "acceptance.json", "design.md",
    "readiness-review.md", "delivery-plan.md", "dev-log.md", "integration-report.md",
    "code-review.md", "security-review.md", "business-acceptance.md", "release-plan.md",
    "release-readiness.md",
}
REQUIRED_FOR_REQUIREMENTS = {
    "request.md", "clarification.md", "clarification.json", "proposal.md", "impact-analysis.md",
    "requirements.md", "spec-delta.md", "acceptance.json",
}
REQUIRED_FOR_READINESS = REQUIRED_FOR_REQUIREMENTS | {
    "design.md", "readiness-review.md",
}
REQUIRED_FOR_ACCEPTANCE = REQUIRED_FOR_REQUIREMENTS | {
    "design.md", "readiness-review.md", "delivery-plan.md", "dev-log.md", "integration-report.md",
}
REQUIRED_FOR_RELEASE = REQUIRED_FOR_ACCEPTANCE | {
    "code-review.md", "security-review.md", "business-acceptance.md", "release-plan.md",
    "release-readiness.md",
}


class GateError(Exception):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise GateError(message)


def json_file(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise GateError(f"Invalid JSON artifact {path.name}: {error}") from error
    require(isinstance(value, dict), f"JSON artifact {path.name} must be an object")
    return value


def cli(project: Path, *args: str) -> dict:
    command = [sys.executable, str(project / "scripts" / "harness.py"), "--project", str(project), *args]
    result = subprocess.run(command, text=True, capture_output=True)
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise GateError(f"Harness {' '.join(args)} failed: {detail}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise GateError(f"Harness returned invalid JSON for {' '.join(args)}") from error


def atomic_copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as incoming, NamedTemporaryFile(dir=target.parent, delete=False) as outgoing:
        temporary = Path(outgoing.name)
        try:
            shutil.copyfileobj(incoming, outgoing)
            outgoing.flush()
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def workspace_artifacts(workspace: Path) -> dict[str, Path]:
    root = (workspace / "harness").resolve()
    require(root.is_dir() and root.is_relative_to(workspace.resolve()),
            "LoopForge workspace must contain a regular harness/ artifact directory")
    output = {}
    for path in root.iterdir():
        if path.name not in ARTIFACTS:
            continue
        require(path.is_file() and not path.is_symlink(), f"Artifact must be a regular file: {path.name}")
        output[path.name] = path
    return output


def require_documents(artifacts: dict[str, Path], names: set[str]) -> None:
    missing = sorted(names - artifacts.keys())
    require(not missing, "Missing LoopForge artifacts: " + ", ".join(missing))
    for name in names:
        if name.endswith(".md"):
            text = artifacts[name].read_text(encoding="utf-8").strip()
            require(text and "<!-- harness: draft -->" not in text,
                    f"Artifact is empty or draft: {name}")


def validate_clarification(artifacts: dict[str, Path]) -> None:
    data = json_file(artifacts["clarification.json"])
    questions = data.get("open_questions")
    require(isinstance(questions, list) and not questions,
            "clarification.json must have an empty open_questions array")
    required = data.get("decision_required")
    require(type(required) is bool, "clarification.json must declare decision_required")
    if required:
        require("decisions.md" in artifacts,
                "decision_required is true. A trusted operator must add harness/decisions.md")


def validate_contract(project: Path) -> None:
    config_path = project / "harness.json"
    require(config_path.is_file(), "Selected repository needs harness.json")
    config = json_file(config_path)
    contract = config.get("loopforge")
    require(isinstance(contract, dict) and contract.get("real_contract") is True,
            "harness.json must opt in with loopforge.real_contract: true")
    require(config.get("environment") in ("staging", "production"),
            "harness.json must declare staging or production")
    for key in ("inputs", "verification_inputs", "build", "deploy", "verify", "rollback", "observe"):
        value = config.get(key)
        require(isinstance(value, list) and value, f"harness.json needs a non-empty {key} contract")
    require((project / "scripts" / "harness.py").is_file(), "Selected repository lacks scripts/harness.py")
    require((project / ".harness" / "hooks" / "verify.sh").is_file(),
            "Selected repository lacks .harness/hooks/verify.sh")


def sync_artifacts(project: Path, artifacts: dict[str, Path]) -> None:
    destination = project / "changes" / CHANGE_ID
    require(destination.resolve().is_relative_to(project) and
            not destination.is_symlink() and not destination.parent.is_symlink(),
            "Generated Harness change directory escapes the selected repository")
    destination.mkdir(parents=True, exist_ok=True)
    for name, source in artifacts.items():
        atomic_copy(source, destination / name)


def stage_role(project: Path, state: dict, expected: str) -> dict:
    require(state["stage"] == expected, f"Expected Harness stage {expected}, found {state['stage']}")
    brief = cli(project, "brief", CHANGE_ID)
    require(bool(brief["role"]), f"No LoopForge role for {expected}")
    return cli(project, "advance", CHANGE_ID, "--role", brief["role"], "--expect-stage", expected)


def initialize(project: Path) -> dict:
    state_path = project / ".harness-runtime" / "state" / f"{CHANGE_ID}.json"
    if not state_path.exists():
        return cli(project, "init", CHANGE_ID, "--profile", "full", "--risk", "normal")
    status = cli(project, "status", CHANGE_ID)
    require(status.get("profile") == "full", "LF-RUN must use the full Harness profile")
    return status


def advance_until(project: Path, state: dict, last_stage: str) -> dict:
    while state["stage"] != last_stage:
        require(state["stage"] in FULL_STAGES,
                f"Cannot advance unknown or finished Harness stage {state['stage']}")
        stage = state["stage"]
        state = stage_role(project, state, stage)
    return state


def work_inputs(project: Path, workspace: Path, required: set[str]) -> dict[str, Path]:
    try:
        validate_contract(project)
    except GateError as exc:
        raise GateError(f"[HARNESS_SETUP_MISSING] 仓库接入检查失败，{exc}") from exc
    artifacts = workspace_artifacts(workspace)
    require_documents(artifacts, required)
    validate_clarification(artifacts)
    return artifacts


def pinned_verification_is_intact(project: Path, state: dict) -> None:
    baseline = state["passed"].get("requirements", {}).get("verification_baseline", {})
    if not baseline:
        return
    config = json_file(project / "harness.json")
    paths = {path.relative_to(project).as_posix()
             for pattern in config["verification_inputs"]
             for path in project.glob(pattern) if path.is_file()} | {"harness.json"}
    require(paths == baseline.keys(), "The set of frozen verification files changed")
    for name, digest in baseline.items():
        path = (project / name).resolve()
        require(path.is_relative_to(project) and path.is_file() and sha256(path.read_bytes()).hexdigest() == digest,
                f"Frozen verification input changed: {name}. Restore it before continuing.")


def rewind_for_materials(project: Path, state: dict, artifacts: dict[str, Path], default: str) -> dict:
    pinned_verification_is_intact(project, state)
    current = FULL_STAGES.index(state["stage"])
    target = FULL_STAGES.index(default)
    for stage, outcome in state["passed"].items():
        for name, digest in outcome.get("files", {}).items():
            source = artifacts.get(Path(name).name)
            if source is None or sha256(source.read_bytes()).hexdigest() != digest:
                target = min(target, FULL_STAGES.index(stage))
    if target < current:
        return cli(project, "rewind", CHANGE_ID, "--to", FULL_STAGES[target],
                   "--reason", "LoopForge reran a verified phase")
    return state


def reviewed_inputs_are_intact(state: dict, artifacts: dict[str, Path], stages: tuple[str, ...]) -> None:
    """Refuse an unreviewed replacement before it can be copied into changes/."""
    for stage in stages:
        outcome = state.get("passed", {}).get(stage, {})
        for relative, digest in outcome.get("files", {}).items():
            name = Path(relative).name
            source = artifacts.get(name)
            require(source is not None and sha256(source.read_bytes()).hexdigest() == digest,
                    "[HARNESS_UPSTREAM_BLOCKED] 已评审的 " + name +
                    " 与当前工作区不一致，请退回责任阶段重新评审")


def no_explicit_delivery_blocker(plan: Path) -> None:
    text = plan.read_text(encoding="utf-8")
    blocked = re.search(
        r"(?im)(?:^[ \t]*(?:(?:verdict|status|状态|结论)[ \t]*[:：])?|[·|])"
        r"[ \t]*(?:BLOCKED|FAIL|REJECT|NO-GO)[ \t]*(?:$|[|])", text)
    if blocked is not None:
        raise GateError("[HARNESS_UPSTREAM_BLOCKED] delivery-plan.md 明确为 " +
                        blocked.group(0).strip() + "，先解除阻塞条件后再开始开发")


def requirements(project: Path, workspace: Path) -> dict:
    artifacts = work_inputs(project, workspace, REQUIRED_FOR_REQUIREMENTS)
    state = initialize(project)
    state = rewind_for_materials(project, state, artifacts, "requirements")
    sync_artifacts(project, artifacts)
    return advance_until(project, state, "design")


def readiness(project: Path, workspace: Path) -> dict:
    artifacts = work_inputs(project, workspace, REQUIRED_FOR_READINESS)
    state = initialize(project)
    require("requirements" in state["passed"],
            "Run the LoopForge requirements gate before the readiness gate")
    state = rewind_for_materials(project, state, artifacts, "design")
    require(FULL_STAGES.index(state["stage"]) >= FULL_STAGES.index("design"),
            "Upstream requirements changed. Rerun the requirements gate and its downstream nodes")
    sync_artifacts(project, artifacts)
    return advance_until(project, state, "planning")


def development(project: Path, workspace: Path) -> dict:
    """Fail closed before an agent is allowed to create the first RED test.

    The earlier requirements and readiness gates are the only code path that
    may freeze the verification baseline and approve the delivery plan.  A
    template cannot rely on a prompt to preserve that ordering.
    """
    artifacts = work_inputs(project, workspace, REQUIRED_FOR_READINESS | {"delivery-plan.md"})
    state = initialize(project)
    require("requirements" in state["passed"] and "readiness" in state["passed"],
            "[HARNESS_UPSTREAM_BLOCKED] 需求或就绪评审尚未通过，不能开始编写 RED 测试")
    reviewed_inputs_are_intact(state, artifacts, FULL_STAGES[:FULL_STAGES.index("implementation")])
    no_explicit_delivery_blocker(artifacts["delivery-plan.md"])
    stage = state["stage"]
    if stage == "planning":
        # The planner runs after the readiness gate. Only its new document
        # belongs here; upstream approvals and pinned files are immutable.
        sync_artifacts(project, {"delivery-plan.md": artifacts["delivery-plan.md"]})
        return stage_role(project, state, "planning")
    if stage == "implementation":
        return state
    require(stage in FULL_STAGES and FULL_STAGES.index(stage) > FULL_STAGES.index("implementation"),
            "[HARNESS_UPSTREAM_BLOCKED] 开发入口必须处于 planning 或其后续返工阶段，当前阶段为 " + stage)
    return cli(project, "rewind", CHANGE_ID, "--to", "implementation",
               "--reason", "LoopForge 开发节点因 RED 或下游验收返工而重跑")


def acceptance(project: Path, workspace: Path) -> dict:
    artifacts = work_inputs(project, workspace, REQUIRED_FOR_ACCEPTANCE)
    state = initialize(project)
    require("requirements" in state["passed"],
            "Run the LoopForge requirements gate to freeze the verification baseline before implementation")
    state = rewind_for_materials(project, state, artifacts, "implementation")
    require(FULL_STAGES.index(state["stage"]) >= FULL_STAGES.index("design"),
            "Upstream requirements changed. Rerun the requirements gate and its downstream nodes")
    sync_artifacts(project, artifacts)
    state = advance_until(project, state, "acceptance")
    return stage_role(project, state, "acceptance")


def release_readiness(project: Path, workspace: Path) -> dict:
    artifacts = work_inputs(project, workspace, REQUIRED_FOR_RELEASE)
    state = initialize(project)
    require(state["stage"] in ("review", "security-review", "business-acceptance",
                                 "release-preparation", "release-readiness", "release"),
            "Run the LoopForge acceptance gate successfully before release-readiness")
    state = rewind_for_materials(project, state, artifacts, "release")
    require(FULL_STAGES.index(state["stage"]) >= FULL_STAGES.index("review"),
            "Acceptance inputs changed. Rerun their gates before release-readiness")
    sync_artifacts(project, artifacts)
    state = advance_until(project, state, "release")
    hook = project / ".harness" / "hooks" / "verify.sh"
    verified = subprocess.run([str(hook), str(project), CHANGE_ID], text=True, capture_output=True)
    if verified.returncode:
        raise GateError("Release verification failed: " + (verified.stderr.strip() or verified.stdout.strip()))
    report = json.loads(verified.stdout)
    require(report.get("verdict") == "PASS", "Release verification did not return PASS")
    return {"state": state, "verification": report}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    handlers = {
        "requirements": requirements,
        "readiness": readiness,
        "development": development,
        "acceptance": acceptance,
        "release-readiness": release_readiness,
    }
    parser.add_argument("mode", choices=handlers)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        project = args.project.resolve()
        workspace = args.workspace.resolve()
        result = handlers[args.mode](project, workspace)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (GateError, OSError, json.JSONDecodeError) as error:
        message = str(error)
        if message.startswith("[HARNESS_"):
            prefix = ""
        elif isinstance(error, GateError):
            # Only a failed preflight blocks entry. A normal rejection must
            # follow the reviewing node's own retry or rework policy.
            prefix = "[HARNESS_UPSTREAM_BLOCKED] " if args.mode == "development" else ""
        else:
            prefix = "[HARNESS_SETUP_MISSING] "
        print(f"loopforge-gate: {prefix}{message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
