"""Unit tests for workflow authoring, workspace library, and provenance lock."""

from __future__ import annotations

import json
import os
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


# -- review regression tests --


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("models", "not-a-list"),
        ("models", [{}]),
        ("models", [{"name": "a.safetensors", "sha256": "not-hex"}]),
        ("models", [{"name": "a.safetensors", "sha256": None, "hash_status": "hashed"}]),
        ("models", [{"name": "a.safetensors", "sha256": None, "hash_status": "bogus"}]),
        ("models", [{"name": "a.safetensors", "size_bytes": True}]),
        ("node_modules", ["not-a-dict"]),
        ("node_modules", {"KSampler": 123}),
        ("custom_nodes", "not-a-dict"),
        ("custom_nodes", {"demo_pack": "not-a-dict"}),
        ("custom_nodes", {"demo_pack": {"commit": "short", "status": "git_commit"}}),
        ("custom_nodes", {"demo_pack": {"commit": None, "status": "git_commit"}}),
        ("comfyui_runtime", "0.31.0"),
        ("comfyui_runtime", {"comfyui_version": 31}),
    ],
)
def test_verify_lock_rejects_malformed_schema_fields(tmp_path: Path, field: str, value: object) -> None:
    wf_dir = tmp_path / "workflows"
    wf = create_workflow(template="txt2img")["workflow"]
    save_workflow(wf_dir, "schema_case", wf)

    lock_path = wf_dir / "schema_case.lock.json"
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    lock_data[field] = value
    lock_path.write_text(json.dumps(lock_data, indent=2), encoding="utf-8")

    with pytest.raises(WorkflowStoreError):
        verify_lock(wf_dir, "schema_case", check_live=False)


def test_verify_lock_flags_locked_error_statuses_as_drift(tmp_path: Path) -> None:
    wf_dir = tmp_path / "workflows"
    wf = create_workflow(template="txt2img")["workflow"]
    save_workflow(wf_dir, "error_status", wf)

    lock_path = wf_dir / "error_status.lock.json"
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    lock_data["models"] = [
        {"name": "m1.safetensors", "model_folder": "checkpoints", "sha256": None, "hash_status": "missing"},
        {"name": "../bad.safetensors", "model_folder": "checkpoints", "sha256": None, "hash_status": "invalid_path"},
        {"name": "m3.safetensors", "model_folder": "checkpoints", "sha256": None, "hash_status": "unreadable"},
    ]
    lock_data["custom_nodes"] = {
        "pack_a": {"commit": None, "status": "missing"},
        "pack_b": {"commit": None, "status": "invalid_path"},
    }
    lock_path.write_text(json.dumps(lock_data, indent=2), encoding="utf-8")

    report = verify_lock(wf_dir, "error_status", check_live=False)
    assert report["lock_valid"] is False
    kinds = {(item["kind"], item["target"]) for item in report["drifts"]}
    assert {
        ("model_missing", "checkpoints/m1.safetensors"),
        ("model_invalid_path", "checkpoints/../bad.safetensors"),
        ("model_unreadable", "checkpoints/m3.safetensors"),
        ("model_lock_missing", "checkpoints/model.safetensors"),
        ("custom_node_missing", "pack_a"),
        ("custom_node_invalid_path", "pack_b"),
    }.issubset(kinds)


