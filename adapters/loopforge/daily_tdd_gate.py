"""Run and attest the same unit test before and after implementation."""
import argparse
from fnmatch import fnmatchcase
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile
from uuid import uuid4


class GateError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise GateError(message)


def git(project, *args):
    result = subprocess.run(["git", *args], cwd=project, capture_output=True)
    require(result.returncode == 0, "Gate requires a Git checkout with a committed baseline")
    return result.stdout.decode()


def read_json(path):
    require(path.is_file() and not path.is_symlink(), f"Missing regular file: {path.name}")
    data = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(data, dict), f"Expected a JSON object: {path.name}")
    return data


def safe_path(root, filename):
    path = PurePosixPath(filename)
    target = root / filename
    require(not path.is_absolute() and ".." not in path.parts
            and target.resolve().is_relative_to(root) and not target.is_symlink(),
            f"Unexpected path: {filename}")
    return target


def hash_file(path):
    if path.is_file():
        return sha256(path.read_bytes()).hexdigest()
    require(not path.exists(), f"Expected a regular file: {path.name}")
    return None


def matches(path, patterns):
    return any(fnmatchcase(path, item) or fnmatchcase(path, item.replace("**/", ""))
               for item in patterns)


def string_list(value):
    return isinstance(value, list) and value and all(isinstance(item, str) and item for item in value)


def configuration(project, workspace):
    config_file = safe_path(project, "harness.json")
    settings = read_json(config_file).get("loopforge", {}).get("daily", {})
    require(isinstance(settings, dict), "Configure loopforge.daily in harness.json")
    for key in ("unit_test", "unit_test_globs", "source_globs"):
        require(string_list(settings.get(key)), f"Configure loopforge.daily.{key}")
    require(isinstance(settings.get("expected_failure_pattern"), str)
            and settings["expected_failure_pattern"], "Configure expected_failure_pattern")
    manifest_path = safe_path(workspace, "harness/daily/tdd.json")
    manifest = read_json(manifest_path)
    tests = manifest.get("test_files")
    args = manifest.get("args")
    require(string_list(tests) and len(set(tests)) == len(tests), "Declare distinct test_files")
    require(string_list(args) and all(arg.partition("::")[0] in tests for arg in args)
            and set(arg.partition("::")[0] for arg in args) == set(tests)
            and all(not arg.startswith("-") and "\n" not in arg for arg in args),
            "Only pass the declared test file paths or file::case selectors")
    for name in tests:
        require(matches(name, settings["unit_test_globs"])
                and not matches(name, settings["source_globs"])
                and safe_path(project, name).is_file(), f"Test file is outside the test scope: {name}")
    return settings, tests, args, hash_file(config_file), hash_file(manifest_path)


def changes(project, flow="daily"):
    tracked = git(project, "diff", "--no-renames", "--name-only", "-z", "HEAD", "--").split("\0")
    untracked = git(project, "ls-files", "--others", "--exclude-standard", "-z").split("\0")
    reserved = {
        "daily": (".harness-runtime/", "harness/daily/", "changes/LF-DAILY/"),
        # Full-flow agents exchange phase material under harness/ and LF-RUN;
        # ordinary repository paths remain subject to the same source guard.
        "full": (".harness-runtime/", "harness/", "changes/LF-RUN/"),
    }
    require(flow in reserved, f"Unknown TDD flow: {flow}")
    return {name for name in tracked + untracked if name and not name.startswith(
        reserved[flow])}


def state_path(project):
    return safe_path(project, ".harness-runtime/loopforge-daily/tdd.json")


