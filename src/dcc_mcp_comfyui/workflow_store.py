"""Workspace-bounded workflow library, graph authoring, and provenance lock."""

from __future__ import annotations

import copy
import errno
import hashlib
import json
import logging
import os
import re
import stat
import tempfile
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence

from dcc_mcp_comfyui._contracts import (
    _FOLDER_ALIASES,
    MAX_WORKFLOW_BYTES,
    MAX_WORKFLOW_NODES,
    check_workflow_shape,
    is_model_input_name,
    is_workflow_link,
    resolve_model_folder,
)

LOCK_SCHEMA_VERSION = "1.0"
logger = logging.getLogger(__name__)
MAX_LOCK_BYTES = 1 * 1024 * 1024
MAX_LIST_WORKFLOWS = 500
MAX_AUTHORING_OPS = 256
MAX_MODEL_HASH_BYTES = 32 * 1024 * 1024 * 1024
MAX_GIT_REF_BYTES = 64 * 1024
MAX_PACKED_REFS_BYTES = 4 * 1024 * 1024
_HASH_CHUNK_BYTES = 1024 * 1024

_WORKFLOW_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_NODE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_HEX_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RUNTIME_LOCK_FIELDS = ("comfyui_version", "python_version", "pytorch_version")
_VALID_MODEL_HASH_STATUSES = frozenset({"hashed", "unconfigured", "missing", "invalid_path", "unreadable"})
_FAILED_MODEL_LOCK_STATUSES = frozenset({"missing", "invalid_path", "unreadable"})
_VALID_CUSTOM_NODE_STATUSES = frozenset({"git_commit", "no_git", "unconfigured", "missing", "invalid_path"})
_FAILED_CUSTOM_NODE_LOCK_STATUSES = frozenset({"missing", "invalid_path"})
_SUPPORTED_TEMPLATES = frozenset({"txt2img"})
_SUPPORTED_OPS = frozenset({"add_node", "remove_node", "set_input", "connect"})
_LOCK_SUFFIX = ".lock.json"


class WorkflowStoreError(ValueError):
    """Raised when a workflow library, authoring, or lock operation fails closed."""


def validate_workflow_name(name: str) -> str:
    """Validate one safe workflow logical name without path segments."""
    if not isinstance(name, str):
        raise WorkflowStoreError("workflow name must be a string")
    value = name.strip()
    if (
        not _WORKFLOW_NAME_RE.fullmatch(value)
        or ".." in value
        or value.lower().endswith(".lock")
        or value.lower().endswith(".json")
    ):
        raise WorkflowStoreError(
            "workflow name must match [A-Za-z0-9][A-Za-z0-9._-]{0,127} without '..' or '.json'/'.lock' suffix"
        )
    return value


def _validate_node_id(node_id: Any, *, field_name: str = "node_id") -> str:
    if isinstance(node_id, bool) or not isinstance(node_id, (str, int)):
        raise WorkflowStoreError(f"{field_name} must be a string or integer identifier")
    value = str(node_id).strip()
    if not _NODE_ID_RE.fullmatch(value):
        raise WorkflowStoreError(f"{field_name} must be a bounded node identifier")
    return value


def _validate_input_name(input_name: Any, *, field_name: str = "input_name") -> str:
    if not isinstance(input_name, str):
        raise WorkflowStoreError(f"{field_name} must be a string")
    value = input_name.strip()
    if not value or len(value) > 256 or "\x00" in value:
        raise WorkflowStoreError(f"{field_name} must be a bounded non-empty string")
    return value


def _resolve_root_dir(root: str | Path, *, must_exist: bool, label: str) -> Path:
    path = Path(root).expanduser()
    if must_exist:
        resolved = path.resolve(strict=True)
        if not resolved.is_dir():
            raise WorkflowStoreError(f"{label} must be an existing directory")
        return resolved
    resolved = path.resolve(strict=False)
    if resolved.exists() and not resolved.is_dir():
        raise WorkflowStoreError(f"{label} must be a directory")
    return resolved


def _resolve_within_root(root: Path, filename: str, *, label: str) -> Path:
    root_resolved = root.resolve()
    candidate = (root_resolved / filename).resolve(strict=False)
    try:
        candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise WorkflowStoreError(f"{label} escapes the configured root") from exc
    return candidate


def _canonical_json_bytes(data: Any) -> bytes:
    try:
        return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise WorkflowStoreError("value is not JSON serializable") from exc


def _formatted_json_bytes(data: Any) -> bytes:
    try:
        return (json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise WorkflowStoreError("value is not JSON serializable") from exc


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def canonical_workflow_sha256(workflow: Mapping[str, Any]) -> str:
    """Return the SHA-256 hex digest of canonical API-format workflow JSON."""
    return _sha256_bytes(_canonical_json_bytes(workflow))


def sha256_file(path: Path, *, max_bytes: int = MAX_MODEL_HASH_BYTES) -> tuple[str, int]:
    """Compute streaming SHA-256 digest and byte size of one regular file."""
    size = path.stat().st_size
    if size > max_bytes:
        raise WorkflowStoreError(f"file exceeds maximum hashable size ({size} > {max_bytes})")
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(_HASH_CHUNK_BYTES), b""):
            total += len(chunk)
            if total > max_bytes:
                raise WorkflowStoreError(f"file exceeds maximum hashable size ({total} > {max_bytes})")
            digest.update(chunk)
    return digest.hexdigest(), total


def _read_bounded_json(path: Path, *, max_bytes: int, label: str) -> tuple[Any, bytes]:
    if not path.is_file():
        raise WorkflowStoreError(f"{label} does not exist")
    size = path.stat().st_size
    if size > max_bytes:
        raise WorkflowStoreError(f"{label} exceeds the {max_bytes}-byte limit")
    raw = path.read_bytes()
    if len(raw) > max_bytes:
        raise WorkflowStoreError(f"{label} exceeds the {max_bytes}-byte limit")
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorkflowStoreError(f"{label} is not valid UTF-8 JSON") from exc
    return parsed, raw


def _read_existing_file_nofollow(path: Path, *, max_bytes: int, label: str) -> bytes | None:
    """Read an existing regular file without following symlinks, bounded to max_bytes."""
    if os.name == "nt":
        import ctypes
        import msvcrt

        generic_read = 0x80000000
        file_share_all = 0x00000001 | 0x00000002 | 0x00000004
        open_existing = 3
        file_flag_open_reparse_point = 0x00200000
        error_file_not_found = 2
        error_path_not_found = 3
        invalid_handle_value = ctypes.c_void_p(-1).value

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
        ]
        create_file.restype = ctypes.c_void_p
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [ctypes.c_void_p]
        close_handle.restype = ctypes.c_int

        handle = create_file(
            os.fspath(path),
            generic_read,
            file_share_all,
            None,
            open_existing,
            file_flag_open_reparse_point,
            None,
        )
        if handle == invalid_handle_value:
            err = ctypes.get_last_error()
            if err in (error_file_not_found, error_path_not_found):
                return None
            raise WorkflowStoreError(f"failed to open existing {label} safely (winerror {err})")
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except Exception:
            close_handle(handle)
            raise
    else:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(os.fspath(path), flags)
        except FileNotFoundError:
            return None
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise WorkflowStoreError(f"{label} must not be a symlink") from exc
            raise WorkflowStoreError(f"failed to open existing {label} safely") from exc

    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x00000400):
            raise WorkflowStoreError(f"{label} must not be a symlink")
        if not stat.S_ISREG(st.st_mode):
            raise WorkflowStoreError(f"{label} must be a regular file")
        if st.st_size > max_bytes:
            raise WorkflowStoreError(f"{label} exceeds the {max_bytes}-byte limit")
        raw = stream.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise WorkflowStoreError(f"{label} exceeds the {max_bytes}-byte limit")
        return raw


