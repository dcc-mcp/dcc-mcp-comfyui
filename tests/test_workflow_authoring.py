"""Unit tests for workflow authoring, workspace library, and provenance lock."""

from __future__ import annotations

import json
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

from dcc_mcp_comfyui.workflow_store import (
    LOCK_SCHEMA_VERSION,
    WorkflowStoreError,
    analyze_workflow,
    canonical_workflow_sha256,
    create_workflow,
    get_workflow,
    list_workflows,
    read_git_head_commit,
    save_workflow,
    validate_workflow_name,
    verify_lock,
)

SCRIPTS_DIR = Path(__file__).parents[1] / "src" / "dcc_mcp_comfyui" / "skills" / "comfyui-workflow" / "scripts"
TOOLS_YAML = Path(__file__).parents[1] / "src" / "dcc_mcp_comfyui" / "skills" / "comfyui-workflow" / "tools.yaml"


def _load_script(stem: str):
    import importlib.util

    path = SCRIPTS_DIR / f"{stem}.py"
    spec = importlib.util.spec_from_file_location(f"test_wf_script_{stem}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _fake_object_info(python_module: str = "custom_nodes.demo_pack") -> dict:
    return {
        "CheckpointLoaderSimple": {
            "input": {"required": {"ckpt_name": [["base.safetensors"]]}},
            "output": ["MODEL", "CLIP", "VAE"],
            "python_module": "nodes",
        },
        "EmptyLatentImage": {
            "input": {"required": {"width": ["INT"], "height": ["INT"], "batch_size": ["INT"]}},
            "output": ["LATENT"],
            "python_module": "nodes",
        },
        "CLIPTextEncode": {
            "input": {"required": {"text": ["STRING"], "clip": ["CLIP"]}},
            "output": ["CONDITIONING"],
            "python_module": "nodes",
        },
        "KSampler": {
            "input": {
                "required": {
                    "model": ["MODEL"],
                    "positive": ["CONDITIONING"],
                    "negative": ["CONDITIONING"],
                    "latent_image": ["LATENT"],
                    "seed": ["INT"],
                    "steps": ["INT"],
                    "cfg": ["FLOAT"],
                    "sampler_name": [["euler"]],
                    "scheduler": [["normal"]],
                    "denoise": ["FLOAT"],
                }
            },
            "output": ["LATENT"],
            "python_module": "nodes",
        },
        "VAEDecode": {
            "input": {"required": {"samples": ["LATENT"], "vae": ["VAE"]}},
            "output": ["IMAGE"],
            "python_module": "nodes",
        },
        "SaveImage": {
            "input": {"required": {"images": ["IMAGE"], "filename_prefix": ["STRING"]}},
            "output": [],
            "python_module": "nodes",
        },
        "DemoCustomNode": {
            "input": {"required": {"image": ["IMAGE"]}},
            "output": ["IMAGE"],
            "python_module": python_module,
        },
    }


def _make_git_dir(pack_dir: Path, commit: str, *, ref: str | None = None, packed: bool = False) -> None:
    git_dir = pack_dir / ".git"
    git_dir.mkdir(parents=True, exist_ok=True)
    if ref is None:
        (git_dir / "HEAD").write_text(f"{commit}\n", encoding="utf-8")
        return
    (git_dir / "HEAD").write_text(f"ref: {ref}\n", encoding="utf-8")
    if packed:
        (git_dir / "packed-refs").write_text(f"# pack-refs\n{commit} {ref}\n", encoding="utf-8")
    else:
        ref_path = git_dir / Path(*ref.split("/"))
        ref_path.parent.mkdir(parents=True, exist_ok=True)
        ref_path.write_text(f"{commit}\n", encoding="utf-8")


# -- name & path boundary tests --


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        "..",
        "../escape",
        "sub/workflow",
        r"sub\workflow",
        "C:/abs",
        ".hidden",
        "bad..name",
        "foo.json",
        "foo.lock",
        "a" * 129,
    ],
)
def test_validate_workflow_name_rejects_unsafe_inputs(bad_name: str) -> None:
    with pytest.raises(WorkflowStoreError):
        validate_workflow_name(bad_name)


