"""Typed entry point for fail-closed workflow provenance lock verification."""

from __future__ import annotations

from typing import Any

import httpx
from dcc_mcp_core.skill import run_main, skill_entry, skill_error, skill_success

from dcc_mcp_comfyui._env import (
    resolve_comfyui_custom_nodes_dir,
    resolve_comfyui_models_dir,
    resolve_comfyui_workflow_dir,
)
from dcc_mcp_comfyui.bridge import MAX_CATALOG_ITEMS, ComfyUINotAvailableError, ComfyUIWorkflowError
from dcc_mcp_comfyui.skill_runtime import connected_bridge
from dcc_mcp_comfyui.workflow_store import verify_lock


@skill_entry
def main(
    name: str,
    check_live: bool = True,
) -> dict:
    workflow_dir = resolve_comfyui_workflow_dir()
    models_dir = resolve_comfyui_models_dir()
    custom_nodes_dir = resolve_comfyui_custom_nodes_dir()

    object_info: dict[str, Any] | None = None
    runtime_status: dict[str, Any] | None = None
    folder_models: dict[str, list[str]] | None = None
    if check_live:
        with connected_bridge() as bridge:
            object_info = bridge.get_object_info()
            try:
                runtime_status = bridge.get_runtime_status()
            except (ComfyUIWorkflowError, ComfyUINotAvailableError, httpx.HTTPError, OSError):
                runtime_status = None
            try:
                folders = bridge.list_model_folders()
            except (ComfyUIWorkflowError, ComfyUINotAvailableError, httpx.HTTPError, OSError):
                folders = []
            folder_models = {}
            for folder in folders:
                try:
                    folder_models[folder] = bridge.list_models(folder, limit=MAX_CATALOG_ITEMS)
                except (ComfyUIWorkflowError, ComfyUINotAvailableError, httpx.HTTPError, OSError):
                    continue

    report = verify_lock(
        workflow_dir,
        name,
        models_root=models_dir,
        custom_nodes_root=custom_nodes_dir,
        object_info=object_info,
        runtime_status=runtime_status,
        folder_models=folder_models,
        check_live=check_live,
    )
    if not report["lock_valid"]:
        return skill_error(
            f"Workflow lock verification failed for '{report['name']}' ({len(report['drifts'])} drift item(s)).",
            "; ".join(item["message"] for item in report["drifts"]) or "lock drift detected",
            **report,
        )
    return skill_success(
        f"Workflow lock verified for '{report['name']}'.",
        verified=True,
        postcondition={
            "method": "workflow_lock_verify",
            "checked_live": bool(check_live),
            "workflow_sha256": report["workflow_sha256"],
        },
        **report,
    )


if __name__ == "__main__":
    run_main(main)
