"""Contract checks for the documented standard installation path."""

from pathlib import Path

REPO_ROOT = Path(__file__).parents[1]
DOCS = ("README.md", "README_zh.md", "install.md")
LEGACY_CLI = "dcc-mcp-cli list"


def _doc(name: str) -> str:
    return (REPO_ROOT / name).read_text(encoding="utf-8")


def test_docs_use_the_adapter_install_front_door() -> None:
    for name in DOCS:
        text = _doc(name)
        assert "dccmcp --version" in text
        assert "dccmcp install --dcc-type comfyui" in text
        assert "dccmcp install --dcc-type comfyui --execute --json" in text
        assert "dccmcp list" in text


def test_docs_do_not_teach_unsupported_commands() -> None:
    for name in DOCS:
        text = _doc(name)
        # The marketplace searches and installs Skill packages, not adapters.
        assert "marketplace install dcc-mcp-comfyui" not in text
        assert "marketplace search --query dcc-mcp-comfyui" not in text
        # `list` only accepts --gateway; the generic `mcp` commands only take --url.
        assert "dccmcp list --dcc-type" not in text


def test_mcp_generic_commands_have_no_dcc_type_flag() -> None:
    for name in DOCS:
        text = _doc(name)
        assert "mcp tools list --url http://127.0.0.1:9765/mcp --dcc-type" not in text
        assert "mcp tools call --url http://127.0.0.1:9765/mcp --dcc-type" not in text
    for name in ("README.md", "README_zh.md"):
        assert "--name get_features --json '{}'" in _doc(name)


def test_source_install_is_scoped_as_a_supplement() -> None:
    assert "### Host-side supplement" in _doc("README.md")
    assert "remains a host-side supplement" in _doc("install.md")


def test_legacy_alias_is_confined_to_the_generated_block() -> None:
    readme = _doc("README.md")
    start = "<!-- dcc-mcp-agent-quickstart:start -->"
    end = "<!-- dcc-mcp-agent-quickstart:end -->"
    generated = readme[readme.index(start) : readme.index(end)]
    maintained = readme.replace(generated, "")
    assert LEGACY_CLI in generated  # CI pins the canonical agent-plugins template.
    assert LEGACY_CLI not in maintained
    assert "dccmcp --version" in maintained


def test_installers_path_caveat_is_documented() -> None:
    for name in DOCS:
        text = _doc(name)
        assert "PATH" in text
        assert "new terminal" in text or "reopen the terminal" in text or "重新打开终端" in text