def test_list_and_get_workflow_never_expose_paths(tmp_path: Path) -> None:
    wf_dir = tmp_path / "workflows"
    created = create_workflow(template="txt2img")
    save_workflow(wf_dir, "demo_v1", created["workflow"])

    items = list_workflows(wf_dir)
    assert len(items) == 1
    assert items[0]["name"] == "demo_v1"
    assert items[0]["has_lock"] is True
    assert items[0]["workflow_sha256"] == created["workflow_sha256"]
    assert items[0]["node_count"] == 7
    assert str(tmp_path) not in json.dumps(items)

    loaded = get_workflow(wf_dir, "demo_v1")
    assert loaded["workflow"] == created["workflow"]
    assert loaded["has_lock"] is True
    assert str(tmp_path) not in json.dumps(loaded)


# -- authoring tests --


def test_create_workflow_applies_graph_operations() -> None:
    result = create_workflow(
        template="txt2img",
        operations=[
            {"op": "set_input", "node_id": "1", "input_name": "ckpt_name", "value": "base.safetensors"},
            {"op": "add_node", "node_id": "8", "class_type": "DemoCustomNode", "inputs": {}},
            {"op": "connect", "from_node": "6", "from_slot": 0, "to_node": "8", "to_input": "image"},
            {"op": "connect", "from_node": "8", "from_slot": 0, "to_node": "7", "to_input": "images"},
            {"op": "add_node", "node_id": "99", "class_type": "Note", "inputs": {}},
            {"op": "remove_node", "node_id": "99"},
        ],
    )
    wf = result["workflow"]
    assert result["operations_applied"] == 6
    assert result["node_count"] == 8
    assert wf["1"]["inputs"]["ckpt_name"] == "base.safetensors"
    assert wf["8"]["inputs"]["image"] == ["6", 0]
    assert wf["7"]["inputs"]["images"] == ["8", 0]
    assert "99" not in wf


def test_create_workflow_rejects_removing_referenced_node() -> None:
    with pytest.raises(WorkflowStoreError, match="references it"):
        create_workflow(
            template="txt2img",
            operations=[{"op": "remove_node", "node_id": "1"}],
        )


def test_create_workflow_rejects_invalid_connect_and_unknown_template() -> None:
    with pytest.raises(WorkflowStoreError, match="template"):
        create_workflow(template="unknown")

    with pytest.raises(WorkflowStoreError, match="from_slot"):
        create_workflow(
            template="txt2img",
            operations=[{"op": "connect", "from_node": "1", "from_slot": -1, "to_node": "3", "to_input": "clip"}],
        )

    with pytest.raises(WorkflowStoreError, match="source node"):
        create_workflow(
            template="txt2img",
            operations=[{"op": "connect", "from_node": "999", "from_slot": 0, "to_node": "3", "to_input": "clip"}],
        )


# -- analysis tests --


def test_analyze_workflow_summarizes_topology_and_models() -> None:
    created = create_workflow(
        template="txt2img",
        operations=[{"op": "set_input", "node_id": "1", "input_name": "ckpt_name", "value": "base.safetensors"}],
    )
    summary = analyze_workflow(created["workflow"])
    assert summary["node_count"] == 7
    assert summary["roots"] == ["1", "2"]
    assert summary["sinks"] == ["7"]
    assert summary["dangling_links"] == []
    assert summary["link_count"] == 9
    assert summary["class_types"]["CLIPTextEncode"] == 2
    assert summary["model_references"] == [
        {
            "node_id": "1",
            "class_type": "CheckpointLoaderSimple",
            "input_name": "ckpt_name",
            "model_folder": "checkpoints",
            "name": "base.safetensors",
        }
    ]
    assert summary["workflow_sha256"] == created["workflow_sha256"]


def test_read_git_head_commit_supports_detached_branch_and_packed_refs(tmp_path: Path) -> None:
    commit = "a" * 40
    detached = tmp_path / "detached"
    _make_git_dir(detached, commit)
    assert read_git_head_commit(detached) == commit

    branch = tmp_path / "branch"
    _make_git_dir(branch, commit, ref="refs/heads/main")
    assert read_git_head_commit(branch) == commit

    packed = tmp_path / "packed"
    _make_git_dir(packed, commit, ref="refs/heads/main", packed=True)
    assert read_git_head_commit(packed) == commit


