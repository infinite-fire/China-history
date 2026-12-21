#!/usr/bin/env python3
"""Deliver a change and report persisted workflow state as JSON."""
import argparse
import json
from pathlib import Path
import sys

from harness_io import HarnessError, Storage, read_json
from harness_release import release
from harness_workflow import WORKFLOW_PATH, Workflow


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--project", type=Path, default=Path.cwd())
    commands = cli.add_subparsers(dest="command", required=True)
    for name in ("init", "status", "brief", "check", "advance", "reject", "block", "scope-block", "rewind", "release"):
        command = commands.add_parser(name)
        command.add_argument("change")
        if name == "init":
            command.add_argument("--profile", choices=tuple(read_json(WORKFLOW_PATH)["profiles"]),
                                 default="standard")
            command.add_argument("--risk", choices=("low", "normal", "high"), default="low")
            command.add_argument("--request")
        if name in ("advance", "reject", "block", "scope-block"):
            command.add_argument("--role", required=True)
            command.add_argument("--expect-stage")
        if name in ("reject", "rewind", "block"):
            command.add_argument("--reason", required=True)
        if name == "reject":
            command.add_argument("--owner", required=True)
        if name == "rewind":
            command.add_argument("--to", required=True)
        if name in ("release", "advance"):
            command.add_argument("--environment", choices=("staging", "production"),
                                 default="staging" if name == "release" else None)
    return cli


def main():
    args = parser().parse_args()
    try:
        storage = Storage(args.project, args.change)
        with storage.lock():
            workflow = Workflow(storage)
            if args.command == "init":
                workflow.init(args.profile, args.risk, args.request)
            else:
                workflow.load()

            expected = getattr(args, "expect_stage", None)
            if expected and workflow.state["stage"] != expected:
                raise HarnessError(f"Stage changed during execution. Expected {expected}, "
                                   f"found {workflow.state['stage']}")

            code = 0
            if args.command == "advance":
                code = workflow.advance(args.role, args.environment)
            elif args.command == "block":
                workflow.authorize(args.role)
                workflow.record("BLOCKED", role=args.role, reason=args.reason)
            elif args.command == "scope-block":
                workflow.block_scope(args.role, json.load(sys.stdin))
            elif args.command == "reject":
                workflow.reject(args.role, args.owner, args.reason)
            elif args.command == "rewind":
                workflow.reset(args.to, args.reason)
            elif args.command == "release":
                code = release(workflow, args.environment)
            if args.command == "brief":
                result = workflow.brief()
            elif args.command == "check":
                result = workflow.check_release_readiness()
            else:
                result = workflow.state
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return code
    except (HarnessError, OSError, ValueError) as error:
        print(f"harness: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