def test_verify_lock_and_save_workflow_fail_closed_on_live_query_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dcc_mcp_comfyui.bridge import ComfyUINotAvailableError

    wf_dir = tmp_path / "workflows"
    monkeypatch.setenv("DCC_MCP_COMFYUI_WORKFLOW_DIR", str(wf_dir))
    wf = create_workflow(
        template="txt2img",
        operations=[{"op": "set_input", "node_id": "1", "input_name": "ckpt_name", "value": "base.safetensors"}],
    )["workflow"]
    save_workflow(
        wf_dir,
        "live_required",
        wf,
        object_info=_fake_object_info(),
        runtime_status={"system": {"comfyui_version": "0.31.0"}},
    )

    # Direct store call fails closed when required live payloads are None.
    direct = verify_lock(wf_dir, "live_required", check_live=True)
    assert direct["lock_valid"] is False
    assert {item["kind"] for item in direct["drifts"]} == {
        "model_catalog_unavailable",
        "node_catalog_unavailable",
        "runtime_status_unavailable",
    }

    failing_bridge = MagicMock()
    failing_bridge.get_object_info.side_effect = ComfyUINotAvailableError("down")
    failing_bridge.get_runtime_status.side_effect = ComfyUINotAvailableError("down")
    failing_bridge.list_models.side_effect = ComfyUINotAvailableError("down")

    @contextmanager
    def _fake_connected():
        yield failing_bridge

    verify_mod = _load_script("verify_lock")
    monkeypatch.setattr(verify_mod, "connected_bridge", _fake_connected)
    verify_res = verify_mod.main(name="live_required", check_live=True)
    assert verify_res["success"] is False
    assert verify_res["context"]["lock_valid"] is False
    assert {item["kind"] for item in verify_res["context"]["drifts"]} == {
        "model_catalog_unavailable",
        "node_catalog_unavailable",
        "runtime_status_unavailable",
    }

    # save_workflow with query_live=True must not swallow runtime status failure.
    save_bridge = MagicMock()
    save_bridge.get_object_info.return_value = _fake_object_info()
    save_bridge.get_runtime_status.side_effect = ComfyUINotAvailableError("stats down")

    @contextmanager
    def _fake_save_connected():
        yield save_bridge

    save_mod = _load_script("save_workflow")
    monkeypatch.setattr(save_mod, "connected_bridge", _fake_save_connected)
    save_res = save_mod.main(name="unsaved_live", workflow=wf, query_live=True)
    assert save_res["success"] is False
    assert not (wf_dir / "unsaved_live.json").exists()
    assert not (wf_dir / "unsaved_live.lock.json").exists()


def test_save_workflow_rollback_preserves_original_on_lock_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    wf_dir = tmp_path / "workflows"
    wf_v1 = create_workflow(
        template="txt2img",
        operations=[{"op": "set_input", "node_id": "2", "input_name": "width", "value": 512}],
    )["workflow"]
    wf_v2 = create_workflow(
        template="txt2img",
        operations=[{"op": "set_input", "node_id": "2", "input_name": "width", "value": 768}],
    )["workflow"]
    save_workflow(wf_dir, "rollback_demo", wf_v1)

    wf_path = wf_dir / "rollback_demo.json"
    lock_path = wf_dir / "rollback_demo.lock.json"
    orig_wf_bytes = wf_path.read_bytes()
    orig_lock_bytes = lock_path.read_bytes()

    real_replace = os.replace

    def _fail_lock_replace(src, dst):
        if Path(dst) == lock_path:
            raise OSError("simulated lock commit failure")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _fail_lock_replace)

    with pytest.raises(OSError, match="simulated lock commit failure"):
        save_workflow(wf_dir, "rollback_demo", wf_v2, overwrite=True)

    assert wf_path.read_bytes() == orig_wf_bytes
    assert lock_path.read_bytes() == orig_lock_bytes
    assert not list(wf_dir.glob("*.tmp"))

    # First-time save failure must leave neither workflow nor lock behind.
    new_lock_path = wf_dir / "brand_new.lock.json"

    def _fail_new_lock_replace(src, dst):
        if Path(dst) == new_lock_path:
            raise OSError("simulated new lock failure")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _fail_new_lock_replace)
    with pytest.raises(OSError, match="simulated new lock failure"):
        save_workflow(wf_dir, "brand_new", wf_v1)

    assert not (wf_dir / "brand_new.json").exists()
    assert not new_lock_path.exists()
    assert not list(wf_dir.glob("*.tmp"))


