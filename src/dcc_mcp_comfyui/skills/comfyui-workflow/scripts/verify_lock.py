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
from dcc_mcp_comfyui.workflow_store import (
    _FAILED_MODEL_LOCK_STATUSES,
    _RUNTIME_LOCK_FIELDS,
    load_lock_manifest,
    verify_lock,
)


@skill_entry
def main(
    name: str,
    check_live: bool = True,
) -> dict:
    workflow_dir = resolve_comfyui_workflow_dir()
    models_dir = resolve_comfyui_models_dir()
    custom_nodes_dir = resolve_comfyui_custom_nodes_dir()

    lock_data = load_lock_manifest(workflow_dir, name)
    need_object_info = bool(lock_data.get("node_modules"))
    locked_runtime = lock_data.get("comfyui_runtime")
    need_runtime_status = isinstance(locked_runtime, dict) and any(
        locked_runtime.get(field) is not None for field in _RUNTIME_LOCK_FIELDS
    )
    unhashed_folders = sorted(
        {
            entry["model_folder"]
            for entry in lock_data.get("models", [])
            if entry.get("sha256") is None
            and entry.get("hash_status") not in _FAILED_MODEL_LOCK_STATUSES
            and isinstance(entry.get("model_folder"), str)
            and entry["model_folder"].strip()
        }
    )

    object_info: dict[str, Any] | None = None
    runtime_status: dict[str, Any] | None = None
    folder_models: dict[str, list[str]] | None = None
    truncated_folders: set[str] = set()
    if check_live and (need_object_info or need_runtime_status or unhashed_folders):
        with connected_bridge() as bridge:
            if need_object_info:
                try:
                    object_info = bridge.get_object_info()
                except (ComfyUIWorkflowError, ComfyUINotAvailableError, httpx.HTTPError, OSError):
                    object_info = None
            if need_runtime_status:
                try:
                    runtime_status = bridge.get_runtime_status()
                except (ComfyUIWorkflowError, ComfyUINotAvailableError, httpx.HTTPError, OSError):
                    runtime_status = None
            if unhashed_folders:
                folder_models = {}
                for folder in unhashed_folders:
                    try:
                        models = bridge.list_models(folder, limit=MAX_CATALOG_ITEMS)
                    except (ComfyUIWorkflowError, ComfyUINotAvailableError, httpx.HTTPError, OSError):
                        continue
                    folder_models[folder] = models
                    if len(models) >= MAX_CATALOG_ITEMS:
                        truncated_folders.add(folder)

    report = verify_lock(
        workflow_dir,
        name,
        models_root=models_dir,
        custom_nodes_root=custom_nodes_dir,
        object_info=object_info,
        runtime_status=runtime_status,
        folder_models=folder_models,
        truncated_folders=truncated_folders,
        check_live=check_live,
    )
    if not report["lock_valid"]:
        return skill_error(
            f"Workflow lock verification failed for '{report['name']}' ({len(report['drifts'])} drift item(s)).",
            "; ".join(item["message"] for item in report["drifts"]) or "lock drift detected",
            **report,
        )
    fully_verified = len(report["unverified_checks"]) == 0
    message = (
        f"Workflow lock verified for '{report['name']}'."
        if fully_verified
        else (
            f"Workflow lock passed for '{report['name']}' with {len(report['unverified_checks'])} unverified check(s)."
        )
    )
    return skill_success(
        message,
        verified=fully_verified,
        postcondition={
            "method": "workflow_lock_verify",
            "checked_live": bool(check_live),
            "workflow_sha256": report["workflow_sha256"],
            "unverified_count": len(report["unverified_checks"]),
        },
        **report,
    )


if __name__ == "__main__":
    run_main(main)
