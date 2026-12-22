# Install DCC Buddy for ComfyUI

<!-- install-sop-version: 1 -->

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/dcc-buddy-comfyui-icon-dark.svg">
  <img align="right" src="docs/assets/dcc-buddy-comfyui-icon.svg" width="32" height="32" alt="">
</picture>

This is the canonical, agent-first Install SOP for the ComfyUI adapter. Its raw
instructions URL is:

```text
https://raw.githubusercontent.com/dcc-mcp/dcc-mcp-comfyui/main/install.md
```

The adapter's baseline workflow, queue, catalog, upload, and artifact operations
use only ComfyUI's official local HTTP API. The bundled `dcc_mcp_sync` custom
node is an optional enhancement for click-to-latest Blender revision sync; its
absence never disables official API workflows.

## Offline-host handoff and authorization

Before setup, inspect the configured endpoint and known installation without
changing state. Distinguish a missing Gateway/adapter connection from an offline
ComfyUI service. One unreachable endpoint is not proof that ComfyUI is absent.
If an existing installation cannot be located, ask for its absolute application
path or propose an explicit new installation directory; use `--dcc-path` for the
confirmed ComfyUI root.

Offer a concrete plan to start/configure that installation or install ComfyUI and
the adapter. Include the target directory/interpreter, missing dependencies,
selected nodes/models, download sizes, hardware requirements and any restart.
Wait for user authorization before downloads, installation, startup or config
changes. An earlier approval covering this plan is sufficient; do not repeatedly
ask for each step. Recipe selection alone does not authorize installation.
If the user defers, keep generation paused and retain the selected recipe.

Once authorized, the agent should complete the approved official ComfyUI setup,
adapter and connection configuration, selected model/node installation and startup,
then rediscover the target instance and describe its tools. Run the verification
for the requested capability, including `prepare_asset_workflow` for recipes and
the full `verify` contract below for Load3D sync. Complete the agreed bounded
smoke test, report evidence and resume the original authorized asset task. Report
remaining blockers explicitly; an installed package is not a ready host or a
successfully generated asset.

The adapter lifecycle commands do not install ComfyUI itself or model weights.
Those remain separate setup actions that the agent can perform for the user
within the approved plan.

## Requirements

- Python 3.10 or newer.
- `dcc-mcp-core>=0.22.2,<1.0.0` in the same interpreter as the adapter.
- ComfyUI 0.32.0 or newer for official API workflows.
- Optional revision sync: built-in `Load3D`, the exact ComfyUI root containing
  `main.py` and `custom_nodes`, a trusted producer export root, and the active
  ComfyUI input root.