def _write_temp_bytes(target: Path, payload: bytes) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return tmp_path


@contextmanager
def _workflow_write_lock(root: Path, name: str, *, timeout: float = 10.0) -> Iterator[None]:
    """Acquire a cross-thread, cross-process advisory lock for one workflow name."""
    root.mkdir(parents=True, exist_ok=True)
    lock_filename = f".{name}.write.lock"
    lock_file = _resolve_within_root(root, lock_filename, label=lock_filename)
    with lock_file.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + timeout
            while True:
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise WorkflowStoreError(f"timed out acquiring write lock for workflow '{name}'") from exc
                    time.sleep(0.02)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                        raise
                    if time.monotonic() >= deadline:
                        raise WorkflowStoreError(f"timed out acquiring write lock for workflow '{name}'") from exc
                    time.sleep(0.02)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def _workflow_read_lock(root: Path, name: str, *, timeout: float = 10.0) -> Iterator[None]:
    """Acquire a non-creating read-side advisory lock when the lock file exists and is accessible."""
    lock_filename = f".{name}.write.lock"
    lock_file = _resolve_within_root(root, lock_filename, label=lock_filename)
    mode = "r+b" if os.name == "nt" else "rb"
    try:
        handle = lock_file.open(mode)
    except OSError:
        yield
        return

    with handle:
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + timeout
            while True:
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise WorkflowStoreError(f"timed out acquiring read lock for workflow '{name}'") from exc
                    time.sleep(0.02)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                        raise
                    if time.monotonic() >= deadline:
                        raise WorkflowStoreError(f"timed out acquiring read lock for workflow '{name}'") from exc
                    time.sleep(0.02)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _check_shape_or_raise(workflow: Any) -> int:
    errors, node_count = check_workflow_shape(
        workflow,
        max_nodes=MAX_WORKFLOW_NODES,
        max_bytes=MAX_WORKFLOW_BYTES,
    )
    if errors:
        raise WorkflowStoreError("; ".join(errors))
    return node_count


# -- templates & authoring --


def build_txt2img_template(
    *,
    checkpoint: str = "model.safetensors",
    positive_prompt: str = "a crisp studio product photograph",
    negative_prompt: str = "blurry, watermark",
    width: int = 512,
    height: int = 512,
    steps: int = 20,
    cfg: float = 7.0,
    seed: int = 0,
    sampler_name: str = "euler",
    scheduler: str = "normal",
    filename_prefix: str = "dcc_mcp",
) -> dict[str, Any]:
    """Return a minimal standard ComfyUI API-format txt2img workflow graph."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": checkpoint}},
        "2": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": positive_prompt, "clip": ["1", 1]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": negative_prompt, "clip": ["1", 1]}},
        "5": {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": sampler_name,
                "scheduler": scheduler,
                "denoise": 1.0,
                "model": ["1", 0],
                "positive": ["3", 0],
                "negative": ["4", 0],
                "latent_image": ["2", 0],
            },
        },
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": filename_prefix}},
    }


def _next_node_id(graph: Mapping[str, Any]) -> str:
    numeric_ids = [int(key) for key in graph if str(key).isdigit()]
    next_id = max(numeric_ids, default=0) + 1
    while str(next_id) in graph:
        next_id += 1
    return str(next_id)


def _apply_operation(graph: dict[str, Any], operation: Mapping[str, Any], index: int) -> dict[str, Any]:
    if not isinstance(operation, dict):
        raise WorkflowStoreError(f"operation[{index}] must be an object")
    op = operation.get("op")
    if not isinstance(op, str) or op not in _SUPPORTED_OPS:
        supported = ", ".join(sorted(_SUPPORTED_OPS))
        raise WorkflowStoreError(f"operation[{index}].op must be one of: {supported}")

    if op == "add_node":
        class_type = operation.get("class_type")
        if not isinstance(class_type, str) or not class_type.strip() or len(class_type) > 256:
            raise WorkflowStoreError(f"operation[{index}].class_type must be a bounded non-empty string")
        raw_inputs = operation.get("inputs", {})
        if not isinstance(raw_inputs, dict):
            raise WorkflowStoreError(f"operation[{index}].inputs must be an object")
        node_id = _validate_node_id(operation["node_id"]) if "node_id" in operation else _next_node_id(graph)
        if node_id in graph:
            raise WorkflowStoreError(f"operation[{index}]: node '{node_id}' already exists")
        graph[node_id] = {"class_type": class_type.strip(), "inputs": copy.deepcopy(raw_inputs)}
        return {"op": op, "node_id": node_id, "class_type": class_type.strip()}

    if op == "remove_node":
        node_id = _validate_node_id(operation.get("node_id"))
        if node_id not in graph:
            raise WorkflowStoreError(f"operation[{index}]: node '{node_id}' does not exist")
        for other_id, other_node in sorted(graph.items()):
            if other_id == node_id or not isinstance(other_node, dict):
                continue
            other_inputs = other_node.get("inputs", {})
            if not isinstance(other_inputs, dict):
                continue
            for input_name, value in other_inputs.items():
                if is_workflow_link(value) and str(value[0]) == node_id:
                    raise WorkflowStoreError(
                        f"operation[{index}]: cannot remove node '{node_id}' because "
                        f"node '{other_id}' input '{input_name}' references it"
                    )
        del graph[node_id]
        return {"op": op, "node_id": node_id}

    if op == "set_input":
        node_id = _validate_node_id(operation.get("node_id"))
        if node_id not in graph:
            raise WorkflowStoreError(f"operation[{index}]: node '{node_id}' does not exist")
        input_name = _validate_input_name(operation.get("input_name"))
        if "value" not in operation:
            raise WorkflowStoreError(f"operation[{index}].value is required for set_input")
        node = graph[node_id]
        if not isinstance(node, dict) or not isinstance(node.get("inputs"), dict):
            raise WorkflowStoreError(f"operation[{index}]: node '{node_id}' has no valid inputs object")
        _canonical_json_bytes(operation["value"])
        node["inputs"][input_name] = copy.deepcopy(operation["value"])
        return {"op": op, "node_id": node_id, "input_name": input_name}

    # op == "connect"
    from_node = _validate_node_id(operation.get("from_node"), field_name="from_node")
    to_node = _validate_node_id(operation.get("to_node"), field_name="to_node")
    to_input = _validate_input_name(operation.get("to_input"), field_name="to_input")
    raw_slot = operation.get("from_slot", 0)
    if isinstance(raw_slot, bool) or not isinstance(raw_slot, int) or raw_slot < 0:
        raise WorkflowStoreError(f"operation[{index}].from_slot must be a non-negative integer")
    if from_node not in graph:
        raise WorkflowStoreError(f"operation[{index}]: source node '{from_node}' does not exist")
    if to_node not in graph:
        raise WorkflowStoreError(f"operation[{index}]: target node '{to_node}' does not exist")
    target = graph[to_node]
    if not isinstance(target, dict) or not isinstance(target.get("inputs"), dict):
        raise WorkflowStoreError(f"operation[{index}]: target node '{to_node}' has no valid inputs object")
    target["inputs"][to_input] = [from_node, raw_slot]
    return {"op": op, "from_node": from_node, "from_slot": raw_slot, "to_node": to_node, "to_input": to_input}


def create_workflow(
    *,
    template: str | None = "txt2img",
    workflow: dict[str, Any] | None = None,
    operations: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Construct or modify an API-format workflow from a template or base graph."""
    if workflow is not None:
        _check_shape_or_raise(workflow)
        graph: dict[str, Any] = copy.deepcopy(workflow)
        used_template: str | None = None
    else:
        if template not in _SUPPORTED_TEMPLATES:
            supported = ", ".join(sorted(_SUPPORTED_TEMPLATES))
            raise WorkflowStoreError(f"template must be one of: {supported}")
        graph = build_txt2img_template()
        used_template = template

    ops = list(operations or ())
    if len(ops) > MAX_AUTHORING_OPS:
        raise WorkflowStoreError(f"operations exceeds the {MAX_AUTHORING_OPS}-operation limit")

    applied = [_apply_operation(graph, operation, index) for index, operation in enumerate(ops)]
    node_count = _check_shape_or_raise(graph)
    return {
        "workflow": graph,
        "workflow_sha256": canonical_workflow_sha256(graph),
        "node_count": node_count,
        "template": used_template,
        "operations_applied": len(applied),
        "applied": applied,
    }