def test_save_workflow_overwrite_false_concurrent_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    import dcc_mcp_comfyui.workflow_store as store_mod

    wf_dir = tmp_path / "workflows"
    wf_a = create_workflow(
        template="txt2img",
        operations=[{"op": "set_input", "node_id": "2", "input_name": "width", "value": 512}],
    )["workflow"]
    wf_b = create_workflow(
        template="txt2img",
        operations=[{"op": "set_input", "node_id": "2", "input_name": "width", "value": 640}],
    )["workflow"]

    barrier = threading.Barrier(2, timeout=5)
    real_build = store_mod.build_lock_manifest

    def _synced_build(**kwargs):
        manifest = real_build(**kwargs)
        barrier.wait()
        return manifest

    monkeypatch.setattr(store_mod, "build_lock_manifest", _synced_build)

    outcomes: list[tuple[str, object]] = []
    outcomes_lock = threading.Lock()

    def _worker(label: str, graph: dict) -> None:
        try:
            res = save_workflow(wf_dir, "race_demo", graph, overwrite=False)
            with outcomes_lock:
                outcomes.append(("ok", (label, res["lock"]["workflow_sha256"])))
        except WorkflowStoreError as exc:
            with outcomes_lock:
                outcomes.append(("err", str(exc)))

    t1 = threading.Thread(target=_worker, args=("a", wf_a))
    t2 = threading.Thread(target=_worker, args=("b", wf_b))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert len(outcomes) == 2
    oks = [item for item in outcomes if item[0] == "ok"]
    errs = [item for item in outcomes if item[0] == "err"]
    assert len(oks) == 1
    assert len(errs) == 1
    assert "already exists" in str(errs[0][1])

    loaded = get_workflow(wf_dir, "race_demo")
    assert loaded["workflow_sha256"] == oks[0][1][1]
    assert loaded["lock"]["workflow_sha256"] == oks[0][1][1]


def test_verify_lock_truncated_model_catalog_avoids_false_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dcc_mcp_comfyui.bridge import MAX_CATALOG_ITEMS

    wf_dir = tmp_path / "workflows"
    monkeypatch.setenv("DCC_MCP_COMFYUI_WORKFLOW_DIR", str(wf_dir))
    wf = create_workflow(
        template="txt2img",
        operations=[{"op": "set_input", "node_id": "1", "input_name": "ckpt_name", "value": "z_tail.safetensors"}],
    )["workflow"]
    save_workflow(
        wf_dir,
        "large_catalog",
        wf,
        object_info=_fake_object_info(),
        runtime_status={"system": {"comfyui_version": "0.31.0"}},
    )

    fake_bridge = MagicMock()
    fake_bridge.get_object_info.return_value = _fake_object_info()
    fake_bridge.get_runtime_status.return_value = {"system": {"comfyui_version": "0.31.0"}}
    fake_bridge.list_models.return_value = [f"model_{i:05d}.safetensors" for i in range(MAX_CATALOG_ITEMS)]

    @contextmanager
    def _fake_connected():
        yield fake_bridge

    verify_mod = _load_script("verify_lock")
    monkeypatch.setattr(verify_mod, "connected_bridge", _fake_connected)

    res = verify_mod.main(name="large_catalog", check_live=True)
    assert fake_bridge.list_model_folders.call_count == 0
    fake_bridge.list_models.assert_called_once_with("checkpoints", limit=MAX_CATALOG_ITEMS)
    assert res["success"] is True
    assert res["context"]["lock_valid"] is True
    assert res["context"]["drifts"] == []
    assert "model_catalog_truncated:checkpoints/z_tail.safetensors" in res["context"]["unverified_checks"]
    assert res["postcondition"]["verified"] is False


