"""Typed entry point for structured static analysis of an API-format workflow."""

from __future__ import annotations

from typing import Any

from dcc_mcp_core.skill import run_main, skill_entry, skill_error, skill_success

from dcc_mcp_comfyui._env import resolve_comfyui_workflow_dir
from dcc_mcp_comfyui.workflow_store import analyze_workflow, get_workflow


@skill_entry
def main(
    workflow: dict[str, Any] | None = None,
    name: str | None = None,
) -> dict:
    if (workflow is None) == (name is None):
        return skill_error(
            "Invalid analyze_workflow arguments.",
            "Provide exactly one of 'workflow' or 'name'.",
        )

    source_name: str | None = None
    if name is not None:
        loaded = get_workflow(resolve_comfyui_workflow_dir(), name)
        target_workflow = loaded["workflow"]
        source_name = loaded["name"]
    else:
        assert workflow is not None
        target_workflow = workflow

    summary = analyze_workflow(target_workflow)
    return skill_success(
        f"Analyzed workflow with {summary['node_count']} node(s).",
        name=source_name,
        **summary,
    )


if __name__ == "__main__":
    run_main(main)