def write_state(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def evidence(project, phase, settings, args):
    timeout = settings.get("timeout_seconds", 120)
    require(type(timeout) is int and 0 < timeout <= 3600, "Invalid TDD command timeout")
    destination = safe_path(
        project, f".harness-runtime/loopforge-daily/logs/{phase}-{uuid4().hex}.log"
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": os.pathsep.join(filter(None, (str(project), os.environ.get("PYTHONPATH"))))}
    with destination.open("xb") as log:
        completed = subprocess.run(
            [*settings["unit_test"], *args], cwd=project, env=env,
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, timeout=timeout,
        )
    return {"exit_code": completed.returncode, "log": destination.relative_to(project).as_posix(),
            "sha256": hash_file(destination)}


def test_hashes(project, tests):
    return {name: hash_file(safe_path(project, name)) for name in tests}


def source_hashes(project, settings, tests, flow="daily"):
    changed = changes(project, flow) - set(tests)
    require(all(matches(name, settings["source_globs"]) for name in changed),
            "Implementation changed files outside its source scope: " + ", ".join(sorted(changed)))
    return {name: hash_file(safe_path(project, name)) for name in sorted(changed)}


def head(project):
    return git(project, "rev-parse", "--verify", "HEAD").strip()


def requirements_pin(project, current, flow):
    if flow == "daily":
        workflow_state = safe_path(project, ".harness-runtime/state/LF-DAILY.json")
        if workflow_state.is_file():
            baseline = read_json(workflow_state)["passed"].get("requirements", {}).get("base_commit")
            require(baseline and baseline == current, "Git HEAD differs from the requirements baseline")
        return None
    require(flow == "full", f"Unknown TDD flow: {flow}")
    workflow_state = safe_path(project, ".harness-runtime/state/LF-RUN.json")
    workflow = read_json(workflow_state)
    requirements = workflow.get("passed", {}).get("requirements")
    require(workflow.get("id") == "LF-RUN" and workflow.get("profile") == "full"
            and isinstance(requirements, dict) and requirements.get("files"),
            "Full TDD requires the pinned LF-RUN requirements record")
    baseline = requirements.get("base_commit")
    require(not baseline or baseline == current, "Git HEAD differs from the requirements baseline")
    return sha256(json.dumps(requirements, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def red(project, workspace, flow="daily"):
    settings, tests, args, config_hash, manifest_hash = configuration(project, workspace)
    current = head(project)
    requirements_hash = requirements_pin(project, current, flow)
    checkpoint = state_path(project)
    if checkpoint.exists():
        _, _, _, previous = frozen(project, workspace, flow)
        if previous.get("green"):
            require_green(project, workspace, flow)
            return {"verdict": "RED", "reused": True, **previous["red"]}
    require(changes(project, flow) == set(tests), "RED permits only changes to the declared test files")
    hashes = test_hashes(project, tests)
    outcome = evidence(project, "red", settings, args)
    output = safe_path(project, outcome["log"]).read_text(encoding="utf-8", errors="replace")
    codes = settings.get("infra_failure_exit_codes", [2, 3, 4, 5, 126, 127])
    require(isinstance(codes, list) and all(type(code) is int for code in codes),
            "infra_failure_exit_codes must contain integer exit codes")
    infra = settings.get("infra_failure_pattern")
    require(outcome["exit_code"] > 0 and outcome["exit_code"] not in codes
            and not (infra and re.search(infra, output))
            and re.search(settings["expected_failure_pattern"], output),
            f"RED expected the configured assertion failure; inspect {outcome['log']}")
    require(changes(project, flow) == set(tests) and test_hashes(project, tests) == hashes
            and head(project) == current, "The RED command changed its inputs")
    write_state(checkpoint, {
        "workspace": str(workspace), "flow": flow, "head": current, "config_hash": config_hash,
        "manifest_hash": manifest_hash, "test_files": tests, "args": args,
        "test_hashes": hashes, "requirements_hash": requirements_hash, "red": outcome,
    })
    return {"verdict": "RED", **outcome}


def frozen(project, workspace, flow="daily"):
    settings, tests, args, config_hash, manifest_hash = configuration(project, workspace)
    state = read_json(state_path(project))
    require(state.get("flow", "daily") == flow and state["workspace"] == str(workspace)
            and state["head"] == head(project),
            "Run the RED stage in this checkout and workspace first")
    require(state.get("requirements_hash") == requirements_pin(project, state["head"], flow),
            "The pinned requirements record changed")
    require(state["config_hash"] == config_hash and state["manifest_hash"] == manifest_hash
            and state["test_files"] == tests and state["args"] == args
            and state["test_hashes"] == test_hashes(project, tests),
            "The RED test, command, or test configuration changed")
    require(hash_file(safe_path(project, state["red"]["log"])) == state["red"]["sha256"],
            "RED log missing or changed")
    return settings, tests, args, state


def green(project, workspace, flow="daily"):
    settings, tests, args, state = frozen(project, workspace, flow)
    snapshot = source_hashes(project, settings, tests, flow)
    require(snapshot, "GREEN requires implementation changes")
    outcome = evidence(project, "green", settings, args)
    require(outcome["exit_code"] == 0, f"GREEN test failed; inspect {outcome['log']}")
    frozen(project, workspace, flow)
    require(source_hashes(project, settings, tests, flow) == snapshot, "The GREEN command changed its inputs")
    state.update(green=outcome, source_hashes=snapshot)
    write_state(state_path(project), state)
    return {"verdict": "GREEN", **outcome}


def require_green(project, workspace, flow="daily"):
    settings, tests, _, state = frozen(project, workspace, flow)
    result = state.get("green")
    require(result and result["exit_code"] == 0
            and hash_file(safe_path(project, result["log"])) == result["sha256"]
            and source_hashes(project, settings, tests, flow) == state["source_hashes"],
            "GREEN evidence is missing or its candidate changed")
    return {"verdict": "GREEN", **result}


def main():
    actions = {"red": red, "green": green, "require-green": require_green, "verify": require_green}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=actions)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--flow", choices=("daily", "full"), default="daily")
    args = parser.parse_args()
    try:
        result = actions[args.phase](args.project.resolve(), args.workspace.resolve(), args.flow)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, re.error, subprocess.SubprocessError) as error:
        message = str(error)
        setup_problem = (
            "Configure ", "Missing regular file:", "Gate requires a Git checkout",
            "Expected a JSON object:", "Invalid TDD command timeout",
        )
        prefix = "[HARNESS_SETUP_MISSING] " if message.startswith(setup_problem) else ""
        print(f"daily-tdd: {prefix}{message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