def test_verify_lock_rejects_partial_manifest_missing_models_or_custom_nodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wf_dir = tmp_path / "workflows"
    models_dir = tmp_path / "models"
    custom_dir = tmp_path / "custom_nodes"
    ckpt = models_dir / "checkpoints" / "qa.safetensors"
    ckpt.parent.mkdir(parents=True)
    ckpt.write_bytes(b"weights-v1")

    commit_v1 = "a" * 40
    commit_v2 = "b" * 40
    _make_git_dir(custom_dir / "qa_echo", commit_v1)

    wf = create_workflow(
        template="txt2img",
        operations=[
            {"op": "set_input", "node_id": "1", "input_name": "ckpt_name", "value": "qa.safetensors"},
            {"op": "add_node", "node_id": "8", "class_type": "DemoCustomNode", "inputs": {"image": ["6", 0]}},
        ],
    )["workflow"]
    object_info = _fake_object_info(python_module="custom_nodes.qa_echo")
    runtime_status = {"system": {"comfyui_version": "0.31.0"}}

    save_workflow(
        wf_dir,
        "partial_case",
        wf,
        models_root=models_dir,
        custom_nodes_root=custom_dir,
        object_info=object_info,
        runtime_status=runtime_status,
    )

    lock_path = wf_dir / "partial_case.lock.json"
    original_lock_text = lock_path.read_text(encoding="utf-8")

    monkeypatch.setenv("DCC_MCP_COMFYUI_WORKFLOW_DIR", str(wf_dir))
    monkeypatch.setenv("DCC_MCP_COMFYUI_MODELS_DIR", str(models_dir))
    monkeypatch.setenv("DCC_MCP_COMFYUI_CUSTOM_NODES_DIR", str(custom_dir))

    fake_bridge = MagicMock()
    fake_bridge.get_object_info.return_value = object_info
    fake_bridge.get_runtime_status.return_value = runtime_status

    @contextmanager
    def _fake_connected():
        yield fake_bridge

    verify_mod = _load_script("verify_lock")
    monkeypatch.setattr(verify_mod, "connected_bridge", _fake_connected)

    # Case 1: empty models list while checkpoint bytes changed.
    model_stripped = json.loads(original_lock_text)
    model_stripped["models"] = []
    lock_path.write_text(json.dumps(model_stripped, indent=2), encoding="utf-8")
    ckpt.write_bytes(b"changed")

    model_res = verify_mod.main(name="partial_case", check_live=True)
    assert model_res["success"] is False
    assert model_res["context"]["lock_valid"] is False
    assert any(
        item["kind"] == "model_lock_missing" and item["target"] == "checkpoints/qa.safetensors"
        for item in model_res["context"]["drifts"]
    )

    # Restore model & lock for case 2.
    ckpt.write_bytes(b"weights-v1")
    lock_path.write_text(original_lock_text, encoding="utf-8")

    # Case 2: empty custom_nodes map while pack HEAD commit changed.
    cn_stripped = json.loads(original_lock_text)
    cn_stripped["custom_nodes"] = {}
    lock_path.write_text(json.dumps(cn_stripped, indent=2), encoding="utf-8")
    _make_git_dir(custom_dir / "qa_echo", commit_v2)

    cn_res = verify_mod.main(name="partial_case", check_live=True)
    assert cn_res["success"] is False
    assert cn_res["context"]["lock_valid"] is False
    assert any(
        item["kind"] == "custom_node_lock_missing" and item["target"] == "qa_echo"
        for item in cn_res["context"]["drifts"]
    )

    # Case 3: both node_modules and custom_nodes emptied -> live object_info still catches custom pack.
    both_stripped = json.loads(original_lock_text)
    both_stripped["node_modules"] = {}
    both_stripped["custom_nodes"] = {}
    lock_path.write_text(json.dumps(both_stripped, indent=2), encoding="utf-8")

    both_res = verify_mod.main(name="partial_case", check_live=True)
    assert both_res["success"] is False
    assert both_res["context"]["lock_valid"] is False
    drift_kinds = {(item["kind"], item["target"]) for item in both_res["context"]["drifts"]}
    assert ("node_module_lock_missing", "DemoCustomNode") in drift_kinds
    assert ("custom_node_lock_missing", "qa_echo") in drift_kinds

    # Case 4: node_modules value nulled -> never falsely fully verified.
    _make_git_dir(custom_dir / "qa_echo", commit_v1)
    null_module = json.loads(original_lock_text)
    null_module["node_modules"]["SaveImage"] = None
    lock_path.write_text(json.dumps(null_module, indent=2), encoding="utf-8")

    null_res = verify_mod.main(name="partial_case", check_live=True)
    assert null_res["success"] is True
    assert "node_module:SaveImage" in null_res["context"]["unverified_checks"]
    assert null_res["postcondition"]["verified"] is False