The DCC Buddy CLI is the standard installation and activation path. Install the
official `dccmcp` executable from the
[DCC Buddy CLI distribution](https://github.com/dcc-mcp/dcc-mcp-cli). Older
installations may provide `dcc-mcp-cli` as a compatibility alias; use the same
arguments with whichever name is available. Review the installer before
running it:

```sh
curl -fL https://raw.githubusercontent.com/dcc-mcp/dcc-mcp-cli/main/scripts/install-cli.sh -o install-cli.sh
cat install-cli.sh
sh ./install-cli.sh
```

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/dcc-mcp/dcc-mcp-cli/main/scripts/install-cli.ps1 -OutFile .\install-cli.ps1
Get-Content -Raw .\install-cli.ps1
& .\install-cli.ps1
```

The Unix installer only prints an instruction to add its install directory to
`PATH`; the Windows installer asks you to open a new terminal. Add the reported
directory to `PATH` (Windows: reopen the terminal), then confirm the executable:

```sh
dccmcp --version
```

Install the adapter with `install --dcc-type`. The marketplace commands search
and install Skill packages, not adapters. The default `install` call is
read-only and prints an auditable plan; `--execute --json` applies that plan.
Review the plan before executing, then verify the live instance:

```sh
dccmcp install --dcc-type comfyui
dccmcp install --dcc-type comfyui --execute --json
dccmcp list
```

`dccmcp list` accepts only `--gateway <profile>`; it has no `--dcc-type` option.
Confirm the running adapter reports `dcc_type=comfyui`.

For a Python-only environment that does not use the shared CLI, the wheel
remains a host-side supplement. It installs the standalone adapter but does not
register it in the CLI catalog. Install or upgrade the published wheel first:

```bash
python -m pip install --upgrade dcc-mcp-comfyui
```

The wheel contains the custom-node payload. The lifecycle never downloads
ComfyUI, scrapes a latest release, or writes an adapter-owned binary cache.

## Supported versions and platforms

| Surface | Supported contract |
| --- | --- |
| Windows | Python 3.10+, ComfyUI 0.32.0+, standard or portable layout |
| macOS | Python 3.10+, ComfyUI 0.32.0+ source/application-managed layout |
| Linux | Python 3.10+, ComfyUI 0.32.0+ source or managed-host layout |
| DCC Buddy Core | `>=0.22.2,<1.0.0` |

All platforms use the same HTTP and custom-node contract. Distribution and
upgrades of ComfyUI itself remain operator-owned.

## Agent quick path

1. Install the official `dccmcp` CLI, review its `install --dcc-type comfyui`
   plan, then execute it with `--execute --json`.
2. Start official ComfyUI, then run
   `dcc-mcp-comfyui verify --json --comfyui-base-url <ORIGIN>`.
3. Continue official workflows on exit 0 with
   `capabilities.workflow_ready: true`; neither `Load3D` nor custom nodes are
   required.
4. Only for Blender revision sync, plan and install `dcc_mcp_sync`, restart the
   same ComfyUI instance, configure both bounded roots, and repeat verification.
5. Treat `capabilities.blender_revision_sync_ready: true` as proof of the
   optional end-to-end sync contract.

## Manual path

### Resolve the platform path

Pass either the exact ComfyUI root or its `main.py` as `--dcc-path`.
Windows portable layouts may pass the parent whose direct `ComfyUI` child
contains `main.py` and `custom_nodes`.

Typical layouts are:

| Platform | Example ComfyUI root |
| --- | --- |
| Windows | `C:\ComfyUI_windows_portable\ComfyUI` |
| macOS | `/Users/me/Applications/ComfyUI` |
| Linux | `/opt/ComfyUI` |

The lifecycle accepts `DCC_MCP_COMFYUI_DCC_PATH` or `COMFYUI_PATH` when an
operator manages the path in the environment. It does not scan disks or infer a
root from unrelated directory names.

### Install the custom node

Request a non-mutating plan first. Omitting `--yes` is also plan-only:

```bash
dcc-mcp-comfyui install --json --dry-run \
  --dcc-path /absolute/path/to/ComfyUI \
  --python /absolute/path/to/python
```

Review the root, interpreter, state, plan, target, and receipt, then execute:

```bash
dcc-mcp-comfyui install --json --yes \
  --dcc-path /absolute/path/to/ComfyUI \
  --python /absolute/path/to/python
```

The installer copies a complete stage beside `custom_nodes/dcc_mcp_sync`,
validates it, moves the previous receipted node and receipt aside, commits the
new pair, and only then removes its generated backups. A commit failure restores
the previous node and receipt. It never performs delete-then-copy replacement
and never overwrites an unreceipted directory.

A successful file install returns `requires_restart` because ComfyUI registers
Python nodes and web extensions during startup. Save the current workflow and
restart the same ComfyUI instance; the lifecycle does not close or manipulate
the application.

### Configure bounded sync

Set both roots in the service environment. They must already exist:

Windows PowerShell:

```powershell
$env:DCC_MCP_COMFYUI_SYNC_SOURCE_ROOT = "D:\dcc-sync\exports"
$env:DCC_MCP_COMFYUI_INPUT_DIR = "C:\ComfyUI\input"
```

macOS or Linux:

```bash
export DCC_MCP_COMFYUI_SYNC_SOURCE_ROOT=/srv/dcc-sync/exports
export DCC_MCP_COMFYUI_INPUT_DIR=/opt/ComfyUI/input
```

`DCC_MCP_COMFYUI_BASE_URL` defaults to `http://127.0.0.1:8188`. Use an
explicit credential-free HTTP(S) origin when the intended instance differs.

### Status and verify

Status is read-only and can consume the default receipt without another host
path:

```bash
dcc-mcp-comfyui status --json
```

Verify the official API contract at any time:

```bash
dcc-mcp-comfyui verify --json \
  --comfyui-base-url http://127.0.0.1:8188
```

Verification checks target Python imports, the Core floor, `/system_stats`, the
ComfyUI 0.32.0 floor, `/object_info`, and `/queue`. It reports six independent
capabilities: `official_api_ready`, `workflow_ready`, `load3d_available`,
`dcc_sync_extension_installed`, `dcc_sync_extension_loaded`, and
`blender_revision_sync_ready`. `verify.directly_usable=true` means the official
workflow API is usable. Missing sync roots, `Load3D`, or `dcc_mcp_sync` are
reported as an unavailable optional enhancement without changing the exit code.

`doctor --json` performs the same read-only checks and is suitable for support
and CI diagnostics. If a receipted extension exists on disk but is not loaded,
the report remains usable for official workflows and provides one restart step.

## Upgrade

Upgrade the wheel, plan the receipted custom-node replacement, execute it, then
restart and verify:

```bash
python -m pip install --upgrade dcc-mcp-comfyui
dcc-mcp-comfyui upgrade --json --dry-run
dcc-mcp-comfyui upgrade --json --yes
dcc-mcp-comfyui verify --json
```

`upgrade` requires a receipt and uses the same staged replacement and rollback
contract as install. A missing receipted target is a repairable partial state;
a modified or unreceipted target fails closed instead of deleting unknown
content.

## Uninstall

Plan and execute removal before uninstalling the wheel:

```bash
dcc-mcp-comfyui uninstall --json --dry-run
dcc-mcp-comfyui uninstall --json --yes
python -m pip uninstall dcc-mcp-comfyui
```

Uninstall consumes only the receipt and verifies the exact file set and
SHA-256 digests before removal. It refuses an unreceipted or modified directory,
does not remove ComfyUI, and does not touch workflows, models, inputs, outputs,
or other custom nodes. Running it again is an idempotent exit 0.

Stop any adapter sidecar through the operator or service supervisor that
started it. If the operating system reports a file lock, save work and stop the
specific ComfyUI process before retrying. The lifecycle never terminates either
process itself.

## JSON and exit codes

All lifecycle verbs accept `--json`, `--yes`, `--dry-run`, `--dcc-path`,
`--python`, `--receipt-path`, `--comfyui-base-url`, `--sync-source-root`, and
`--input-dir`. Results follow Install SOP schema version 1. Each next step is an
argument vector suitable for direct execution after substituting only a named
placeholder.

| Exit | Meaning |
| ---: | --- |
| `0` | Plan or operation completed, or verify proved direct usability. |
| `10` | Preflight failed: path, interpreter, config, receipt, or ownership is invalid. |
| `20` | Reserved for pinned acquisition or integrity failure. |
| `30` | Install, uninstall, receipt commit, or rollback failed. |
| `40` | Endpoint or typed verify-to-usable failed, including a required ComfyUI restart. |
| `50` | Reserved for a proven native artifact lock with deferred cleanup; this pure-Python adapter never emits it. |

## Troubleshooting

- `comfyui_root_required` or `comfyui_root_invalid`: pass the exact root that
  contains `main.py` and `custom_nodes`. Do not substitute the output, input,
  model, or application-launcher directory.
- `target_import_failed`, `core_version_unsupported`, or
  `python_version_unsupported`: install the adapter and supported Core into the
  exact Python 3.10+ `--python`, then repeat the read-only plan.
- `sync_config_missing`: official workflows remain available; configure both
  trusted roots only when Blender revision sync is wanted. Doctor never guesses
  or creates them.
- `endpoint_unreachable`: start the intended ComfyUI instance and confirm the
  credential-free base URL. Inspect ComfyUI's own log for startup errors.
- `base_url_invalid`: pass one credential-free HTTP(S) origin. Embedded URL
  credentials, paths, queries, and fragments are rejected; this adapter does
  not silently negotiate a private authentication scheme.
- `comfyui_version_unsupported`: upgrade ComfyUI through its operator-owned
  installation channel to 0.32.0 or newer.
- `load3d_unavailable`: use a compatible ComfyUI build that contains `Load3D`.
- `custom_node_runtime_missing`: if status says `installed`, restart ComfyUI and
  rerun verify. Otherwise run the returned receipted install plan.
- `installed_file_set_mismatch` or `installed_file_digest_mismatch`: inspect the
  target manually. The lifecycle will not overwrite or uninstall files outside
  its receipt.
- `previous_state_cleanup_failed`: the new custom node is committed, but a
  generated backup could not be removed. Inspect the returned pending cleanup
  paths, stop the specific ComfyUI process only if it holds the file, and rerun
  `verify`. No UI automation is attempted.

The DCC Buddy Core catalog still needs to publish this runbook as the adapter's
`instructions_url`; that cross-repository catalog entry is not installed or
claimed by this repository lifecycle.
