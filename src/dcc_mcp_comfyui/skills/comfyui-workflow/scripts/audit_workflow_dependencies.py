"""Typed entry point for read-only ComfyUI workflow dependency auditing."""

from __future__ import annotations

from typing import Any

from dcc_mcp_core.skill import run_main, skill_entry, skill_success

from dcc_mcp_comfyui._contracts import DEFAULT_MAX_CANDIDATES
from dcc_mcp_comfyui.skill_runtime import connected_bridge


@skill_entry
def main(
    workflow: dict[str, Any],
    max_candidates_per_missing: int = DEFAULT_MAX_CANDIDATES,
) -> dict:
    with connected_bridge() as bridge:
        audit = bridge.audit_workflow_dependencies(
            workflow,
            max_candidates_per_missing=max_candidates_per_missing,
        )
    state = "ready" if audit["ready"] else "found blockers"
    return skill_success(f"Workflow dependency audit {state}.", **audit)


if __name__ == "__main__":
    run_main(main)