def test_verify_lock_checks_duplicate_model_refs_and_folder_aliases(tmp_path: Path) -> None:
    wf_dir = tmp_path / "workflows"
    models_dir = tmp_path / "models"
    (models_dir / "checkpoints").mkdir(parents=True)
    (models_dir / "checkpoints" / "qa.safetensors").write_bytes(b"ckpt")
    (models_dir / "unet").mkdir(parents=True)
    (models_dir / "unet" / "model.safetensors").write_bytes(b"unet")

    wf = create_workflow(
        template="txt2img",
        operations=[
            {"op": "set_input", "node_id": "1", "input_name": "ckpt_name", "value": "qa.safetensors"},
            {
                "op": "add_node",
                "node_id": "8",
                "class_type": "CheckpointLoaderSimple",
                "inputs": {"ckpt_name": "qa.safetensors"},
            },
            {
                "op": "add_node",
                "node_id": "9",
                "class_type": "UNETLoader",
                "inputs": {"unet_name": "model.safetensors"},
            },
        ],
    )["workflow"]
    object_info = _fake_object_info()
    object_info["UNETLoader"] = {
        "input": {"required": {"unet_name": [["model.safetensors"]]}},
        "output": ["MODEL"],
        "python_module": "nodes",
    }
    runtime_status = {"system": {"comfyui_version": "0.31.0"}}

    save_workflow(
        wf_dir,
        "dup_alias",
        wf,
        models_root=models_dir,
        object_info=object_info,
        runtime_status=runtime_status,
        available_folders=["checkpoints", "unet"],
    )

    ok_report = verify_lock(
        wf_dir,
        "dup_alias",
        models_root=models_dir,
        object_info=object_info,
        runtime_status=runtime_status,
    )
    assert ok_report["lock_valid"] is True
    assert ok_report["drifts"] == []

    # Drop one duplicate checkpoint entry -> must fail closed for node "8".
    lock_path = wf_dir / "dup_alias.lock.json"
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    lock_data["models"] = [entry for entry in lock_data["models"] if entry.get("node_id") != "8"]
    lock_path.write_text(json.dumps(lock_data, indent=2), encoding="utf-8")

    missing_dup = verify_lock(
        wf_dir,
        "dup_alias",
        models_root=models_dir,
        object_info=object_info,
        runtime_status=runtime_status,
    )
    assert missing_dup["lock_valid"] is False
    assert any(
        item["kind"] == "model_lock_missing" and item["expected"]["node_id"] == "8" for item in missing_dup["drifts"]
    )


def test_offline_save_and_verify_lock_keep_null_node_modules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wf_dir = tmp_path / "workflows"
    monkeypatch.setenv("DCC_MCP_COMFYUI_WORKFLOW_DIR", str(wf_dir))
    wf = create_workflow(template="txt2img")["workflow"]

    save_mod = _load_script("save_workflow")
    verify_mod = _load_script("verify_lock")

    saved = save_mod.main(name="offline_case", workflow=wf, query_live=False)
    assert saved["success"] is True
    node_modules = saved["context"]["lock"]["node_modules"]
    expected_classes = {node["class_type"] for node in wf.values()}
    assert set(node_modules) == expected_classes
    assert all(val is None for val in node_modules.values())

    verified = verify_mod.main(name="offline_case", check_live=False)
    assert verified["success"] is True
    assert verified["context"]["lock_valid"] is True
    assert verified["context"]["drifts"] == []
    assert verified["postcondition"]["verified"] is False
    for cls in expected_classes:
        assert f"node_module:{cls}" in verified["context"]["unverified_checks"]

    # Removing a key explicitly must still fail closed with node_module_lock_missing.
    lock_path = wf_dir / "offline_case.lock.json"
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    lock_data["node_modules"].pop("SaveImage")
    lock_path.write_text(json.dumps(lock_data, indent=2), encoding="utf-8")

    missing = verify_mod.main(name="offline_case", check_live=False)
    assert missing["success"] is False
    assert missing["context"]["lock_valid"] is False
    assert any(
        item["kind"] == "node_module_lock_missing" and item["target"] == "SaveImage"
        for item in missing["context"]["drifts"]
    )


