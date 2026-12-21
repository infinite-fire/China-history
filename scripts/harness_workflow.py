"""Workflow policy, candidate verification, and stage transitions."""
from pathlib import Path
import re
from uuid import uuid4

from harness_io import atomic_json, fingerprint, inside, now, read_json, require, sha256, verify_document
from harness_release import archive, check_artifact, observe


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".harness/workflows/delivery.json"
FULL_REVIEW_REPORTS = {
    "readiness": ("readiness-review.md", "APPROVE"),
    "review": ("code-review.md", "APPROVE"),
    "security-review": ("security-review.md", "APPROVE"),
    "business-acceptance": ("business-acceptance.md", "APPROVE"),
    "release-readiness": ("release-readiness.md", "GO"),
}


def policy_version():
    paths = [WORKFLOW_PATH, *sorted((ROOT / ".harness/rules").glob("*"))]
    return {path.relative_to(ROOT).as_posix(): sha256(path) for path in paths if path.is_file()}


class Workflow:
    def __init__(self, storage):
        self.storage = storage
        self.policy = read_json(WORKFLOW_PATH)
        self.config = read_json(storage.config_path)
        require(isinstance(self.config, dict), "harness.json must contain an object")
        self.state = None

    @property
    def stages(self):
        return self.policy["profiles"][self.state["profile"]]

    @property
    def rule(self):
        stage = self.state["stage"]
        overrides = self.policy.get("overrides", {}).get(self.state["profile"], {})
        return self.policy["stages"].get(stage, {}) | overrides.get(stage, {})

    def init(self, profile, risk, request):
        require(not self.storage.state_path.exists(), "Change already initialized")
        require(profile != "quick" or risk == "low", "Quick profile requires low risk")
        self.storage.change_dir.mkdir(parents=True, exist_ok=True)
        if request:
            with inside(self.storage.project, f"changes/{self.storage.change}/request.md").open(
                "x", encoding="utf-8"
            ) as stream:
                stream.write(request + "\n")
        self.state = {
            "id": self.storage.change, "profile": profile, "risk": risk,
            "policy": policy_version(), "stage": "proposal",
            "passed": {}, "history": [],
        }
        self.state["stage"] = self.stages[0]
        self.record("INITIALIZED")

    def load(self):
        require(self.storage.state_path.is_file(), "Change is not initialized")
        self.state = read_json(self.storage.state_path)
        require(self.state["policy"] == policy_version(),
                "Workflow or rules changed. Use the version that initialized this change.")

    def save(self):
        atomic_json(self.storage.state_path, self.state)

    def record(self, verdict, stage=None, *, save=True, **details):
        self.state["history"].append({
            "time": now(), "stage": stage or self.state["stage"], "verdict": verdict, **details
        })
        if save:
            self.save()

    def complete(self, files, *, save=True, **details):
        stage = self.state["stage"]
        self.state["passed"][stage] = {"files": files, **details}
        following = self.stages.index(stage) + 1
        self.state["stage"] = self.stages[following] if following < len(self.stages) else "done"
        self.record("PASS", stage=stage, save=save, **details)

    def authorize(self, role):
        require(self.rule.get("role") == role,
                f"Stage {self.state['stage']} requires role {self.rule.get('role', 'none')}")

    def reset(self, stage, reason, verdict="REWOUND", **details):
        previous = self.state["stage"]
        require(previous in self.stages and stage in self.stages and
                self.stages.index(stage) < self.stages.index(previous), "Invalid return stage")
        require(not self.state.get("pending") and not self.state.get("release"),
                "Resolve or archive the active release first")
        for invalidated in self.stages[self.stages.index(stage):]:
            self.state["passed"].pop(invalidated, None)
        self.state["stage"] = stage
        self.record(verdict, stage=previous, returned_to=stage, reason=reason, **details)

    def reject(self, role, owner, reason):
        self.authorize(role)
        targets = [stage for stage in self.rule.get("reject_to", [])
                   if stage in self.stages and self.policy["stages"][stage]["role"] == owner]
        require(len(targets) == 1, f"Cannot route from {self.state['stage']} to {owner}")
        self.reset(targets[0], reason, "REJECTED", role=role, owner=owner)

    def scope_violations(self):
        outstanding = []
        for name, expected in self.state.get("scope_restore", {}).items():
            path = self.storage.project / name
            if (not path.parent.resolve().is_relative_to(self.storage.project) or
                    fingerprint(path) != expected):
                outstanding.append(name)
        return outstanding

    def block_scope(self, role, expected):
        self.authorize(role)
        require(isinstance(expected, dict) and expected, "Provide original file fingerprints")
        for name in expected:
            path = Path(name)
            require(not path.is_absolute() and ".." not in path.parts, "Invalid RoleContract path")
        self.state.setdefault("scope_restore", {}).update(expected)
        self.record("BLOCKED", role=role, reason="RoleContract violations require restoration",
                    paths=sorted(expected))

    def checked_materials(self):
        require(self.state["policy"] == policy_version(), "Workflow or rules changed")
        violations = self.scope_violations()
        require(not violations, "Restore out-of-scope files: " + ", ".join(violations))
        self.state.pop("scope_restore", None)
        baseline = self.state["passed"].get("requirements", {}).get("verification_baseline")
        if baseline is not None:
            require(self.verification_baseline() == baseline,
                    "Verification inputs changed after requirements. Restore them or re-review requirements.")
        for stage, entry in self.state["passed"].items():
            for name, digest in entry["files"].items():
                require(verify_document(inside(self.storage.project, name)) == digest,
                        f"Material changed after {stage}: {name}. Rewind to {stage}.")
            self.verify_logs(entry.get("checks", []))
        return {
            name: verify_document(inside(self.storage.project, name))
            for name in self.brief()["files"]
        }

    def brief(self):
        rule = self.rule
        project = self.storage.project
        return {
            "id": self.state["id"], "stage": self.state["stage"], "role": rule.get("role"),
            "project": str(project), "profile": self.state["profile"], "risk": self.state["risk"],
            "files": [self.storage.relative(self.storage.change_dir / name)
                      for name in rule.get("files", [])],
            "allowed_rejections": {
                stage: self.policy["stages"][stage]["role"]
                for stage in rule.get("reject_to", []) if stage in self.stages
            },
            "last_event": self.state["history"][-1],
            "scope_violations": self.scope_violations(),
        }

    def acceptance_plan(self):
        path = inside(self.storage.project, f"changes/{self.storage.change}/acceptance.json")
        plan = read_json(path)
        require(isinstance(plan, dict) and not plan.get("draft"), "Complete the acceptance manifest first")
        checks = plan.get("checks")
        require(isinstance(checks, list) and checks, "Acceptance checks are required")
        ids = set()
        categories = set()
        required_categories = set()
        for check in checks:
            require(isinstance(check, dict), "Acceptance check must be an object")
            key = check.get("id")
            require(isinstance(key, str) and re.fullmatch(r"[A-Z][A-Z0-9_-]{0,63}", key)
                    and key not in ids, f"Invalid or duplicate acceptance ID: {key}")
            ids.add(key)
            require(check.get("class") in ("A", "B", "C", "D"), f"Invalid class: {key}")
            categories.add(check["class"])
            require(type(check.get("required")) is bool, f"Missing required flag: {key}")
            if check["required"]:
                required_categories.add(check["class"])
            else:
                reason = check.get("reason")
                require(isinstance(reason, str) and reason.strip(), f"N/A needs a reason: {key}")
        require(categories == {"A", "B", "C", "D"} and {"C", "D"} <= required_categories,
                "Cover A/B/C/D and require regression (C) and engineering validation (D)")
        for name in ("required_steps", "change_scope"):
            values = plan.get(name, [])
            require(isinstance(values, list) and all(isinstance(item, str) and item
                    for item in values) and len(set(values)) == len(values),
                    f"{name} must contain distinct strings")
        for name in plan.get("change_scope", []):
            require(not any(char in name for char in "*?[]"), "Use exact paths in change_scope")
            inside(self.storage.project, name)
        preflight = self.config.get("preflight", {})
        require(isinstance(preflight, dict), "preflight must contain a map of argv arrays")
        for name in plan.get("required_steps", []):
            require(re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name), f"Invalid step ID: {name}")
            self.validate_argv(preflight.get(name), f"preflight step {name}")
        specs = plan.get("spec")
        require(isinstance(specs, list) and all(
            isinstance(name, str) and name.startswith("specs/") and
            inside(self.storage.project, name).resolve().is_relative_to(
                self.storage.project / "specs"
            ) for name in specs), "spec must be an array of paths within specs/")
        return plan

    def input_files(self, key):
        patterns = self.config.get(key)
        require(isinstance(patterns, list) and patterns, f"Configure at least one {key} glob")
        files = {}
        project = self.storage.project
        for pattern in patterns:
            inside(project, pattern)
            matches = [path for path in project.glob(pattern) if path.is_file()]
            require(matches, f"Input glob matched no files: {pattern}")
            for path in matches:
                name = self.storage.relative(path)
                inside(project, name)
                require(not name.startswith((".harness-runtime/", "deliverables/_archive/", ".git/")),
                        f"Generated or Git path is not a valid input: {name}")
                files[name] = sha256(path)
        return files

    def verification_baseline(self):
        files = self.input_files("verification_inputs")
        files["harness.json"] = sha256(self.storage.config_path)
        return files

    def inputs(self, plan):
        files = self.input_files("inputs") | self.verification_baseline()
        project = self.storage.project
        for name in plan["spec"]:
            files[name] = verify_document(inside(project, name))
        return dict(sorted(files.items()))

    @staticmethod
    def validate_argv(argv, name):
        require(isinstance(argv, list) and argv and
                all(isinstance(item, str) and item for item in argv),
                f"Set {name} to a non-empty argv array in harness.json")
        return argv

    def command(self, name):
        return self.validate_argv(self.config.get(name), name)

    def run(self, argv, label, env=None):
        variables = {"HARNESS_CHANGE": self.storage.change, **(env or {})}
        return self.storage.run(argv, label, variables, self.config.get("timeout_seconds", 300))

    def acceptance(self, materials):
        plan = self.acceptance_plan()
        inputs = self.inputs(plan)
        config = self.config.get("acceptance", {})
        require(isinstance(config, dict), "acceptance must contain a map of argv arrays")
        commands = {
            check["id"]: self.validate_argv(
                config.get(check["id"], self.config.get("acceptance_runner")),
                f"acceptance command for {check['id']}")
            for check in plan["checks"] if check["required"]
        }

        checks = []
        for name in plan.get("required_steps", []):
            outcome = self.run(self.config["preflight"][name], f"step-{name}")
            checks.append(outcome)
            if outcome["verdict"] != "PASS":
                return self.check_failure(outcome["verdict"], checks, f"Required step failed: {name}")

        storage = self.storage
        candidate = inside(storage.project, f".harness-runtime/builds/{uuid4().hex}/artifact")
        candidate.parent.mkdir(parents=True)
        build = self.run(self.command("build"), "build", {"HARNESS_ARTIFACT": str(candidate)})
        if build["verdict"] != "PASS":
            return self.check_failure(build["verdict"], [*checks, build], "Build did not pass")
        require(candidate.is_file() and not candidate.is_symlink(),
                "Build did not create a regular file at HARNESS_ARTIFACT")
        digest = sha256(candidate)
        artifact = inside(storage.project, f".harness-runtime/artifacts/{digest}")
        artifact.parent.mkdir(parents=True, exist_ok=True)
        candidate.replace(artifact)
        candidate.parent.rmdir()

        for check in plan["checks"]:
            key = check["id"]
            if check["required"]:
                result = self.run(commands[key], key, {
                    "HARNESS_ARTIFACT": str(artifact), "HARNESS_DIGEST": digest,
                    "HARNESS_ACCEPTANCE_ID": key,
                })
            else:
                result = {"name": key, "verdict": "N/A", "reason": check["reason"]}
            checks.append({**result, "class": check["class"]})

        require(inputs == self.inputs(plan) and sha256(artifact) == digest,
                "Build or checks changed the inputs or artifact; rerun acceptance on stable inputs")
        require(self.checked_materials() == materials, "Acceptance materials changed during checks")
        verdicts = {check["verdict"] for check in checks}
        if "FAIL" in verdicts or "BLOCKED" in verdicts:
            verdict = "FAIL" if "FAIL" in verdicts else "BLOCKED"
            return self.check_failure(verdict, [build, *checks], "Acceptance did not pass")
        self.complete(materials, acceptance={
            "artifact": storage.relative(artifact), "digest": digest, "inputs": inputs,
            "build": build, "checks": checks,
        })
        return 0

    def check_failure(self, verdict, checks, reason):
        if verdict == "FAIL":
            self.reset("implementation", reason, verdict, checks=checks)
        else:
            self.record(verdict, reason=reason, checks=checks)
        return 1

    def accepted_candidate(self):
        accepted = self.state["passed"]["acceptance"]["acceptance"]
        require(self.inputs(self.acceptance_plan()) == accepted["inputs"],
                "Accepted inputs changed. Rewind to acceptance and validate again.")
        check_artifact(self, accepted)
        self.verify_logs([accepted["build"], *accepted["checks"]])
        return accepted

    def verify_logs(self, entries):
        for evidence in entries:
            if evidence["verdict"] != "N/A":
                log = inside(self.storage.project, evidence["log"])
                require(log.is_file() and sha256(log) == evidence["sha256"],
                        f"Execution evidence missing or changed: {evidence['name']}")

    def verify_full_review(self, stage, files):
        if self.state["profile"] != "full" or stage not in FULL_REVIEW_REPORTS:
            return
        name, verdict = FULL_REVIEW_REPORTS[stage]
        relative = self.storage.relative(self.storage.change_dir / name)
        require(relative in files, f"Missing reviewed document: {name}. Rewind to {stage}.")
        document = inside(self.storage.project, relative)
        require(verify_document(document, verdict=verdict) == files[relative],
                f"Reviewed document changed: {name}. Rewind to {stage}.")

    def check_release_readiness(self):
        require(self.state["stage"] == "release" and "review" in self.state["passed"],
                "A reviewed change at the release stage is required")
        materials = self.checked_materials()
        if self.state["profile"] == "full":
            for stage in FULL_REVIEW_REPORTS:
                review = self.state["passed"].get(stage, {})
                self.verify_full_review(stage, review.get("files", {}))
        acceptance = self.accepted_candidate()
        return {"id": self.state["id"], "stage": "release", "verdict": "PASS",
                "artifact": acceptance["artifact"], "digest": acceptance["digest"],
                "materials": materials}

    def clarification_inputs(self):
        storage = self.storage
        prefix = f"changes/{storage.change}"
        report = read_json(inside(storage.project, f"{prefix}/clarification.json"))
        require(isinstance(report, dict) and not report.get("draft") and type(report.get("decision_required")) is bool
                and isinstance(report.get("open_questions"), list),
                "Clarification must declare open_questions and decision_required")
        require(not report["open_questions"], "Resolve open business questions before proceeding")
        request = f"{prefix}/request.md"
        decisions = f"{prefix}/decisions.md"
        names = [request]
        if report["decision_required"] or inside(storage.project, decisions).is_file():
            names.append(decisions)
        return {name: verify_document(inside(storage.project, name)) for name in names}

    def external_business_acceptance(self, materials, role):
        environment = self.config.get("environment")
        if environment != "production" and "business_acceptance" not in self.config:
            self.complete(materials, role=role)
            return 0
        candidate = self.accepted_candidate()
        result = self.run(self.command("business_acceptance"), "business-acceptance", {
            "HARNESS_DIGEST": candidate["digest"], "HARNESS_ENVIRONMENT": environment,
        })
        if result["verdict"] != "PASS":
            self.record("BLOCKED", role=role, reason="External business acceptance required",
                        checks=[result])
            return 1
        require(self.checked_materials() == materials, "Business acceptance materials changed during checks")
        self.accepted_candidate()
        self.complete(materials, role=role, checks=[result])
        return 0

    def advance(self, role, target):
        self.authorize(role)
        stage = self.state["stage"]
        if stage == "observe":
            return observe(self, target)
        require(stage != "release", "Use the release command for deployment")
        if stage == "archive":
            return archive(self)

        materials = self.checked_materials()
        self.verify_full_review(stage, materials)
        if stage == "clarification":
            materials.update(self.clarification_inputs())
        if stage == "business-acceptance":
            return self.external_business_acceptance(materials, role)
        if stage == "requirements":
            self.acceptance_plan()
            self.complete(materials, role=role, verification_baseline=self.verification_baseline())
            return 0
        if stage == "acceptance":
            return self.acceptance(materials)
        if stage == "review":
            self.accepted_candidate()
        self.complete(materials, role=role)
        return 0
