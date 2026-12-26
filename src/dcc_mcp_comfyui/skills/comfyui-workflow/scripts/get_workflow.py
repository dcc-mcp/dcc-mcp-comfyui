"""Typed entry point for reading one saved workflow by logical name."""

from __future__ import annotations

from dcc_mcp_core.skill import run_main, skill_entry, skill_success

from dcc_mcp_comfyui._env import resolve_comfyui_workflow_dir
from dcc_mcp_comfyui.workflow_store import get_workflow


@skill_entry
def main(name: str) -> dict:
    workflow_dir = resolve_comfyui_workflow_dir()
    result = get_workflow(workflow_dir, name)
    return skill_success(f"Loaded workflow '{result['name']}'.", **result)


if __name__ == "__main__":
    run_main(main)