def test_verify_lock_detects_python_and_pytorch_runtime_drift(tmp_path: Path) -> None:
    wf_dir = tmp_path / "workflows"
    models_dir = tmp_path / "models"
    (models_dir / "checkpoints").mkdir(parents=True)
    (models_dir / "checkpoints" / "model.safetensors").write_bytes(b"ckpt")
    wf = create_workflow(template="txt2img")["workflow"]
    object_info = _fake_object_info()
    locked_runtime = {
        "system": {
            "comfyui_version": "0.31.0",
            "python_version": "3.12.10",
            "pytorch_version": "2.6.0",
        }
    }
    save_workflow(
        wf_dir,
        "runtime_fields",
        wf,
        models_root=models_dir,
        object_info=object_info,
        runtime_status=locked_runtime,
    )

    # Matching runtime passes cleanly.
    ok_report = verify_lock(
        wf_dir,
        "runtime_fields",
        models_root=models_dir,
        object_info=object_info,
        runtime_status=locked_runtime,
    )
    assert ok_report["lock_valid"] is True
    assert ok_report["drifts"] == []

    # Changed python_version and missing pytorch_version both produce runtime_version_mismatch.
    drifted = verify_lock(
        wf_dir,
        "runtime_fields",
        models_root=models_dir,
        object_info=object_info,
        runtime_status={
            "system": {
                "comfyui_version": "0.31.0",
                "python_version": "3.12.11",
            }
        },
    )
    assert drifted["lock_valid"] is False
    by_target = {item["target"]: item for item in drifted["drifts"] if item["kind"] == "runtime_version_mismatch"}
    assert set(by_target) == {"python_version", "pytorch_version"}
    assert by_target["python_version"]["expected"] == "3.12.10"
    assert by_target["python_version"]["actual"] == "3.12.11"
    assert by_target["pytorch_version"]["expected"] == "2.6.0"
    assert by_target["pytorch_version"]["actual"] is None


def test_save_workflow_preserves_backup_on_rollback_failure_and_ignores_post_commit_cleanup_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import dcc_mcp_comfyui.workflow_store as store_mod

    wf_dir = tmp_path / "workflows"
    wf_v1 = create_workflow(template="txt2img")["workflow"]
    wf_v2 = create_workflow(
        template="txt2img",
        operations=[{"op": "set_input", "node_id": "2", "input_name": "width", "value": 768}],
    )["workflow"]
    save_workflow(wf_dir, "rollback_guard", wf_v1)

    wf_path = wf_dir / "rollback_guard.json"
    orig_wf_bytes = wf_path.read_bytes()
    real_replace = os.replace
    real_read_json = store_mod._read_bounded_json
    readback_failed = {"value": False}

    def _fail_readback(path: Path, *, max_bytes: int, label: str):
        if path == wf_path:
            readback_failed["value"] = True
            raise WorkflowStoreError("forced readback failure")
        return real_read_json(path, max_bytes=max_bytes, label=label)

    def _fail_backup_restore(src: os.PathLike[str] | str, dst: os.PathLike[str] | str) -> None:
        if readback_failed["value"] and Path(dst) == wf_path:
            raise OSError("restore denied")
        real_replace(src, dst)

    monkeypatch.setattr(store_mod, "_read_bounded_json", _fail_readback)
    monkeypatch.setattr(os, "replace", _fail_backup_restore)

    with pytest.raises(WorkflowStoreError, match="rollback could not restore") as exc_info:
        save_workflow(wf_dir, "rollback_guard", wf_v2, overwrite=True)

    message = str(exc_info.value)
    assert "rollback_guard.json" in message
    assert str(wf_dir) not in message
    assert exc_info.value.__cause__ is not None

    retained = [p for p in wf_dir.glob(".rollback_guard.json.*.tmp")]
    assert len(retained) == 1
    assert retained[0].read_bytes() == orig_wf_bytes

    # Post-commit backup cleanup failure must not convert a committed save into an error.
    monkeypatch.setattr(store_mod, "_read_bounded_json", real_read_json)
    monkeypatch.setattr(os, "replace", real_replace)
    real_unlink = Path.unlink

    def _fail_cleanup(self: Path, missing_ok: bool = False) -> None:
        if self.name.startswith(".rollback_guard.") and self.suffix == ".tmp":
            raise PermissionError("unlink denied")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", _fail_cleanup)
    committed = save_workflow(wf_dir, "rollback_guard", wf_v2, overwrite=True)
    assert committed["saved"] is True
    assert committed["readback_verified"] is True


