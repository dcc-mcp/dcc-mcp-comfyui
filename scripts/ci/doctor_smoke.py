"""CI smoke for the Install SOP doctor/verify JSON contract and exit codes."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from dcc_mcp_core.deployment import validate_install_sop_report


def _run(*args: str) -> tuple[int, dict[str, Any]]:
    completed = subprocess.run(
        [sys.executable, "-c", "from dcc_mcp_comfyui.cli import main; raise SystemExit(main())", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    report = json.loads(completed.stdout)
    validate_install_sop_report(report)
    assert report["exit_code"] == completed.returncode, (report["exit_code"], completed.returncode)
    assert report["schema_version"] == 1
    assert report["dcc_type"] == "comfyui"
    assert report["min_core_version"] == "0.22.2"
    assert report["min_comfyui_version"] == "0.32.0"
    assert report["min_python_version"] == "3.10"
    assert isinstance(report["verify"]["directly_usable"], bool)
    return completed.returncode, report


def main() -> None:
    """Assert the bounded doctor failure contract with no ComfyUI host required."""
    with tempfile.TemporaryDirectory(prefix="comfyui-doctor-smoke-") as temp:
        receipt = Path(temp) / "receipt.json"
        base_url = "http://127.0.0.1:9"
        common = (
            "--json",
            "--comfyui-base-url",
            base_url,
            "--python",
            sys.executable,
            "--receipt-path",
            str(receipt),
        )
        code, report = _run("doctor", *common)
        assert code == 40, report
        assert report["status"] == "failed"
        assert report["verify"]["directly_usable"] is False
        assert report["verify"]["failure_reason"] == "endpoint_unreachable"
        assert report["runtime"]["comfyui_version"] is None
        assert report["runtime"]["core_version"] == report["core_version"]
        assert (
            report["runtime"]["python_version"]
            == f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        )
        assert report["steps"] == [
            {"id": "python-import", "status": "passed"},
            {"id": "sync-config", "status": "optional"},
            {"id": "typed-connectivity", "status": "failed"},
        ]
        assert report["next_steps"][0]["id"] == "start-comfyui"
        start_command = report["next_steps"][0]["command"]
        assert start_command[:3] == ["dcc-mcp-comfyui", "doctor", "--json"]
        assert all(isinstance(arg, str) and arg.strip() and "[" not in arg for arg in start_command)
        assert start_command[start_command.index("--comfyui-base-url") + 1] == base_url
        assert start_command[start_command.index("--python") + 1] == sys.executable
        assert start_command[start_command.index("--receipt-path") + 1] == str(receipt)

        code, report = _run("verify", *common, "--comfyui-base-url", "http://user:pass@127.0.0.1:8188/api")
        assert code == 10, report
        assert report["verify"]["failure_reason"] == "base_url_invalid"
        origin_step = report["next_steps"][0]
        assert origin_step["id"] == "set-comfyui-origin"
        assert origin_step["command"][:3] == ["dcc-mcp-comfyui", "verify", "--json"]
        assert origin_step["command"][origin_step["command"].index("--comfyui-base-url") + 1] == "<COMFYUI_HTTP_ORIGIN>"


if __name__ == "__main__":
    main()
