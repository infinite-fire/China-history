"""Publish the verified artifact and journal retryable external operations."""
from uuid import uuid4

from harness_io import HarnessError, atomic_json, inside, read_json, require, sha256, verify_document


def ensure_environment_available(workflow):
    storage = workflow.storage
    for path in storage.state_path.parent.glob("*.json"):
        if path == storage.state_path:
            continue
        other = read_json(path)
        if other.get("pending") or other["stage"] == "observe":
            raise ValueError(f"Resolve the active release for {other['id']} first")


def release(workflow, target):
    state = workflow.state
    storage = workflow.storage
    config = workflow.config
    require(state["stage"] == "release", "This change is not at the release stage")
    ensure_environment_available(workflow)
    environment = config.get("environment")
    require(environment in ("staging", "production"), "Configure environment: staging or production")
    require(target == environment, f"Release target must be explicitly selected: {environment}")
    if not state.get("pending"):
        approved = workflow.check_release_readiness()
        for action in ("deploy", "verify", "observe", "rollback"):
            workflow.command(action)
        state["pending"] = {
            "id": f"{state['id']}-{uuid4().hex}",
            "environment": environment,
            "artifact": approved["artifact"],
            "digest": approved["digest"],
            "config": sha256(storage.config_path),
            "step": "deploy",
            "materials": approved["materials"],
            "checks": [],
        }
        workflow.save()
    pending = state["pending"]
    require(pending["environment"] == target, "Target differs from the pending release")
    if pending["step"] == "deploy":
        journal(workflow, pending, "deploy")
    if pending["step"] == "verify":
        journal(workflow, pending, "verify")

    if pending["step"] == "rollback":
        return rollback(workflow, pending, observing=False)

    completed = pending.copy()
    completed.pop("step")
    state["release"] = completed
    del state["pending"]
    workflow.complete(pending["materials"], release=completed)
    return 0


def check_artifact(workflow, entry):
    storage = workflow.storage
    artifact = inside(storage.project, entry["artifact"])
    require(artifact.is_file() and sha256(artifact) == entry["digest"],
            "Verified artifact is missing or has changed")
    return artifact


def execute(workflow, pending, action):
    require(sha256(workflow.storage.config_path) == pending["config"],
            "Project configuration changed during release. Restore the pinned configuration to resume.")
    if action == "rollback":
        artifact = inside(workflow.storage.project, pending["artifact"])
    else:
        artifact = check_artifact(workflow, pending)
    env = {
        "HARNESS_ARTIFACT": str(artifact),
        "HARNESS_DIGEST": pending["digest"],
        "HARNESS_RELEASE_ID": pending["id"],
        "HARNESS_CHANGE": workflow.state["id"],
        "HARNESS_ENVIRONMENT": pending["environment"],
    }
    return workflow.run(workflow.command(action), action, env)


def journal(workflow, pending, action):
    result = execute(workflow, pending, action)
    guard_candidate(workflow, result, pending["materials"])
    pending["checks"].append(result)
    next_step = {"deploy": "verify", "verify": "complete"}[action]
    pending["step"] = next_step if result["verdict"] == "PASS" else "rollback"
    workflow.save()


def observe(workflow, target):
    state = workflow.state
    pending = state["release"]
    require(target in (None, pending["environment"]), "Target differs from the active release")
    require(pending["environment"] != "production" or target == "production",
            "Observation may trigger rollback. Explicitly select --environment production.")
    if pending.get("step") == "rollback":
        return rollback(workflow, pending, observing=True)
    result = execute(workflow, pending, "observe")
    guard_candidate(workflow, result)
    pending["checks"].append(result)
    if result["verdict"] == "PASS":
        workflow.complete({}, observation=result)
        return 0
    pending["step"] = "rollback"
    workflow.save()
    return rollback(workflow, pending, observing=True)


def guard_candidate(workflow, result, materials=None):
    if result["verdict"] != "PASS":
        return
    try:
        current = workflow.checked_materials()
        require(materials is None or current == materials,
                "Current stage materials changed during release")
        workflow.accepted_candidate()
    except (HarnessError, OSError, ValueError) as error:
        result["verdict"] = "FAIL"
        result["guard_failure"] = str(error)


def rollback(workflow, pending, observing):
    result = execute(workflow, pending, "rollback")
    pending["checks"].append(result)
    if result["verdict"] != "PASS":
        workflow.record("BLOCKED", reason="Rollback failed; retry the same command",
                        release=pending.copy())
        return 1
    workflow.state.pop("release" if observing else "pending")
    workflow.state["passed"].pop("release", None)
    workflow.state["stage"] = "release"
    workflow.record("ROLLED_BACK", release=pending.copy())
    return 1


def archive(workflow):
    state = workflow.state
    storage = workflow.storage
    workflow.checked_materials()
    release_info = state["release"]
    check_artifact(workflow, release_info)
    workflow.verify_logs(release_info["checks"])
    spec_paths = workflow.acceptance_plan()["spec"]
    specs = {name: verify_document(inside(storage.project, name)) for name in spec_paths}
    accepted = workflow.accepted_candidate()
    require(accepted["digest"] == release_info["digest"], "Release differs from acceptance")
    index_path = inside(storage.project, f"deliverables/_archive/{state['id']}/index.json")
    workflow.complete({}, save=False, archive=storage.relative(index_path))
    atomic_json(index_path, {
        "id": state["id"], "profile": state["profile"], "risk": state["risk"],
        "spec": specs, "acceptance": accepted, "release": release_info,
        "policy": state["policy"], "stages": state["passed"], "history": state["history"],
    })
    workflow.save()
    return 0
