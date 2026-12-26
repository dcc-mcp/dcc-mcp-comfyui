"""Typed entry point for saving a workflow with a provenance lock manifest."""

from __future__ import annotations

from typing import Any

import httpx
from dcc_mcp_core.skill import run_main, skill_entry, skill_success

from dcc_mcp_comfyui._env import (
    resolve_comfyui_custom_nodes_dir,
    resolve_comfyui_models_dir,
    resolve_comfyui_workflow_dir,
)
from dcc_mcp_comfyui.bridge import ComfyUINotAvailableError, ComfyUIWorkflowError
from dcc_mcp_comfyui.skill_runtime import connected_bridge
from dcc_mcp_comfyui.workflow_store import save_workflow


@skill_entry
def main(
    name: str,
    workflow: dict[str, Any],
    overwrite: bool = False,
    dry_run: bool = False,
    query_live: bool = True,
) -> dict:
    workflow_dir = resolve_comfyui_workflow_dir()
    models_dir = resolve_comfyui_models_dir()
    custom_nodes_dir = resolve_comfyui_custom_nodes_dir()

    object_info: dict[str, Any] | None = None
    runtime_status: dict[str, Any] | None = None
    available_folders: list[str] | None = None
    if query_live:
        with connected_bridge() as bridge:
            object_info = bridge.get_object_info()
            try:
                runtime_status = bridge.get_runtime_status()
            except (ComfyUIWorkflowError, ComfyUINotAvailableError, httpx.HTTPError, OSError):
                runtime_status = None
            try:
                available_folders = bridge.list_model_folders()
            except (ComfyUIWorkflowError, ComfyUINotAvailableError, httpx.HTTPError, OSError):
                available_folders = None

    result = save_workflow(
        workflow_dir,
        name,
        workflow,
        overwrite=overwrite,
        dry_run=dry_run,
        models_root=models_dir,
        custom_nodes_root=custom_nodes_dir,
        object_info=object_info,
        runtime_status=runtime_status,
        available_folders=available_folders,
    )
    if dry_run:
        return skill_success(f"Dry-run completed for workflow '{result['name']}'.", **result)
    return skill_success(
        f"Saved workflow '{result['name']}' with verified provenance lock.",
        verified=bool(result["readback_verified"]),
        postcondition={
            "method": "file_sha256_readback",
            "workflow_file": result["workflow_file"],
            "lock_file": result["lock_file"],
            "workflow_sha256": result["lock"]["workflow_sha256"],
        },
        **result,
    )


if __name__ == "__main__":
    run_main(main)
