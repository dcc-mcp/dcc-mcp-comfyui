"""Shared ComfyUI workflow contract-inspection helpers.

Used by both ``ComfyUIBridge`` (general workflow validation and dependency
preflight) and ``game_assets`` (curated recipe contract checking) to avoid
diverging node-contract semantics.
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

MAX_WORKFLOW_BYTES = 16 * 1024 * 1024
MAX_WORKFLOW_NODES = 4_096
DEFAULT_MAX_CANDIDATES = 5
MAX_CANDIDATES_PER_MISSING = 20

_MODEL_INPUT_FOLDERS: dict[str, str] = {
    "ckpt_name": "checkpoints",
    "lora_name": "loras",
    "vae_name": "vae",
    "unet_name": "diffusion_models",
    "clip_name": "text_encoders",
    "clip_name1": "text_encoders",
    "clip_name2": "text_encoders",
    "clip_name3": "text_encoders",
    "control_net_name": "controlnet",
    "style_model_name": "style_models",
    "upscale_model_name": "upscale_models",
    "bg_removal_name": "background_removal",
    "hypernetwork_name": "hypernetworks",
    "gligen_name": "gligen",
    "photomaker_model_name": "photomaker",
    "model_path": "diffusers",
}

_NODE_MODEL_FOLDERS: dict[tuple[str, str], str] = {
    ("CLIPVisionLoader", "clip_name"): "clip_vision",
    ("UpscaleModelLoader", "model_name"): "upscale_models",
    ("LoadMoGeModel", "model_name"): "geometry_estimation",
    ("LoadBackgroundRemovalModel", "bg_removal_name"): "background_removal",
    ("ControlNetLoader", "control_net_name"): "controlnet",
    ("DiffControlNetLoader", "control_net_name"): "controlnet",
    ("DiffusersLoader", "model_path"): "diffusers",
    ("ImageOnlyCheckpointLoader", "ckpt_name"): "checkpoints",
}

_FOLDER_ALIASES: dict[str, tuple[str, ...]] = {
    "diffusion_models": ("diffusion_models", "unet"),
    "text_encoders": ("text_encoders", "clip"),
}

_CLASS_NAME_HINTS: tuple[tuple[str, str], ...] = (
    ("clipvision", "clip_vision"),
    ("upscale", "upscale_models"),
    ("controlnet", "controlnet"),
    ("checkpoint", "checkpoints"),
    ("lora", "loras"),
    ("vae", "vae"),
    ("unet", "diffusion_models"),
    ("diffusion", "diffusion_models"),
    ("moge", "geometry_estimation"),
    ("backgroundremoval", "background_removal"),
    ("clip", "text_encoders"),
)

_MODEL_INPUT_NAMES = frozenset(_MODEL_INPUT_FOLDERS) | {"model_name"}


def check_workflow_shape(
    workflow: Any,
    *,
    max_nodes: int = MAX_WORKFLOW_NODES,
    max_bytes: int = MAX_WORKFLOW_BYTES,
) -> tuple[list[str], int]:
    """Validate top-level API-format workflow shape and size bounds.

    Returns ``(errors, node_count)``.
    """
    if not isinstance(workflow, dict):
        return ["Workflow must be a JSON object"], 0
    if not workflow:
        return ["Workflow must contain at least one API-format prompt node"], 0
    if "nodes" in workflow:
        return ["UI workflow format is not executable; export the workflow in API format"], 0
    node_count = len(workflow)
    if node_count > max_nodes:
        return [f"Workflow exceeds the {max_nodes}-node limit"], node_count
    try:
        encoded = json.dumps(workflow, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        return ["Workflow returned non-JSON data"], node_count
    if len(encoded) > max_bytes:
        return ["Workflow exceeds the bounded response size"], node_count
    return [], node_count


def extract_choices(spec: Sequence[Any]) -> list[Any] | None:
    """Return allowed combo options from a ComfyUI input specification."""
    if not spec:
        return None
    head = spec[0]
    if isinstance(head, list):
        return head
    if head == "COMBO" and len(spec) > 1 and isinstance(spec[1], dict):
        options = spec[1].get("options")
        return options if isinstance(options, list) else None
    if head == "COMFY_DYNAMICCOMBO_V3" and len(spec) > 1 and isinstance(spec[1], dict):
        options = spec[1].get("options", [])
        if isinstance(options, list) and all(isinstance(option, dict) and "key" in option for option in options):
            return [option["key"] for option in options]
    return None


def is_workflow_link(value: Any) -> bool:
    """Return True if ``value`` is an API-format ``[node_id, output_index]`` link."""
    return (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], (str, int))
        and not isinstance(value[0], bool)
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    )


def is_load_image_input(class_type: str, input_name: str) -> bool:
    """Return True for ``LoadImage.image``, whose options omit subfolder uploads."""
    return class_type == "LoadImage" and input_name == "image"


def is_model_input_name(class_type: str, input_name: str) -> bool:
    """Return True when ``(class_type, input_name)`` represents a model selector."""
    return (class_type, input_name) in _NODE_MODEL_FOLDERS or input_name in _MODEL_INPUT_NAMES


def resolve_model_folder(
    class_type: str,
    input_name: str,
    *,
    available_folders: Sequence[str] | None = None,
    explicit_directory: str | None = None,
) -> str | None:
    """Infer the ComfyUI ``/models/{folder}`` directory for a model input."""
    candidate = (
        explicit_directory or _NODE_MODEL_FOLDERS.get((class_type, input_name)) or _MODEL_INPUT_FOLDERS.get(input_name)
    )
    if candidate is None and input_name == "model_name":
        lowered = class_type.casefold()
        for hint, folder in _CLASS_NAME_HINTS:
            if hint in lowered:
                candidate = folder
                break
    if candidate is None:
        return None
    if available_folders:
        folder_set = set(available_folders)
        if candidate in folder_set:
            return candidate
        for alias in _FOLDER_ALIASES.get(candidate, ()):
            if alias in folder_set:
                return alias
    return candidate


def is_link_type_compatible(actual_type: Any, expected_type: Any) -> bool:
    """Check whether an upstream output type satisfies a downstream input spec type."""
    if not isinstance(expected_type, str):
        return True
    if expected_type == "*" or actual_type == "*":
        return True
    if not isinstance(actual_type, str):
        return False
    accepted = {token.strip() for token in expected_type.split(",") if token.strip()}
    return actual_type in accepted


def check_link(
    workflow: Mapping[str, Any],
    catalog: Mapping[str, Any],
    upstream_ref: Sequence[Any],
    expected_type: Any,
    *,
    allow_missing_upstream_class: bool = False,
) -> dict[str, Any] | None:
    """Validate one ``[upstream_node_id, upstream_slot]`` link against ``catalog``.

    Returns ``None`` when the link is compatible, or a dict describing:
    ``issue`` (``"dangling_node"`` | ``"missing_upstream_contract"`` |
    ``"out_of_range_slot"`` | ``"type_mismatch"``), ``upstream_node_id``,
    ``upstream_slot``, ``actual_type``, and ``expected_type``.
    """
    raw_upstream_id, slot = upstream_ref[0], upstream_ref[1]
    upstream_key = str(raw_upstream_id)
    upstream_node = workflow.get(raw_upstream_id)
    if upstream_node is None and upstream_key != raw_upstream_id:
        upstream_node = workflow.get(upstream_key)

    expected = expected_type if isinstance(expected_type, str) else None
    if not isinstance(upstream_node, dict):
        return {
            "issue": "dangling_node",
            "upstream_node_id": upstream_key,
            "upstream_slot": slot,
            "actual_type": None,
            "expected_type": expected,
        }

    upstream_class = upstream_node.get("class_type")
    upstream_contract = catalog.get(upstream_class) if isinstance(upstream_class, str) else None
    if not isinstance(upstream_contract, dict):
        if allow_missing_upstream_class:
            return None
        return {
            "issue": "missing_upstream_contract",
            "upstream_node_id": upstream_key,
            "upstream_slot": slot,
            "actual_type": None,
            "expected_type": expected,
        }

    output_types = upstream_contract.get("output", [])
    if not isinstance(output_types, list) or slot < 0 or slot >= len(output_types):
        return {
            "issue": "out_of_range_slot",
            "upstream_node_id": upstream_key,
            "upstream_slot": slot,
            "actual_type": None,
            "expected_type": expected,
        }

    actual_type = output_types[slot]
    if not is_link_type_compatible(actual_type, expected_type):
        return {
            "issue": "type_mismatch",
            "upstream_node_id": upstream_key,
            "upstream_slot": slot,
            "actual_type": actual_type if isinstance(actual_type, str) else str(actual_type),
            "expected_type": expected,
        }
    return None


def bounded_candidates(items: Sequence[Any], limit: int) -> tuple[int, list[Any]]:
    """Deduplicate items preserving order and return ``(total_count, sample)``."""
    seen: list[Any] = []
    seen_hashable: set[Any] = set()
    for item in items:
        try:
            if item in seen_hashable:
                continue
            seen_hashable.add(item)
        except TypeError:
            if item in seen:
                continue
        seen.append(item)
    return len(seen), seen[:limit]
