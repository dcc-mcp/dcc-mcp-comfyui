"""Typed entry point for listing workflows in the configured workflow store."""

from __future__ import annotations

from dcc_mcp_core.skill import run_main, skill_entry, skill_success

from dcc_mcp_comfyui._env import resolve_comfyui_workflow_dir
from dcc_mcp_comfyui.workflow_store import list_workflows


@skill_entry
def main(limit: int = 200) -> dict:
    workflow_dir = resolve_comfyui_workflow_dir()
    workflows = list_workflows(workflow_dir, limit=limit)
    return skill_success(
        f"Listed {len(workflows)} saved workflow(s).",
        count=len(workflows),
        workflows=workflows,
    )


if __name__ == "__main__":
    run_main(main)