# -- save & lock verification tests --


def test_save_workflow_dry_run_and_overwrite_guard(tmp_path: Path) -> None:
    wf_dir = tmp_path / "workflows"
    created = create_workflow(template="txt2img")

    preview = save_workflow(wf_dir, "sample", created["workflow"], dry_run=True)
    assert preview["dry_run"] is True
    assert preview["saved"] is False
    assert preview["readback_verified"] is False
    assert not (wf_dir / "sample.json").exists()

    saved = save_workflow(wf_dir, "sample", created["workflow"])
    assert saved["saved"] is True
    assert saved["readback_verified"] is True
    assert saved["lock"]["schema_version"] == LOCK_SCHEMA_VERSION

    with pytest.raises(WorkflowStoreError, match="already exists"):
        save_workflow(wf_dir, "sample", created["workflow"], overwrite=False)

    overwritten = save_workflow(wf_dir, "sample", created["workflow"], overwrite=True)
    assert overwritten["overwrote"] is True
    assert overwritten["readback_verified"] is True


def test_verify_lock_passes_and_detects_all_drift_kinds(tmp_path: Path) -> None:
    wf_dir = tmp_path / "workflows"
    models_dir = tmp_path / "models"
    custom_dir = tmp_path / "custom_nodes"
    ckpt = models_dir / "checkpoints" / "base.safetensors"
    ckpt.parent.mkdir(parents=True)
    ckpt.write_bytes(b"weights-v1")

    pack_commit_v1 = "1" * 40
    pack_commit_v2 = "2" * 40
    _make_git_dir(custom_dir / "demo_pack", pack_commit_v1)

    wf = create_workflow(
        template="txt2img",
        operations=[
            {"op": "set_input", "node_id": "1", "input_name": "ckpt_name", "value": "base.safetensors"},
            {"op": "add_node", "node_id": "8", "class_type": "DemoCustomNode", "inputs": {"image": ["6", 0]}},
        ],
    )["workflow"]
    object_info = _fake_object_info()
    runtime_status = {"system": {"comfyui_version": "0.31.0", "python_version": "3.12.16"}}

    save_workflow(
        wf_dir,
        "locked_demo",
        wf,
        models_root=models_dir,
        custom_nodes_root=custom_dir,
        object_info=object_info,
        runtime_status=runtime_status,
    )

    ok_report = verify_lock(
        wf_dir,
        "locked_demo",
        models_root=models_dir,
        custom_nodes_root=custom_dir,
        object_info=object_info,
        runtime_status=runtime_status,
    )
    assert ok_report["lock_valid"] is True
    assert ok_report["drifts"] == []

    # Mutate workflow file, model bytes, custom node commit, node module, and runtime version.
    tampered_wf = dict(wf)
    tampered_wf["2"] = {"class_type": "EmptyLatentImage", "inputs": {"width": 768, "height": 512, "batch_size": 1}}
    (wf_dir / "locked_demo.json").write_text(json.dumps(tampered_wf, indent=2), encoding="utf-8")
    ckpt.write_bytes(b"weights-v2-tampered")
    _make_git_dir(custom_dir / "demo_pack", pack_commit_v2)

    drifted_report = verify_lock(
        wf_dir,
        "locked_demo",
        models_root=models_dir,
        custom_nodes_root=custom_dir,
        object_info=_fake_object_info(python_module="custom_nodes.other_pack"),
        runtime_status={"system": {"comfyui_version": "0.32.0"}},
    )
    assert drifted_report["lock_valid"] is False
    kinds = {item["kind"] for item in drifted_report["drifts"]}
    assert {
        "workflow_file_hash_mismatch",
        "workflow_hash_mismatch",
        "model_hash_mismatch",
        "custom_node_commit_mismatch",
        "node_module_mismatch",
        "runtime_version_mismatch",
    }.issubset(kinds)
    assert drifted_report["workflow_sha256"] == canonical_workflow_sha256(tampered_wf)


def test_verify_lock_fails_closed_when_lock_missing(tmp_path: Path) -> None:
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir()
    (wf_dir / "unlocked.json").write_text(json.dumps(create_workflow()["workflow"]), encoding="utf-8")
    with pytest.raises(WorkflowStoreError, match="does not exist"):
        verify_lock(wf_dir, "unlocked", check_live=False)