def test_save_workflow_bounds_existing_backup_read(tmp_path: Path) -> None:
    from dcc_mcp_comfyui.workflow_store import MAX_LOCK_BYTES, MAX_WORKFLOW_BYTES

    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir()
    wf = create_workflow(template="txt2img")["workflow"]

    (wf_dir / "too_big_wf.json").write_bytes(b"x" * (MAX_WORKFLOW_BYTES + 1))
    with pytest.raises(WorkflowStoreError, match="exceeds"):
        save_workflow(wf_dir, "too_big_wf", wf, overwrite=True)

    (wf_dir / "too_big_lock.lock.json").write_bytes(b"x" * (MAX_LOCK_BYTES + 1))
    with pytest.raises(WorkflowStoreError, match="exceeds"):
        save_workflow(wf_dir, "too_big_lock", wf, overwrite=True)


def test_workflow_write_lock_posix_honors_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import errno
    import sys
    import types

    import dcc_mcp_comfyui.workflow_store as store_mod

    flags_seen: list[int] = []

    class _FakeFcntl(types.ModuleType):
        LOCK_EX = 2
        LOCK_NB = 4
        LOCK_UN = 8

        @staticmethod
        def flock(fd: int, operation: int) -> None:
            flags_seen.append(operation)
            if operation & _FakeFcntl.LOCK_EX:
                raise BlockingIOError(errno.EAGAIN, "resource temporarily unavailable")

    monkeypatch.setitem(sys.modules, "fcntl", _FakeFcntl("fcntl"))
    monkeypatch.setattr(os, "name", "posix")

    with pytest.raises(WorkflowStoreError, match="timed out acquiring write lock"):
        with store_mod._workflow_write_lock(tmp_path, "contended", timeout=0.05):
            pass

    assert flags_seen
    assert all(flag == (_FakeFcntl.LOCK_EX | _FakeFcntl.LOCK_NB) for flag in flags_seen)


def test_save_workflow_backup_read_rejects_symlink_without_copying_outside_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import dcc_mcp_comfyui.workflow_store as store_mod

    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir()
    outside = tmp_path / "secret.json"
    outside.write_text('{"secret": "do-not-copy"}', encoding="utf-8")

    wf = create_workflow(template="txt2img")["workflow"]
    save_workflow(wf_dir, "linked", wf)
    wf_path = wf_dir / "linked.json"

    # Simulate a TOCTOU swap right after containment check (during build_lock_manifest).
    real_build = store_mod.build_lock_manifest

    def _swap_to_symlink(**kwargs):
        manifest = real_build(**kwargs)
        wf_path.unlink()
        try:
            wf_path.symlink_to(outside)
        except OSError:
            pytest.skip("symlinks are not permitted in this environment")
        return manifest

    monkeypatch.setattr(store_mod, "build_lock_manifest", _swap_to_symlink)

    with pytest.raises(WorkflowStoreError, match="must not be a symlink"):
        save_workflow(wf_dir, "linked", wf, overwrite=True)

    # Ensure no backup temp file leaked outside bytes.
    assert list(wf_dir.glob(".linked.json.*.tmp")) == []


def test_read_existing_file_nofollow_posix_rejects_eloop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import errno

    import dcc_mcp_comfyui.workflow_store as store_mod

    seen_flags: list[int] = []
    nofollow = getattr(os, "O_NOFOLLOW", 0x20000)
    nonblock = getattr(os, "O_NONBLOCK", 0x800)

    def _fake_open(path: str, flags: int) -> int:
        seen_flags.append(flags)
        raise OSError(errno.ELOOP, "Too many levels of symbolic links")

    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(os, "O_NOFOLLOW", nofollow, raising=False)
    monkeypatch.setattr(os, "O_NONBLOCK", nonblock, raising=False)
    monkeypatch.setattr(os, "open", _fake_open)

    with pytest.raises(WorkflowStoreError, match="must not be a symlink"):
        store_mod._read_existing_file_nofollow(tmp_path / "linked.json", max_bytes=1024, label="linked.json")

    assert seen_flags == [os.O_RDONLY | nofollow | nonblock]


