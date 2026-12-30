---
name: comfyui-workflow
description: Validate, submit, monitor, and retrieve artifacts from ComfyUI API-format workflows through a running local ComfyUI service. Use for deterministic ComfyUI queue execution and DCC asset handoff.
metadata:
  dcc-mcp:
    dcc: comfyui
    layer: workflow
    version: "0.1.10" # x-release-please-version
    tags: [comfyui, workflow, image, automation, asset-sync, 3d]
    search-hint: "ComfyUI API workflow validate submit queue status output artifact image generation Load3D 3D asset sync"
    tools: tools.yaml
---

# ComfyUI Workflow

Runtime contract: `dcc-mcp-core>=0.22.2,<1.0.0`. Package and CI validation do
not establish readiness of a live ComfyUI host.

Manage ComfyUI workflows: validate, submit, monitor status, resolve prompt-owned
output artifacts, and stage versioned producer exports into ComfyUI's `Load3D`
input area.

## Purpose

Bridge AI agents to ComfyUI's REST API for Stable Diffusion workflow automation.
This skill validates workflow JSON, submits it to ComfyUI's queue, polls for
completion, and resolves generated images for DCC asset handoff. Use
`comfyui-catalog` before authoring node graphs, `comfyui-queue` for operational
recovery, and `comfyui-assets` for bounded upload/download.

