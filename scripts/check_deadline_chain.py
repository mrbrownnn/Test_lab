#!/usr/bin/env python
"""Assert the deadline chain holds across Python config AND Terraform.

    llm_read_timeout < turn_deadline < worker_drain < cloud_run_timeout
                                                    < pubsub_ack_deadline

The first three links are validated inside the application at startup. The outer
two live in Terraform, in a different language, and nothing in Python can see
them — which is exactly how the original version of this system ended up with a
60-second call timeout inside a 45-second drain window and did not find out until
a rollout produced 504s.

So CI reads both sides and compares them. Run from the repo root:

    python scripts/check_deadline_chain.py

Exits non-zero with an explanation of which link broke.
"""

from __future__ import annotations

import itertools
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TERRAFORM = REPO / "infra" / "terraform"


def terraform_local(name: str) -> int:
    """Read a numeric ``local`` out of the Terraform source.

    Parsed from the source rather than from ``terraform output`` on purpose: this
    check has to run on every pull request, and requiring cloud credentials to
    run a config lint would mean it stops running.
    """
    for path in TERRAFORM.glob("*.tf"):
        match = re.search(
            rf"^\s*{re.escape(name)}\s*=\s*(\d+)\s*$",
            path.read_text(encoding="utf-8"),
            re.MULTILINE,
        )
        if match:
            return int(match.group(1))
    raise SystemExit(f"could not find Terraform local '{name}' in {TERRAFORM}")


def terraform_attribute(name: str) -> int:
    for path in TERRAFORM.glob("*.tf"):
        match = re.search(
            rf"^\s*{re.escape(name)}\s*=\s*(\d+)\s*$",
            path.read_text(encoding="utf-8"),
            re.MULTILINE,
        )
        if match:
            return int(match.group(1))
    raise SystemExit(f"could not find Terraform attribute '{name}'")


def main() -> int:
    sys.path[:0] = [
        str(REPO / "packages" / "coach_core"),
        str(REPO / "packages" / "coach_platform"),
    ]
    from coach_core.settings import CoreSettings
    from coach_platform.config import WorkerSettings

    core = CoreSettings()
    worker = WorkerSettings()

    links = [
        ("llm_read_timeout_s (core)", core.llm_read_timeout_s),
        ("turn_deadline_s (worker)", worker.turn_deadline_s),
        ("drain_timeout_s (worker)", worker.drain_timeout_s),
        ("worker_request_timeout_s (terraform)", terraform_local("worker_request_timeout_s")),
        ("ack_deadline_seconds (terraform)", terraform_attribute("ack_deadline_seconds")),
    ]

    # Terraform sets the worker's env vars from its own locals, so those two
    # numbers must agree with the Python defaults or the deployed process runs
    # with values nobody reviewed.
    mismatches = [
        f"  TURN_DEADLINE_S: terraform={terraform_local('turn_deadline_s')} "
        f"python default={worker.turn_deadline_s}"
        if terraform_local("turn_deadline_s") != worker.turn_deadline_s
        else "",
        f"  DRAIN_TIMEOUT_S: terraform={terraform_local('worker_drain_timeout_s')} "
        f"python default={worker.drain_timeout_s}"
        if terraform_local("worker_drain_timeout_s") != worker.drain_timeout_s
        else "",
    ]
    mismatches = [m for m in mismatches if m]

    failures = []
    for (lower_name, lower), (upper_name, upper) in itertools.pairwise(links):
        if not lower < upper:
            failures.append(f"  {lower_name}={lower} must be < {upper_name}={upper}")

    if failures or mismatches:
        print("Deadline chain is broken.\n", file=sys.stderr)
        if failures:
            print("Ordering:", file=sys.stderr)
            print("\n".join(failures), file=sys.stderr)
        if mismatches:
            print("\nTerraform and Python disagree:", file=sys.stderr)
            print("\n".join(mismatches), file=sys.stderr)
        print(
            "\nWhy this matters: a turn that cannot finish inside the drain "
            "window gets cut off mid-answer on every rollout, and a Pub/Sub ack "
            "deadline shorter than the turn redelivers work that is still "
            "running.",
            file=sys.stderr,
        )
        return 1

    print("Deadline chain OK:")
    for name, value in links:
        print(f"  {value:>6} s  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