def test_verify_lock_acquires_workflow_read_lock_only_around_pair_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import dcc_mcp_comfyui.workflow_store as store_mod

    wf_dir = tmp_path / "workflows"
    wf = create_workflow(template="txt2img")["workflow"]
    save_workflow(wf_dir, "pair_lock", wf)

    events: list[str] = []
    real_lock = store_mod._workflow_read_lock
    real_read = store_mod._read_bounded_json
    real_extract = store_mod.extract_model_references

    @contextmanager
    def _tracked_lock(root: Path, name: str, *, timeout: float = 10.0):
        events.append(f"lock_enter:{name}")
        with real_lock(root, name, timeout=timeout):
            yield
        events.append(f"lock_exit:{name}")

    def _tracked_read(path: Path, *, max_bytes: int, label: str):
        events.append(f"read:{label}")
        return real_read(path, max_bytes=max_bytes, label=label)

    def _tracked_extract(graph, *, available_folders=None):
        events.append("drift_checks_start")
        return real_extract(graph, available_folders=available_folders)

    monkeypatch.setattr(store_mod, "_workflow_read_lock", _tracked_lock)
    monkeypatch.setattr(store_mod, "_read_bounded_json", _tracked_read)
    monkeypatch.setattr(store_mod, "extract_model_references", _tracked_extract)

    report = verify_lock(wf_dir, "pair_lock", check_live=False)
    assert report["lock_valid"] is True
    assert events == [
        "lock_enter:pair_lock",
        "read:pair_lock.lock.json",
        "read:pair_lock.json",
        "lock_exit:pair_lock",
        "drift_checks_start",
    ]


def test_verify_lock_works_with_missing_or_unwritable_lock_file_and_retries_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import dcc_mcp_comfyui.workflow_store as store_mod

    wf_dir = tmp_path / "workflows"
    wf = create_workflow(template="txt2img")["workflow"]
    save_workflow(wf_dir, "readonly_case", wf)

    # Case 1: advisory lock file removed -> verify_lock must succeed without recreating it.
    lock_file = wf_dir / ".readonly_case.write.lock"
    lock_file.unlink(missing_ok=True)
    report_missing = verify_lock(wf_dir, "readonly_case", check_live=False)
    assert report_missing["lock_valid"] is True
    assert not lock_file.exists()

    # Case 2: advisory lock file cannot be opened (e.g. read-only mount / non-writable lock file).
    lock_file.write_bytes(b"")
    real_open = Path.open

    def _deny_lock_open(self: Path, mode: str = "r", *args, **kwargs):
        if self == lock_file:
            raise PermissionError("read-only filesystem")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _deny_lock_open)
    report_ro = verify_lock(wf_dir, "readonly_case", check_live=False)
    assert report_ro["lock_valid"] is True

    # Case 3: transient mixed read on first attempt retries once and succeeds on consistent second pair.
    wf_path = wf_dir / "readonly_case.json"
    real_read = store_mod._read_bounded_json
    wf_reads = {"count": 0}

    def _transient_read(path: Path, *, max_bytes: int, label: str):
        if path == wf_path and wf_reads["count"] == 0:
            wf_reads["count"] += 1
            return {"1": {"class_type": "SaveImage", "inputs": {}}}, b"{}"
        if path == wf_path:
            wf_reads["count"] += 1
        return real_read(path, max_bytes=max_bytes, label=label)

    monkeypatch.setattr(store_mod, "_read_bounded_json", _transient_read)
    report_retry = verify_lock(wf_dir, "readonly_case", check_live=False)
    assert report_retry["lock_valid"] is True
    assert wf_reads["count"] == 2
