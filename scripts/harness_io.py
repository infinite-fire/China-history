"""Local storage and trusted command execution for the delivery workflow."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import stat
from tempfile import NamedTemporaryFile
from uuid import uuid4


class HarnessError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise HarnessError(message)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_json(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                            delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def sha256(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(mode):
        return ["link", os.readlink(path)]
    if not stat.S_ISREG(mode):
        return ["special", str(mode)]
    return ["file", sha256(path), stat.S_IMODE(mode)]


def inside(root, name):
    require(isinstance(name, (str, Path)), "Expected a relative path")
    path = Path(name)
    require(not path.is_absolute() and ".." not in path.parts,
            f"Expected a project-relative path: {name}")
    resolved = (root / path).resolve()
    require(resolved.is_relative_to(root), f"Path escapes the project: {name}")
    return root / path


def verify_document(path, *, verdict=None):
    data = path.read_bytes() if path.is_file() else b""
    body = data.decode("utf-8")
    require(body.strip() and "<!-- harness: draft -->" not in body,
            f"Missing or draft stage document: {path}")
    if verdict is not None:
        lines = [line.rstrip() for line in body.splitlines() if line.strip()]
        verdict_index = 1 if lines[0].startswith("# ") else 0
        verdict_lines = [line.strip() for line in lines
                         if line.lstrip().casefold().startswith("verdict:")]
        expected = [f"Verdict: {verdict}"]
        require(lines[verdict_index:verdict_index + 1] == expected and verdict_lines == expected,
                f"{path.name} must begin with one 'Verdict: {verdict}' line, after an optional title")
    return hashlib.sha256(data).hexdigest()


class Storage:
    def __init__(self, project, change):
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", change),
                "Invalid change ID")
        self.project = project.resolve()
        self.change = change
        self.config_path = inside(self.project, "harness.json")
        self.runtime = inside(self.project, ".harness-runtime")
        self.state_path = inside(self.project, f".harness-runtime/state/{change}.json")
        self.change_dir = inside(self.project, f"changes/{change}")
        require(self.project.is_dir(), f"Project directory not found: {self.project}")

    @contextmanager
    def lock(self):
        self.runtime.mkdir(exist_ok=True)
        with inside(self.project, ".harness-runtime/workflow.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def relative(self, path):
        return path.relative_to(self.project).as_posix()

    def run(self, argv, label, extra=None, timeout=300):
        require(isinstance(argv, list) and argv and all(isinstance(arg, str) and
                arg for arg in argv), f"Missing or invalid command: {label}")
        require(type(timeout) is int and 0 < timeout <= 3600,
                "timeout_seconds must be an integer from 1 to 3600")
        log = inside(self.project, f".harness-runtime/logs/{self.change}/{label}-{uuid4().hex}.log")
        log.parent.mkdir(parents=True, exist_ok=True)
        status = "PASS"
        with log.open("xb") as stream:
            try:
                result = subprocess.run(argv, cwd=self.project, stdin=subprocess.DEVNULL,
                                        stdout=stream, stderr=subprocess.STDOUT,
                                        timeout=timeout, env=dict(os.environ, **(extra or {})))
                code = result.returncode
                status = "PASS" if code == 0 else "FAIL"
            except (OSError, subprocess.TimeoutExpired) as error:
                stream.write(f"\n{error}\n".encode())
                code = None
                status = "BLOCKED"
        return {"name": label, "verdict": status, "exit_code": code,
                "time": now(), "log": self.relative(log), "sha256": sha256(log)}