# -- skill script & manifest tests --


def test_new_workflow_tools_declared_with_accurate_annotations() -> None:
    data = yaml.safe_load(TOOLS_YAML.read_text(encoding="utf-8"))
    by_name = {tool["name"]: tool for tool in data["tools"]}
    expected = {
        "list_workflows": (True, False, True),
        "get_workflow": (True, False, True),
        "analyze_workflow": (True, False, True),
        "node_info": (True, False, True),
        "create_workflow": (True, False, True),
        "save_workflow": (False, True, False),
        "verify_lock": (True, False, True),
    }
    for name, (read_only, destructive, idempotent) in expected.items():
        tool = by_name[name]
        assert tool["source_file"] == f"scripts/{name}.py"
        ann = tool["annotations"]
        assert ann["read_only_hint"] is read_only
        assert ann["destructive_hint"] is destructive
        assert ann["idempotent_hint"] is idempotent


def test_workflow_skill_scripts_roundtrip_and_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wf_dir = tmp_path / "workflows"
    monkeypatch.setenv("DCC_MCP_COMFYUI_WORKFLOW_DIR", str(wf_dir))

    fake_bridge = MagicMock()
    fake_bridge.get_object_info.return_value = _fake_object_info()
    fake_bridge.get_runtime_status.return_value = {"system": {"comfyui_version": "0.31.0"}}
    fake_bridge.list_model_folders.return_value = ["checkpoints"]
    fake_bridge.list_models.return_value = ["base.safetensors"]
    fake_bridge.validate_workflow.return_value = {"valid": True, "errors": [], "warnings": [], "node_count": 7}
    fake_bridge.get_node_type.return_value = {
        "name": "KSampler",
        "contract": _fake_object_info()["KSampler"],
    }

    @contextmanager
    def _fake_connected():
        yield fake_bridge

    create_mod = _load_script("create_workflow")
    save_mod = _load_script("save_workflow")
    verify_mod = _load_script("verify_lock")
    list_mod = _load_script("list_workflows")
    get_mod = _load_script("get_workflow")
    analyze_mod = _load_script("analyze_workflow")
    node_info_mod = _load_script("node_info")

    monkeypatch.setattr(create_mod, "connected_bridge", _fake_connected)
    monkeypatch.setattr(save_mod, "connected_bridge", _fake_connected)
    monkeypatch.setattr(verify_mod, "connected_bridge", _fake_connected)
    monkeypatch.setattr(node_info_mod, "connected_bridge", _fake_connected)

    ni = node_info_mod.main(node_class="KSampler")
    assert ni["success"] is True
    assert "seed" in ni["context"]["required_inputs"]

    created = create_mod.main(
        template="txt2img",
        operations=[{"op": "set_input", "node_id": "1", "input_name": "ckpt_name", "value": "base.safetensors"}],
    )
    assert created["success"] is True
    assert created["context"]["validation"]["valid"] is True

    saved = save_mod.main(name="pipe_v1", workflow=created["context"]["workflow"])
    assert saved["success"] is True
    assert saved["context"]["readback_verified"] is True
    assert saved["postcondition"]["verified"] is True

    listed = list_mod.main()
    assert listed["success"] is True
    assert listed["context"]["count"] == 1

    loaded = get_mod.main(name="pipe_v1")
    assert loaded["success"] is True
    assert loaded["context"]["name"] == "pipe_v1"

    analyzed = analyze_mod.main(name="pipe_v1")
    assert analyzed["success"] is True
    assert analyzed["context"]["node_count"] == 7

    bad_analyze = analyze_mod.main()
    assert bad_analyze["success"] is False

    verified = verify_mod.main(name="pipe_v1")
    assert verified["success"] is True
    assert verified["context"]["lock_valid"] is True
    assert verified["postcondition"]["verified"] is True

    # Tamper workflow and verify fail-closed error envelope.
    (wf_dir / "pipe_v1.json").write_text(json.dumps({"1": {"class_type": "SaveImage", "inputs": {}}}), encoding="utf-8")
    failed = verify_mod.main(name="pipe_v1")
    assert failed["success"] is False
    assert failed["context"]["lock_valid"] is False
    assert failed["context"]["drifts"]