If the adapter or ComfyUI is offline, explain which connection failed and offer
to start/configure an existing installation or install the missing components.
Ask for an absolute ComfyUI path if it cannot be located. Follow the
[Install SOP](https://github.com/dcc-mcp/dcc-mcp-comfyui/blob/main/install.md),
show the proposed setup and wait for authorization before installation, downloads,
service startup or configuration changes. Reuse prior authorization for the same
scope. Once authorized, complete setup, rediscover the instance and tools, and
verify the approved workflow; do not stop at an installation command list.

## Tools

### validate_workflow

Validate a ComfyUI API-format prompt against the running ComfyUI instance.

**Parameters:**
- `workflow` (object, required): Prompt JSON exported with **Save (API Format)**.

**Returns:** validation result with errors, warnings, and node count.

### audit_workflow_dependencies

Run a read-only, side-effect-free dependency preflight audit on a ComfyUI
API-format prompt against live `/object_info` contracts (and bounded
`/models/{folder}` lookups when needed). Never downloads files, installs custom
nodes, or modifies disk state.

**Parameters:**
- `workflow` (object, required): Prompt JSON exported with **Save (API Format)**.
- `max_candidates_per_missing` (integer, optional): Maximum candidate names returned per missing model or invalid enum value (1–20, default: 5).

**Returns:** structured preflight report with `ready`, `node_count`, `errors`,
`missing_nodes`, `missing_models` (with `model_folder`, `available_count`, and
bounded `sample_candidates`), `invalid_enum_values`, `incompatible_links`, and
`missing_required_inputs`. `LoadImage.image` subfolder uploads are not falsely
rejected, and `COMFY_DYNAMICCOMBO_V3` option keys are respected.

### submit_workflow

Submit a ComfyUI API-format prompt for execution. UI workflow JSON from the
regular Save action is not executable by ComfyUI's `/prompt` endpoint.

**Parameters:**
- `workflow` (object, required): Prompt JSON exported with **Save (API Format)**.
- `wait` (boolean, optional): Wait for completion before returning (default: false).
- `timeout` (number, optional): Max wait time in seconds (default: 120).

**Returns:** prompt ID, queue position, and optional execution status.

### query_job_status

Query execution status and outputs for a submitted prompt.

**Parameters:**
- `prompt_id` (string, required): The prompt ID from submit_workflow.

**Returns:** status (pending/running/completed/error), output artifacts list.

### get_artifact

Prove the exact prompt owns one matching artifact and return its download URL.

**Parameters:**
- `prompt_id` (string, required): The prompt ID.
- `filename` (string, required): Output filename.
- `subfolder` (string, optional): Subfolder path.
- `folder_type` (string, optional): 'output', 'input', or 'temp' (default: 'output').

**Returns:** download URL and artifact metadata.

### stage_3d_asset

Publish one OBJ/GLB/GLTF/FBX/STL file from the operator-configured sync source
root, then materialize the immutable revision beneath ComfyUI `input/3d`.

**Parameters:**
- `source_name` (string, required): Relative path beneath the configured source root.
- `channel_id` (string, required): Stable synchronization channel.
- `asset_id` (string, required): Stable logical asset identifier.
- `format` (string, required): `obj`, `glb`, `gltf`, `fbx`, or `stl`.
- `expected_head_revision` (integer, optional): Optimistic concurrency precondition.
- `source_instance_id` (string, optional): Producer DCC instance identifier.

**Returns:** path-free revision manifest, ComfyUI-relative input name, and local
ComfyUI `/view` URL. The tool never accepts an absolute source or destination root.

### list_workflows

List saved API-format workflows inside `DCC_MCP_COMFYUI_WORKFLOW_DIR` without
exposing filesystem paths.

### get_workflow

Read one saved API-format workflow and its optional `.lock.json` provenance
manifest by safe logical name.

### analyze_workflow

Produce a structured static summary (`workflow_sha256`, `node_count`,
`class_types`, `roots`, `sinks`, `links`, `dangling_links`, `model_references`)
for either an inline `workflow` or a saved workflow identified by `name`.

### node_info

Query the live ComfyUI node contract for one exact `node_class` with summarized
`required_inputs`, `optional_inputs`, `output_types`, and `python_module`.

### create_workflow

Construct or incrementally modify a ComfyUI API-format workflow starting from
the built-in `txt2img` template or an existing `workflow` object using ordered
`add_node`, `remove_node`, `set_input`, and `connect` operations. By default
(`validate: true`) the output is validated live against `validate_workflow`.

### save_workflow

Atomically persist `<name>.json` and `<name>.lock.json` beneath
`DCC_MCP_COMFYUI_WORKFLOW_DIR` with workflow SHA-256, optional model file
SHA-256 hashes, live node module metadata, runtime version, and custom-node git
HEAD commits. Marked destructive because it writes/overwrites files on disk;
supports `dry_run: true`, requires `overwrite: true` to replace existing files,
and verifies persisted bytes and hashes via immediate write-after-readback.

### verify_lock

Fail-closed verification of `<name>.json` against `<name>.lock.json`, checking
raw file bytes SHA-256, canonical workflow SHA-256, locked model hashes (or live
catalog presence when unhashed), node module drift, runtime version drift, and
custom-node git commit drift. Returns an error envelope with structured `drifts`
whenever drift or tampering is detected.

## Usage

```json
{
  "search_skills": {"query": "comfyui workflow"},
  "load_skill": "comfyui-workflow",
  "call": "comfyui_workflow__submit_workflow"
}
```

## Environment

- `DCC_MCP_COMFYUI_BASE_URL`: ComfyUI server URL (default: http://127.0.0.1:8188)
- `DCC_MCP_COMFYUI_TIMEOUT`: Request timeout in seconds (default: 120)
- `DCC_MCP_COMFYUI_SYNC_SOURCE_ROOT`: Trusted producer export root (required for 3D sync)
- `DCC_MCP_COMFYUI_INPUT_DIR`: Trusted ComfyUI input root (required for 3D sync)
- `DCC_MCP_COMFYUI_SYNC_MAX_ASSET_BYTES`: Maximum inbound bytes (default: 268435456)
- `DCC_MCP_COMFYUI_WORKFLOW_DIR`: Trusted workflow library root (required for workflow library, save, and lock verification)
- `DCC_MCP_COMFYUI_MODELS_DIR`: Optional ComfyUI `models/` root for streaming model SHA-256 hashing and drift verification
- `DCC_MCP_COMFYUI_CUSTOM_NODES_DIR`: Optional ComfyUI `custom_nodes/` root for reading custom-node git HEAD commits