# -- analysis & provenance helpers --


def extract_model_references(
    workflow: Mapping[str, Any],
    *,
    available_folders: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Extract sorted model references referenced by non-link node inputs."""
    refs: list[dict[str, Any]] = []
    for node_id in sorted(workflow, key=str):
        node = workflow[node_id]
        if not isinstance(node, dict):
            continue
        class_type = node.get("class_type")
        inputs = node.get("inputs")
        if not isinstance(class_type, str) or not isinstance(inputs, dict):
            continue
        for input_name in sorted(inputs, key=str):
            value = inputs[input_name]
            if is_workflow_link(value) or not isinstance(value, str) or not value.strip():
                continue
            if not is_model_input_name(class_type, input_name):
                continue
            folder = resolve_model_folder(class_type, input_name, available_folders=available_folders)
            refs.append(
                {
                    "node_id": str(node_id),
                    "class_type": class_type,
                    "input_name": input_name,
                    "model_folder": folder,
                    "name": value,
                }
            )
    return refs


def analyze_workflow(
    workflow: dict[str, Any],
    *,
    available_folders: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Return a structured static summary of a ComfyUI API-format workflow."""
    node_count = _check_shape_or_raise(workflow)
    node_ids = {str(node_id) for node_id in workflow}
    class_counter: Counter[str] = Counter()
    has_incoming: set[str] = set()
    has_outgoing: set[str] = set()
    links: list[dict[str, Any]] = []
    dangling_links: list[dict[str, Any]] = []

    for raw_node_id in sorted(workflow, key=str):
        node_id = str(raw_node_id)
        node = workflow[raw_node_id]
        if not isinstance(node, dict):
            continue
        class_type = node.get("class_type")
        if isinstance(class_type, str) and class_type.strip():
            class_counter[class_type] += 1
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for input_name in sorted(inputs, key=str):
            value = inputs[input_name]
            if not is_workflow_link(value):
                continue
            upstream_id = str(value[0])
            slot = value[1]
            edge = {
                "from_node": upstream_id,
                "from_slot": slot,
                "to_node": node_id,
                "to_input": input_name,
            }
            links.append(edge)
            if upstream_id not in node_ids or slot < 0:
                dangling_links.append(edge)
            else:
                has_incoming.add(node_id)
                has_outgoing.add(upstream_id)

    roots = sorted(node_ids - has_incoming)
    sinks = sorted(node_ids - has_outgoing)
    return {
        "workflow_sha256": canonical_workflow_sha256(workflow),
        "node_count": node_count,
        "class_types": {key: class_counter[key] for key in sorted(class_counter)},
        "roots": roots,
        "sinks": sinks,
        "link_count": len(links),
        "links": links,
        "dangling_links": dangling_links,
        "model_references": extract_model_references(workflow, available_folders=available_folders),
    }


def _safe_relative_model_path(model_name: str) -> PurePosixPath | None:
    normalized = str(model_name).strip().replace("\\", "/")
    if not normalized or ":" in normalized or "\x00" in normalized:
        return None
    rel = PurePosixPath(normalized)
    if rel.is_absolute() or any(part in {"", ".", ".."} for part in rel.parts):
        return None
    return rel


def _locate_model_file(models_root: Path, model_folder: str | None, model_name: str) -> tuple[Path | None, str]:
    """Resolve one model file strictly inside ``models_root``."""
    rel = _safe_relative_model_path(model_name)
    if rel is None or not model_folder:
        return None, "invalid_path"
    root_resolved = models_root.resolve()
    folders = [model_folder]
    for alias in _FOLDER_ALIASES.get(model_folder, ()):
        if alias not in folders:
            folders.append(alias)
    for key, aliases in _FOLDER_ALIASES.items():
        if model_folder in aliases and key not in folders:
            folders.append(key)

    for folder in folders:
        folder_rel = _safe_relative_model_path(folder)
        if folder_rel is None:
            continue
        candidate = (root_resolved / Path(*folder_rel.parts) / Path(*rel.parts)).resolve(strict=False)
        try:
            candidate.relative_to(root_resolved)
        except ValueError:
            return None, "invalid_path"
        if candidate.is_file():
            return candidate, "found"
    return None, "missing"


def read_git_head_commit(repo_dir: Path) -> str | None:
    """Safely read one repository's HEAD commit hash without spawning git."""
    git_entry = repo_dir / ".git"
    if git_entry.is_dir():
        git_dir = git_entry.resolve()
    elif git_entry.is_file():
        if git_entry.stat().st_size > MAX_GIT_REF_BYTES:
            return None
        content = git_entry.read_text(encoding="utf-8", errors="ignore").strip()
        if not content.startswith("gitdir:"):
            return None
        raw_target = content[len("gitdir:") :].strip()
        git_dir = (repo_dir / raw_target).resolve(strict=False)
        try:
            git_dir.relative_to(repo_dir.resolve())
        except ValueError:
            return None
    else:
        return None

    head_path = (git_dir / "HEAD").resolve(strict=False)
    try:
        head_path.relative_to(git_dir)
    except ValueError:
        return None
    if not head_path.is_file() or head_path.stat().st_size > MAX_GIT_REF_BYTES:
        return None
    head_text = head_path.read_text(encoding="utf-8", errors="ignore").strip()
    if _HEX_SHA_RE.fullmatch(head_text):
        return head_text
    if not head_text.startswith("ref:"):
        return None
    ref_name = head_text[len("ref:") :].strip()
    ref_rel = _safe_relative_model_path(ref_name)
    if ref_rel is None:
        return None
    ref_path = (git_dir / Path(*ref_rel.parts)).resolve(strict=False)
    try:
        ref_path.relative_to(git_dir)
    except ValueError:
        return None
    if ref_path.is_file() and ref_path.stat().st_size <= MAX_GIT_REF_BYTES:
        commit = ref_path.read_text(encoding="utf-8", errors="ignore").strip()
        if _HEX_SHA_RE.fullmatch(commit):
            return commit

    packed_refs = (git_dir / "packed-refs").resolve(strict=False)
    try:
        packed_refs.relative_to(git_dir)
    except ValueError:
        return None
    if packed_refs.is_file() and packed_refs.stat().st_size <= MAX_PACKED_REFS_BYTES:
        for line in packed_refs.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("^"):
                continue
            parts = stripped.split(None, 1)
            if len(parts) == 2 and parts[1] == ref_name and _HEX_SHA_RE.fullmatch(parts[0]):
                return parts[0]
    return None


def _model_folders_match(expected_folder: str | None, locked_folder: str | None) -> bool:
    if expected_folder is None:
        return True
    if not isinstance(locked_folder, str) or not locked_folder.strip():
        return False
    if locked_folder == expected_folder:
        return True
    if locked_folder in _FOLDER_ALIASES.get(expected_folder, ()):
        return True
    for canonical, aliases in _FOLDER_ALIASES.items():
        if expected_folder in aliases and (locked_folder == canonical or locked_folder in aliases):
            return True
    return False


def _model_lock_covers_ref(entry: Mapping[str, Any], ref: Mapping[str, Any]) -> bool:
    return (
        entry.get("node_id") == ref["node_id"]
        and entry.get("class_type") == ref["class_type"]
        and entry.get("input_name") == ref["input_name"]
        and entry.get("name") == ref["name"]
        and _model_folders_match(ref.get("model_folder"), entry.get("model_folder"))
    )


def _extract_custom_node_pack(python_module: str | None) -> str | None:
    if not isinstance(python_module, str):
        return None
    parts = python_module.strip().split(".")
    if len(parts) >= 2 and parts[0] == "custom_nodes" and parts[1]:
        pack = parts[1]
        if pack in {".", ".."} or any(ch in pack for ch in ("/", "\\", ":", "\x00")):
            return None
        return pack
    return None


def _extract_runtime_summary(runtime_status: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(runtime_status, Mapping):
        return None
    system = runtime_status.get("system")
    if not isinstance(system, Mapping):
        return None
    summary = {field: system[field] for field in _RUNTIME_LOCK_FIELDS if field in system}
    return summary or None


def build_lock_manifest(
    *,
    name: str,
    workflow: dict[str, Any],
    workflow_bytes: bytes,
    models_root: Path | None = None,
    custom_nodes_root: Path | None = None,
    object_info: Mapping[str, Any] | None = None,
    runtime_status: Mapping[str, Any] | None = None,
    available_folders: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Build a bounded provenance lock manifest for one API-format workflow."""
    node_count = _check_shape_or_raise(workflow)
    workflow_sha256 = canonical_workflow_sha256(workflow)
    workflow_file_sha256 = _sha256_bytes(workflow_bytes)

    node_classes = sorted(
        {
            node["class_type"]
            for node in workflow.values()
            if isinstance(node, dict) and isinstance(node.get("class_type"), str) and node["class_type"].strip()
        }
    )
    node_modules: dict[str, str | None] = {cls: None for cls in node_classes}
    custom_packs: set[str] = set()
    if isinstance(object_info, Mapping):
        for cls in node_classes:
            info = object_info.get(cls)
            if isinstance(info, Mapping):
                py_mod = info.get("python_module")
                mod_name = py_mod if isinstance(py_mod, str) and py_mod.strip() else None
                node_modules[cls] = mod_name
                pack = _extract_custom_node_pack(mod_name)
                if pack:
                    custom_packs.add(pack)

    custom_nodes: dict[str, dict[str, Any]] = {}
    cn_root = custom_nodes_root.resolve() if custom_nodes_root is not None else None
    for pack in sorted(custom_packs):
        if cn_root is None:
            custom_nodes[pack] = {"commit": None, "status": "unconfigured"}
            continue
        pack_dir = (cn_root / pack).resolve(strict=False)
        try:
            pack_dir.relative_to(cn_root)
        except ValueError:
            custom_nodes[pack] = {"commit": None, "status": "invalid_path"}
            continue
        if not pack_dir.is_dir():
            custom_nodes[pack] = {"commit": None, "status": "missing"}
            continue
        commit = read_git_head_commit(pack_dir)
        custom_nodes[pack] = {
            "commit": commit,
            "status": "git_commit" if commit else "no_git",
        }

    models_entries: list[dict[str, Any]] = []
    m_root = models_root.resolve() if models_root is not None else None
    for ref in extract_model_references(workflow, available_folders=available_folders):
        entry = dict(ref)
        if m_root is None:
            entry["sha256"] = None
            entry["size_bytes"] = None
            entry["hash_status"] = "unconfigured"
        else:
            located, locate_status = _locate_model_file(m_root, ref["model_folder"], ref["name"])
            if located is None:
                entry["sha256"] = None
                entry["size_bytes"] = None
                entry["hash_status"] = locate_status
            else:
                try:
                    digest, size_bytes = sha256_file(located)
                    entry["sha256"] = digest
                    entry["size_bytes"] = size_bytes
                    entry["hash_status"] = "hashed"
                except (OSError, WorkflowStoreError):
                    entry["sha256"] = None
                    entry["size_bytes"] = None
                    entry["hash_status"] = "unreadable"
        models_entries.append(entry)

    return {
        "schema_version": LOCK_SCHEMA_VERSION,
        "name": name,
        "workflow_file": f"{name}.json",
        "workflow_sha256": workflow_sha256,
        "workflow_file_sha256": workflow_file_sha256,
        "node_count": node_count,
        "locked_at": datetime.now(timezone.utc).isoformat(),
        "comfyui_runtime": _extract_runtime_summary(runtime_status),
        "node_modules": node_modules,
        "custom_nodes": custom_nodes,
        "models": models_entries,
    }


# -- workspace-bounded CRUD --


def list_workflows(workflow_root: str | Path, *, limit: int = 200) -> list[dict[str, Any]]:
    """List saved workflows inside the operator-configured root without leaking paths."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > MAX_LIST_WORKFLOWS:
        raise WorkflowStoreError(f"limit must be an integer between 1 and {MAX_LIST_WORKFLOWS}")
    root = _resolve_root_dir(workflow_root, must_exist=True, label="workflow_root")

    entries: list[dict[str, Any]] = []
    for child in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
        filename = child.name
        if filename.startswith(".") or not filename.endswith(".json") or filename.endswith(_LOCK_SUFFIX):
            continue
        stem = filename[:-5]
        try:
            name = validate_workflow_name(stem)
            resolved = _resolve_within_root(root, filename, label=filename)
        except WorkflowStoreError:
            continue
        if not resolved.is_file():
            continue

        lock_filename = f"{name}{_LOCK_SUFFIX}"
        lock_path = _resolve_within_root(root, lock_filename, label=lock_filename)
        has_lock = lock_path.is_file()
        locked_at: str | None = None
        workflow_sha256: str | None = None
        node_count: int | None = None
        if has_lock:
            try:
                lock_data, _ = _read_bounded_json(lock_path, max_bytes=MAX_LOCK_BYTES, label=lock_filename)
                if isinstance(lock_data, dict):
                    locked_at = lock_data.get("locked_at") if isinstance(lock_data.get("locked_at"), str) else None
                    sha = lock_data.get("workflow_sha256")
                    workflow_sha256 = sha if isinstance(sha, str) and _SHA256_RE.fullmatch(sha) else None
                    nc = lock_data.get("node_count")
                    node_count = nc if isinstance(nc, int) and not isinstance(nc, bool) else None
            except WorkflowStoreError:
                pass

        if node_count is None:
            try:
                wf_data, _ = _read_bounded_json(resolved, max_bytes=MAX_WORKFLOW_BYTES, label=filename)
                if isinstance(wf_data, dict) and "nodes" not in wf_data:
                    node_count = len(wf_data)
            except WorkflowStoreError:
                pass

        entries.append(
            {
                "name": name,
                "workflow_file": filename,
                "lock_file": lock_filename if has_lock else None,
                "has_lock": has_lock,
                "workflow_sha256": workflow_sha256,
                "locked_at": locked_at,
                "node_count": node_count,
                "size_bytes": resolved.stat().st_size,
            }
        )
        if len(entries) >= limit:
            break
    return entries


def get_workflow(workflow_root: str | Path, name: str) -> dict[str, Any]:
    """Read one saved API-format workflow and its optional lock manifest by name."""
    safe_name = validate_workflow_name(name)
    root = _resolve_root_dir(workflow_root, must_exist=True, label="workflow_root")
    wf_filename = f"{safe_name}.json"
    wf_path = _resolve_within_root(root, wf_filename, label=wf_filename)
    workflow, _ = _read_bounded_json(wf_path, max_bytes=MAX_WORKFLOW_BYTES, label=wf_filename)
    _check_shape_or_raise(workflow)

    lock_filename = f"{safe_name}{_LOCK_SUFFIX}"
    lock_path = _resolve_within_root(root, lock_filename, label=lock_filename)
    lock_data: dict[str, Any] | None = None
    if lock_path.is_file():
        parsed_lock, _ = _read_bounded_json(lock_path, max_bytes=MAX_LOCK_BYTES, label=lock_filename)
        if not isinstance(parsed_lock, dict):
            raise WorkflowStoreError(f"{lock_filename} must contain a JSON object")
        lock_data = parsed_lock

    return {
        "name": safe_name,
        "workflow_file": wf_filename,
        "lock_file": lock_filename if lock_data is not None else None,
        "has_lock": lock_data is not None,
        "workflow_sha256": canonical_workflow_sha256(workflow),
        "workflow": workflow,
        "lock": lock_data,
    }


def save_workflow(
    workflow_root: str | Path,
    name: str,
    workflow: dict[str, Any],
    *,
    overwrite: bool = False,
    dry_run: bool = False,
    models_root: str | Path | None = None,
    custom_nodes_root: str | Path | None = None,
    object_info: Mapping[str, Any] | None = None,
    runtime_status: Mapping[str, Any] | None = None,
    available_folders: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Atomically save a workflow and provenance lock with write-after-readback verification."""
    safe_name = validate_workflow_name(name)
    _check_shape_or_raise(workflow)
    root = _resolve_root_dir(workflow_root, must_exist=False, label="workflow_root")

    wf_filename = f"{safe_name}.json"
    lock_filename = f"{safe_name}{_LOCK_SUFFIX}"
    wf_path = _resolve_within_root(root, wf_filename, label=wf_filename)
    lock_path = _resolve_within_root(root, lock_filename, label=lock_filename)

    existed = wf_path.exists() or lock_path.exists()
    if existed and not overwrite and not dry_run:
        raise WorkflowStoreError(f"workflow '{safe_name}' already exists; set overwrite=true to replace it")

    workflow_bytes = _formatted_json_bytes(workflow)
    if len(workflow_bytes) > MAX_WORKFLOW_BYTES:
        raise WorkflowStoreError(f"serialized workflow exceeds the {MAX_WORKFLOW_BYTES}-byte limit")

    resolved_models = (
        _resolve_root_dir(models_root, must_exist=True, label="models_root") if models_root is not None else None
    )
    resolved_custom_nodes = (
        _resolve_root_dir(custom_nodes_root, must_exist=True, label="custom_nodes_root")
        if custom_nodes_root is not None
        else None
    )
    lock_manifest = build_lock_manifest(
        name=safe_name,
        workflow=workflow,
        workflow_bytes=workflow_bytes,
        models_root=resolved_models,
        custom_nodes_root=resolved_custom_nodes,
        object_info=object_info,
        runtime_status=runtime_status,
        available_folders=available_folders,
    )
    lock_bytes = _formatted_json_bytes(lock_manifest)
    if len(lock_bytes) > MAX_LOCK_BYTES:
        raise WorkflowStoreError(f"serialized lock manifest exceeds the {MAX_LOCK_BYTES}-byte limit")

    if dry_run:
        return {
            "name": safe_name,
            "workflow_file": wf_filename,
            "lock_file": lock_filename,
            "dry_run": True,
            "saved": False,
            "would_overwrite": existed,
            "overwrote": False,
            "readback_verified": False,
            "lock": lock_manifest,
        }

    with _workflow_write_lock(root, safe_name):
        existed = wf_path.exists() or lock_path.exists()
        if existed and not overwrite:
            raise WorkflowStoreError(f"workflow '{safe_name}' already exists; set overwrite=true to replace it")

        wf_tmp: Path | None = None
        lock_tmp: Path | None = None
        wf_backup: Path | None = None
        lock_backup: Path | None = None
        wf_replaced = False
        lock_replaced = False
        committed = False
        retained_backups: set[Path] = set()
        try:
            wf_tmp = _write_temp_bytes(wf_path, workflow_bytes)
            lock_tmp = _write_temp_bytes(lock_path, lock_bytes)
            existing_wf_bytes = _read_existing_file_nofollow(wf_path, max_bytes=MAX_WORKFLOW_BYTES, label=wf_filename)
            if existing_wf_bytes is not None:
                wf_backup = _write_temp_bytes(wf_path, existing_wf_bytes)
            existing_lock_bytes = _read_existing_file_nofollow(lock_path, max_bytes=MAX_LOCK_BYTES, label=lock_filename)
            if existing_lock_bytes is not None:
                lock_backup = _write_temp_bytes(lock_path, existing_lock_bytes)

            os.replace(wf_tmp, wf_path)
            wf_tmp = None
            wf_replaced = True
            os.replace(lock_tmp, lock_path)
            lock_tmp = None
            lock_replaced = True

            # Write-after-readback verification (fail closed if persisted bytes/hashes diverge).
            read_wf, read_wf_raw = _read_bounded_json(wf_path, max_bytes=MAX_WORKFLOW_BYTES, label=wf_filename)
            read_lock, read_lock_raw = _read_bounded_json(lock_path, max_bytes=MAX_LOCK_BYTES, label=lock_filename)
            if _sha256_bytes(read_wf_raw) != lock_manifest["workflow_file_sha256"]:
                raise WorkflowStoreError("write-after-readback failed: workflow file hash mismatch")
            if not isinstance(read_wf, dict) or canonical_workflow_sha256(read_wf) != lock_manifest["workflow_sha256"]:
                raise WorkflowStoreError("write-after-readback failed: canonical workflow hash mismatch")
            if _sha256_bytes(read_lock_raw) != _sha256_bytes(lock_bytes) or read_lock != lock_manifest:
                raise WorkflowStoreError("write-after-readback failed: lock manifest mismatch")
            committed = True
        except Exception as save_exc:
            restore_failures: list[str] = []
            if lock_replaced:
                try:
                    if lock_backup is not None:
                        os.replace(lock_backup, lock_path)
                        lock_backup = None
                    else:
                        lock_path.unlink(missing_ok=True)
                except OSError:
                    if lock_backup is not None:
                        retained_backups.add(lock_backup)
                        restore_failures.append(f"{lock_filename} (backup retained: {lock_backup.name})")
                    else:
                        restore_failures.append(f"{lock_filename} (remove failed)")
            if wf_replaced:
                try:
                    if wf_backup is not None:
                        os.replace(wf_backup, wf_path)
                        wf_backup = None
                    else:
                        wf_path.unlink(missing_ok=True)
                except OSError:
                    if wf_backup is not None:
                        retained_backups.add(wf_backup)
                        restore_failures.append(f"{wf_filename} (backup retained: {wf_backup.name})")
                    else:
                        restore_failures.append(f"{wf_filename} (remove failed)")
            if restore_failures:
                raise WorkflowStoreError(
                    f"save failed and rollback could not restore: {', '.join(restore_failures)}"
                ) from save_exc
            raise
        finally:
            for leftover in (wf_tmp, lock_tmp, wf_backup, lock_backup):
                if leftover is None or leftover in retained_backups:
                    continue
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    if committed:
                        logger.warning("Failed to remove temporary backup file '%s' after commit.", leftover.name)

    return {
        "name": safe_name,
        "workflow_file": wf_filename,
        "lock_file": lock_filename,
        "dry_run": False,
        "saved": True,
        "would_overwrite": existed,
        "overwrote": existed,
        "readback_verified": True,
        "lock": read_lock,
    }


def _validate_lock_schema(lock_data: Any, lock_filename: str) -> dict[str, Any]:
    if not isinstance(lock_data, dict):
        raise WorkflowStoreError(f"{lock_filename} must contain a JSON object")
    if lock_data.get("schema_version") != LOCK_SCHEMA_VERSION:
        raise WorkflowStoreError(f"{lock_filename} has unsupported schema_version")
    for field in ("workflow_sha256", "workflow_file_sha256"):
        value = lock_data.get(field)
        if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
            raise WorkflowStoreError(f"{lock_filename} has invalid '{field}'")

    if "comfyui_runtime" in lock_data and lock_data["comfyui_runtime"] is not None:
        runtime = lock_data["comfyui_runtime"]
        if not isinstance(runtime, dict):
            raise WorkflowStoreError(f"{lock_filename} field 'comfyui_runtime' must be an object or null")
        for field in _RUNTIME_LOCK_FIELDS:
            if field in runtime and runtime[field] is not None:
                if not isinstance(runtime[field], str) or not runtime[field].strip():
                    raise WorkflowStoreError(
                        f"{lock_filename} field 'comfyui_runtime.{field}' must be a non-empty string or null"
                    )

    if "node_modules" in lock_data:
        node_modules = lock_data["node_modules"]
        if not isinstance(node_modules, dict):
            raise WorkflowStoreError(f"{lock_filename} field 'node_modules' must be an object")
        for class_type, module_name in node_modules.items():
            if not isinstance(class_type, str) or not class_type.strip():
                raise WorkflowStoreError(f"{lock_filename} field 'node_modules' contains an invalid node class name")
            if module_name is not None and (not isinstance(module_name, str) or not module_name.strip()):
                raise WorkflowStoreError(
                    f"{lock_filename} field 'node_modules[{class_type!r}]' must be a non-empty string or null"
                )

    if "custom_nodes" in lock_data:
        custom_nodes = lock_data["custom_nodes"]
        if not isinstance(custom_nodes, dict):
            raise WorkflowStoreError(f"{lock_filename} field 'custom_nodes' must be an object")
        for pack, info in custom_nodes.items():
            if not isinstance(pack, str) or not pack.strip():
                raise WorkflowStoreError(f"{lock_filename} field 'custom_nodes' contains an invalid pack name")
            if not isinstance(info, dict):
                raise WorkflowStoreError(f"{lock_filename} field 'custom_nodes[{pack!r}]' must be an object")
            commit = info.get("commit")
            if commit is not None and (not isinstance(commit, str) or not _HEX_SHA_RE.fullmatch(commit)):
                raise WorkflowStoreError(f"{lock_filename} field 'custom_nodes[{pack!r}].commit' is invalid")
            status = info.get("status")
            if status is not None and (not isinstance(status, str) or status not in _VALID_CUSTOM_NODE_STATUSES):
                raise WorkflowStoreError(f"{lock_filename} field 'custom_nodes[{pack!r}].status' is invalid")
            if status == "git_commit" and commit is None:
                raise WorkflowStoreError(
                    f"{lock_filename} field 'custom_nodes[{pack!r}]' marks git_commit without a commit hash"
                )

    if "models" in lock_data:
        models = lock_data["models"]
        if not isinstance(models, list):
            raise WorkflowStoreError(f"{lock_filename} field 'models' must be a list")
        for index, entry in enumerate(models):
            if not isinstance(entry, dict):
                raise WorkflowStoreError(f"{lock_filename} field 'models[{index}]' must be an object")
            model_name = entry.get("name")
            if not isinstance(model_name, str) or not model_name.strip():
                raise WorkflowStoreError(f"{lock_filename} field 'models[{index}].name' must be a non-empty string")
            folder = entry.get("model_folder")
            if folder is not None and (not isinstance(folder, str) or not folder.strip()):
                raise WorkflowStoreError(
                    f"{lock_filename} field 'models[{index}].model_folder' must be a non-empty string or null"
                )
            sha = entry.get("sha256")
            if sha is not None and (not isinstance(sha, str) or not _SHA256_RE.fullmatch(sha)):
                raise WorkflowStoreError(f"{lock_filename} field 'models[{index}].sha256' is invalid")
            size_bytes = entry.get("size_bytes")
            if size_bytes is not None and (
                isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes < 0
            ):
                raise WorkflowStoreError(
                    f"{lock_filename} field 'models[{index}].size_bytes' must be a non-negative integer or null"
                )
            hash_status = entry.get("hash_status")
            if hash_status is not None and (
                not isinstance(hash_status, str) or hash_status not in _VALID_MODEL_HASH_STATUSES
            ):
                raise WorkflowStoreError(f"{lock_filename} field 'models[{index}].hash_status' is invalid")
            if hash_status == "hashed" and sha is None:
                raise WorkflowStoreError(
                    f"{lock_filename} field 'models[{index}]' marks hashed without a sha256 digest"
                )

    return lock_data


def load_lock_manifest(workflow_root: str | Path, name: str) -> dict[str, Any]:
    """Read and strictly validate one saved workflow lock manifest."""
    safe_name = validate_workflow_name(name)
    root = _resolve_root_dir(workflow_root, must_exist=True, label="workflow_root")
    lock_filename = f"{safe_name}{_LOCK_SUFFIX}"
    lock_path = _resolve_within_root(root, lock_filename, label=lock_filename)
    raw_lock, _ = _read_bounded_json(lock_path, max_bytes=MAX_LOCK_BYTES, label=lock_filename)
    return _validate_lock_schema(raw_lock, lock_filename)


def verify_lock(
    workflow_root: str | Path,
    name: str,
    *,
    models_root: str | Path | None = None,
    custom_nodes_root: str | Path | None = None,
    object_info: Mapping[str, Any] | None = None,
    runtime_status: Mapping[str, Any] | None = None,
    folder_models: Mapping[str, Sequence[str]] | None = None,
    truncated_folders: Sequence[str] | set[str] | frozenset[str] | None = None,
    check_live: bool = True,
) -> dict[str, Any]:
    """Verify a saved workflow and its provenance lock; fails closed on missing files or drift."""
    safe_name = validate_workflow_name(name)
    root = _resolve_root_dir(workflow_root, must_exist=True, label="workflow_root")
    wf_filename = f"{safe_name}.json"
    lock_filename = f"{safe_name}{_LOCK_SUFFIX}"
    wf_path = _resolve_within_root(root, wf_filename, label=wf_filename)
    lock_path = _resolve_within_root(root, lock_filename, label=lock_filename)

    for attempt in range(2):
        with _workflow_read_lock(root, safe_name):
            raw_lock, _ = _read_bounded_json(lock_path, max_bytes=MAX_LOCK_BYTES, label=lock_filename)
            lock_data = _validate_lock_schema(raw_lock, lock_filename)
            workflow, workflow_raw = _read_bounded_json(wf_path, max_bytes=MAX_WORKFLOW_BYTES, label=wf_filename)
        _check_shape_or_raise(workflow)
        actual_file_sha = _sha256_bytes(workflow_raw)
        expected_file_sha = lock_data["workflow_file_sha256"]
        actual_wf_sha = canonical_workflow_sha256(workflow)
        expected_wf_sha = lock_data["workflow_sha256"]
        if (actual_file_sha == expected_file_sha and actual_wf_sha == expected_wf_sha) or attempt == 1:
            break

    drifts: list[dict[str, Any]] = []
    unverified_checks: list[str] = []
    truncated_folder_set = set(truncated_folders or ())

    if actual_file_sha != expected_file_sha:
        drifts.append(
            {
                "kind": "workflow_file_hash_mismatch",
                "target": wf_filename,
                "expected": expected_file_sha,
                "actual": actual_file_sha,
                "message": "Workflow file bytes differ from the locked SHA-256.",
            }
        )

    if actual_wf_sha != expected_wf_sha:
        drifts.append(
            {
                "kind": "workflow_hash_mismatch",
                "target": safe_name,
                "expected": expected_wf_sha,
                "actual": actual_wf_sha,
                "message": "Canonical workflow graph differs from the locked SHA-256.",
            }
        )

    resolved_models = (
        _resolve_root_dir(models_root, must_exist=True, label="models_root") if models_root is not None else None
    )
    resolved_custom_nodes = (
        _resolve_root_dir(custom_nodes_root, must_exist=True, label="custom_nodes_root")
        if custom_nodes_root is not None
        else None
    )

    locked_models = lock_data.get("models", [])
    expected_model_refs = extract_model_references(workflow)
    for ref in expected_model_refs:
        if not any(_model_lock_covers_ref(entry, ref) for entry in locked_models):
            target = f"{ref['model_folder']}/{ref['name']}" if ref.get("model_folder") else ref["name"]
            drifts.append(
                {
                    "kind": "model_lock_missing",
                    "target": target,
                    "expected": {
                        "node_id": ref["node_id"],
                        "class_type": ref["class_type"],
                        "input_name": ref["input_name"],
                        "name": ref["name"],
                    },
                    "actual": None,
                    "message": (
                        f"Lock manifest is missing model reference '{ref['name']}' "
                        f"for node '{ref['node_id']}' ({ref['class_type']}.{ref['input_name']})."
                    ),
                }
            )
    for entry in locked_models:
        model_name = entry["name"]
        folder = entry.get("model_folder")
        expected_hash = entry.get("sha256")
        hash_status = entry.get("hash_status")
        target = f"{folder}/{model_name}" if folder else model_name
        if isinstance(expected_hash, str):
            if resolved_models is None:
                drifts.append(
                    {
                        "kind": "model_unconfigured",
                        "target": target,
                        "expected": expected_hash,
                        "actual": None,
                        "message": "Locked model hash cannot be verified because models dir is not configured.",
                    }
                )
                continue
            located, locate_status = _locate_model_file(resolved_models, folder, model_name)
            if located is None:
                drifts.append(
                    {
                        "kind": "model_invalid_path" if locate_status == "invalid_path" else "model_missing",
                        "target": target,
                        "expected": expected_hash,
                        "actual": None,
                        "message": f"Locked model is {locate_status.replace('_', ' ')}.",
                    }
                )
                continue
            try:
                actual_hash, _ = sha256_file(located)
            except (OSError, WorkflowStoreError) as exc:
                drifts.append(
                    {
                        "kind": "model_unreadable",
                        "target": target,
                        "expected": expected_hash,
                        "actual": None,
                        "message": f"Locked model could not be hashed: {type(exc).__name__}.",
                    }
                )
                continue
            if actual_hash != expected_hash:
                drifts.append(
                    {
                        "kind": "model_hash_mismatch",
                        "target": target,
                        "expected": expected_hash,
                        "actual": actual_hash,
                        "message": "Model file SHA-256 differs from the locked hash.",
                    }
                )
        elif hash_status in _FAILED_MODEL_LOCK_STATUSES:
            drifts.append(
                {
                    "kind": f"model_{hash_status}",
                    "target": target,
                    "expected": "hashed",
                    "actual": None,
                    "message": f"Lock recorded model provenance status as '{hash_status}'.",
                }
            )
        elif check_live:
            live_models = folder_models.get(folder) if (folder and isinstance(folder_models, Mapping)) else None
            if not isinstance(live_models, Sequence) or isinstance(live_models, (str, bytes)):
                drifts.append(
                    {
                        "kind": "model_catalog_unavailable",
                        "target": target,
                        "expected": model_name,
                        "actual": None,
                        "message": "Live ComfyUI model catalog could not be queried to verify this unhashed model.",
                    }
                )
            elif model_name not in live_models:
                if folder in truncated_folder_set:
                    unverified_checks.append(f"model_catalog_truncated:{target}")
                else:
                    drifts.append(
                        {
                            "kind": "model_missing",
                            "target": target,
                            "expected": model_name,
                            "actual": None,
                            "message": "Model is no longer present in the live ComfyUI model catalog.",
                        }
                    )
        else:
            unverified_checks.append(f"model_hash:{target}")

    workflow_classes = sorted(
        {
            node["class_type"]
            for node in workflow.values()
            if isinstance(node, dict) and isinstance(node.get("class_type"), str) and node["class_type"].strip()
        }
    )
    locked_modules = lock_data.get("node_modules", {})
    for class_type in workflow_classes:
        if class_type not in locked_modules:
            drifts.append(
                {
                    "kind": "node_module_lock_missing",
                    "target": class_type,
                    "expected": "python_module",
                    "actual": None,
                    "message": f"Lock manifest is missing python_module record for node class '{class_type}'.",
                }
            )
        elif locked_modules[class_type] is None:
            unverified_checks.append(f"node_module:{class_type}")
    if locked_modules:
        if check_live:
            if not isinstance(object_info, Mapping):
                drifts.append(
                    {
                        "kind": "node_catalog_unavailable",
                        "target": "node_modules",
                        "expected": sorted(locked_modules),
                        "actual": None,
                        "message": "Live ComfyUI object_info is unavailable to verify locked node modules.",
                    }
                )
            else:
                for class_type, expected_module in sorted(locked_modules.items()):
                    live_info = object_info.get(class_type)
                    if not isinstance(live_info, Mapping):
                        drifts.append(
                            {
                                "kind": "node_missing",
                                "target": class_type,
                                "expected": expected_module,
                                "actual": None,
                                "message": f"Node class '{class_type}' is no longer available in ComfyUI.",
                            }
                        )
                        continue
                    live_module = live_info.get("python_module")
                    live_mod_str = live_module if isinstance(live_module, str) and live_module.strip() else None
                    if expected_module is not None and live_mod_str != expected_module:
                        drifts.append(
                            {
                                "kind": "node_module_mismatch",
                                "target": class_type,
                                "expected": expected_module,
                                "actual": live_mod_str,
                                "message": f"Node class '{class_type}' changed python_module.",
                            }
                        )
        else:
            unverified_checks.append("node_modules")

    locked_runtime = lock_data.get("comfyui_runtime")
    has_locked_runtime = isinstance(locked_runtime, Mapping) and any(
        locked_runtime.get(field) is not None for field in _RUNTIME_LOCK_FIELDS
    )
    if has_locked_runtime:
        if check_live:
            if not isinstance(runtime_status, Mapping):
                drifts.append(
                    {
                        "kind": "runtime_status_unavailable",
                        "target": "comfyui_runtime",
                        "expected": dict(locked_runtime),
                        "actual": None,
                        "message": "Live ComfyUI runtime status is unavailable to verify the locked runtime.",
                    }
                )
            else:
                live_runtime = _extract_runtime_summary(runtime_status) or {}
                for field in _RUNTIME_LOCK_FIELDS:
                    locked_value = locked_runtime.get(field)
                    if locked_value is None:
                        continue
                    live_value = live_runtime.get(field)
                    if live_value != locked_value:
                        drifts.append(
                            {
                                "kind": "runtime_version_mismatch",
                                "target": field,
                                "expected": locked_value,
                                "actual": live_value,
                                "message": f"ComfyUI runtime field '{field}' differs from the locked runtime.",
                            }
                        )
        else:
            unverified_checks.append("comfyui_runtime")

    locked_custom_nodes = lock_data.get("custom_nodes", {})
    required_custom_packs: set[str] = set()
    for class_type in workflow_classes:
        pack = _extract_custom_node_pack(locked_modules.get(class_type))
        if pack:
            required_custom_packs.add(pack)
        if check_live and isinstance(object_info, Mapping):
            live_info = object_info.get(class_type)
            if isinstance(live_info, Mapping):
                live_pack = _extract_custom_node_pack(live_info.get("python_module"))
                if live_pack:
                    required_custom_packs.add(live_pack)
    for pack in sorted(required_custom_packs):
        if pack not in locked_custom_nodes:
            drifts.append(
                {
                    "kind": "custom_node_lock_missing",
                    "target": pack,
                    "expected": "git_commit",
                    "actual": None,
                    "message": f"Lock manifest is missing provenance record for custom node pack '{pack}'.",
                }
            )
    for pack, info in sorted(locked_custom_nodes.items()):
        expected_commit = info.get("commit")
        status = info.get("status")
        if isinstance(expected_commit, str):
            if resolved_custom_nodes is None:
                drifts.append(
                    {
                        "kind": "custom_node_unconfigured",
                        "target": pack,
                        "expected": expected_commit,
                        "actual": None,
                        "message": (
                            "Locked custom node commit cannot be verified because custom_nodes dir is not configured."
                        ),
                    }
                )
                continue
            pack_dir = (resolved_custom_nodes / pack).resolve(strict=False)
            try:
                pack_dir.relative_to(resolved_custom_nodes)
            except ValueError:
                drifts.append(
                    {
                        "kind": "custom_node_invalid_path",
                        "target": pack,
                        "expected": expected_commit,
                        "actual": None,
                        "message": "Custom node pack name escapes configured root.",
                    }
                )
                continue
            if not pack_dir.is_dir():
                drifts.append(
                    {
                        "kind": "custom_node_missing",
                        "target": pack,
                        "expected": expected_commit,
                        "actual": None,
                        "message": f"Custom node pack '{pack}' is missing.",
                    }
                )
                continue
            actual_commit = read_git_head_commit(pack_dir)
            if actual_commit != expected_commit:
                drifts.append(
                    {
                        "kind": "custom_node_commit_mismatch",
                        "target": pack,
                        "expected": expected_commit,
                        "actual": actual_commit,
                        "message": f"Custom node pack '{pack}' git HEAD commit drifted.",
                    }
                )
        elif status in _FAILED_CUSTOM_NODE_LOCK_STATUSES:
            drifts.append(
                {
                    "kind": f"custom_node_{status}",
                    "target": pack,
                    "expected": "git_commit",
                    "actual": None,
                    "message": f"Lock recorded custom node '{pack}' provenance status as '{status}'.",
                }
            )
        elif status in {"unconfigured", "no_git", None}:
            unverified_checks.append(f"custom_node_commit:{pack}")

    return {
        "lock_valid": len(drifts) == 0,
        "name": safe_name,
        "workflow_file": wf_filename,
        "lock_file": lock_filename,
        "workflow_sha256": actual_wf_sha,
        "locked_workflow_sha256": expected_wf_sha,
        "drifts": drifts,
        "checked_live": bool(check_live),
        "unverified_checks": sorted(set(unverified_checks)),
    }
