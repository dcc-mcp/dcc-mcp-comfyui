"""Parsed workflow security, dependency, and release provenance contracts."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from yaml.resolver import BaseResolver

ROOT = Path(__file__).parents[1]
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
RELEASE_WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
SHA = re.compile(r"^[0-9a-f]{40}$")
HEAD_SOURCE_BINDING = 'test "$(git rev-parse HEAD)" = "$source_sha"'
GH_UPLOAD_COMMAND = 'gh release upload "$TAG" dist/*.whl dist/*.tar.gz --repo "$GITHUB_REPOSITORY"'
ARTIFACT_METADATA_COMMAND = 'artifact_metadata="$(gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/$ARTIFACT_ID")"'
ARTIFACT_ARCHIVE_COMMAND = 'gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/$ARTIFACT_ID/zip" > "$artifact_archive"'
RAW_ARTIFACT_DIGEST_GUARD = '[[ "$ARTIFACT_DIGEST" =~ ^[0-9a-f]{64}$ ]]'
ARTIFACT_DIGEST_COMMAND = 'test "$(sha256sum "$artifact_archive" | cut -d\' \' -f1)" = "$ARTIFACT_DIGEST"'
ARTIFACT_ID_COMMAND = 'test "$(jq -r \'.id // empty\' <<< "$artifact_metadata")" = "$ARTIFACT_ID"'
ARTIFACT_METADATA_DIGEST_COMMAND = (
    'test "$(jq -r \'.digest // empty\' <<< "$artifact_metadata")" = "sha256:$ARTIFACT_DIGEST"'
)
ARTIFACT_EXPIRATION_FILTER = 'has("expired") and (.expired | type == "boolean" and . == false)'
ARTIFACT_EXPIRATION_COMMAND = f"jq -e '{ARTIFACT_EXPIRATION_FILTER}' <<< \"$artifact_metadata\" > /dev/null"
ARTIFACT_HEAD_COMMAND = 'test "$(jq -r \'.workflow_run.head_sha // empty\' <<< "$artifact_metadata")" = "$SOURCE_SHA"'
ARTIFACT_URL_COMMAND = (
    'test "$(jq -r \'.archive_download_url // empty\' <<< "$artifact_metadata")" = '
    '"https://api.github.com/repos/$GITHUB_REPOSITORY/actions/artifacts/$ARTIFACT_ID/zip"'
)
FINAL_VERIFIER_TAIL = ["sha256sum --check dist/SHA256SUMS", "rm dist/SHA256SUMS"]

PINNED_ACTIONS = {
    "googleapis/release-please-action": "45996ed1f6d02564a971a2fa1b5860e934307cf7",
    "actions/checkout": "d23441a48e516b6c34aea4fa41551a30e30af803",
    "actions/setup-python": "ece7cb06caefa5fff74198d8649806c4678c61a1",
    "actions/upload-artifact": "ea165f8d65b6e75b540449e92b4886f43607fa02",
    "actions/download-artifact": "d3f86a106a0bac45b974a628896c90dbdf5c8093",
    "pypa/gh-action-pypi-publish": "dc37677b2e1c63e2034f94d8a5b11f265b73ba33",
}


class _UniqueKeyLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        event = self.peek_event()
        if getattr(event, "anchor", None) is not None:
            raise AssertionError("YAML anchors and aliases are forbidden")
        if getattr(event, "tag", None) is not None:
            raise AssertionError("explicit YAML tags are forbidden")
        return super().compose_node(parent, index)


_BOOL_TAG = "tag:yaml.org,2002:bool"
_UniqueKeyLoader.yaml_implicit_resolvers = {
    prefix: [resolver for resolver in resolvers if resolver[0] != _BOOL_TAG]
    for prefix, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_UniqueKeyLoader.add_implicit_resolver(
    _BOOL_TAG,
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)


def _construct_unique_mapping(loader, node, deep=False):
    for key_node, _ in node.value:
        if key_node.tag == "tag:yaml.org,2002:merge" or key_node.value == "<<":
            raise AssertionError("YAML merge keys are forbidden")
    mapping = {}
    for key, value in loader.construct_pairs(node, deep=deep):
        if key in mapping:
            raise AssertionError(f"duplicate YAML mapping key: {key}")
        mapping[key] = value
    return mapping


_UniqueKeyLoader.add_constructor(BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping)


def _load_workflow(text: str) -> dict:
    workflow = yaml.load(text, Loader=_UniqueKeyLoader)
    assert isinstance(workflow, dict)
    return workflow


def _steps(job: dict) -> list[dict]:
    return [step for step in job["steps"] if isinstance(step, dict)]


def _step(job: dict, name: str) -> tuple[int, dict]:
    matches = [(index, step) for index, step in enumerate(_steps(job)) if step.get("name") == name]
    assert len(matches) == 1, f"expected exactly one structured step: {name}"
    return matches[0]


def _run_lines(step: dict) -> list[str]:
    run = step.get("run")
    assert isinstance(run, str)
    return [line.strip() for line in run.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def _replace_once_in_job(text: str, job_name: str, old: str, new: str) -> str:
    marker = f"  {job_name}:\n"
    start = text.index(marker) + len(marker)
    next_job = re.search(r"(?m)^  [a-z][a-z0-9-]*:\n", text[start:])
    end = len(text) if next_job is None else start + next_job.start()
    job_text = text[start:end]
    assert job_text.count(old) == 1
    return text[:start] + job_text.replace(old, new, 1) + text[end:]


def _assert_unique_steps(job_name: str, job: dict) -> None:
    names = [step["name"] for step in _steps(job) if "name" in step]
    ids = [step["id"] for step in _steps(job) if "id" in step]
    assert len(names) == len(set(names)), f"duplicate step name in {job_name}"
    assert len(ids) == len(set(ids)), f"duplicate step id in {job_name}"


def _assert_pinned_actions(jobs: dict) -> None:
    for job in jobs.values():
        for step in _steps(job):
            uses = step.get("uses")
            if not uses:
                continue
            owner, value = uses.split("@", 1)
            assert SHA.fullmatch(value), uses
            assert value == PINNED_ACTIONS[owner], uses


def _validate_digest_fixture(raw_digest: str, api_digest: str, archive_digest: str) -> None:
    assert re.fullmatch(r"[0-9a-f]{64}", raw_digest)
    assert api_digest == f"sha256:{raw_digest}"
    assert archive_digest == raw_digest


def _artifact_expiration_filters(text: str) -> list[str]:
    workflow = _load_workflow(text)
    jobs = workflow["jobs"]
    filters = []
    for job_name, step_name in (
        ("publish-pypi", "Revalidate release immediately before PyPI"),
        ("attach-github-release", "Revalidate release immediately before GitHub upload"),
    ):
        _, verify = _step(jobs[job_name], step_name)
        expiration_lines = [line for line in _run_lines(verify) if ".expired" in line]
        assert len(expiration_lines) == 1
        match = re.search(r"jq (?:-r|-e) '([^']+)'", expiration_lines[0])
        assert match is not None
        filters.append(match.group(1))
    return filters


def _jq_command() -> list[str]:
    jq = shutil.which("jq")
    if jq is not None:
        return [jq]
    vx = shutil.which("vx")
    assert vx is not None, "jq or vx is required to validate release artifact metadata"
    return [vx, "jq"]


def _validate_ci_contract(text: str) -> None:
    workflow = _load_workflow(text)
    assert workflow["permissions"] == {}
    jobs = workflow["jobs"]
    assert all(1 <= job["timeout-minutes"] <= 30 for job in jobs.values())
    for name, job in jobs.items():
        _assert_unique_steps(name, job)
    _assert_pinned_actions(jobs)

    assert "--no-deps" not in text
    assert "DCC_MCP_CORE_REF" not in text
    assert "repository: dcc-mcp/dcc-mcp-core" not in text

    test_job = jobs["test"]
    raw_include = test_job["strategy"]["matrix"]["include"]
    if isinstance(raw_include, str) and "fromJSON(" in raw_include:
        arrays = re.findall(r"'(\[.*?\])'", raw_include)
        assert len(arrays) == 2, f"Expected full and PR matrix arrays in {raw_include}"
        matrix_includes = [json.loads(array) for array in arrays]
    else:
        matrix_includes = [raw_include]
    for include in matrix_includes:
        assert {entry["core-version"] for entry in include} == {"0.22.2"}
    _, install = _step(test_job, "Install resolved adapter and Core")
    assert 'python -m pip install -e ".[dev]" "dcc-mcp-core==${{ matrix.core-version }}"' in install["run"]
    _, verify = _step(test_job, "Verify resolved dependency versions")
    assert _run_lines(verify) == [
        "python -m pip check",
        "python scripts/ci/check_uv_lock.py --installed",
    ]
    assert "matrix.core-version" in verify["env"]["EXPECTED_CORE"]

    lint_job = jobs["lint-and-build"]
    _, skill_lint = _step(lint_job, "Validate bundled Skills")
    assert skill_lint["run"] == "python scripts/ci/lint_skills.py"
    lint_runs = "\n".join(step.get("run", "") for step in _steps(lint_job))
    assert 'python -m pip install -e ".[dev]" "dcc-mcp-core==0.22.2"' in lint_runs
    assert "python -m pip check" in lint_runs

    integration = jobs["comfyui-integration"]
    _, integration_install = _step(integration, "Install ComfyUI and resolved adapter contracts")
    assert 'python -m pip install -e . "dcc-mcp-core==0.22.2"' in integration_install["run"]
    assert "python -m pip check" in integration_install["run"]


def _validate_release_contract(text: str) -> None:
    workflow = _load_workflow(text)
    trigger = workflow.get("on", workflow.get(True))
    assert isinstance(trigger, dict)
    assert trigger.get("workflow_dispatch") is None
    assert workflow["permissions"] == {}
    jobs = workflow["jobs"]
    assert set(jobs) == {"release-please", "build-release-artifact", "publish-pypi", "attach-github-release"}
    assert all(1 <= job["timeout-minutes"] <= 30 for job in jobs.values())
    for job_name, job in jobs.items():
        _assert_unique_steps(job_name, job)
    _assert_pinned_actions(jobs)

    build = jobs["build-release-artifact"]
    assert set(build["needs"]) == {"release-please"}
    assert build["permissions"] == {"contents": "read"}
    source_index, source = _step(build, "Capture immutable source identity")
    target_index, target = _step(build, "Verify Release target before build")
    build_index, _ = _step(build, "Build exact release distributions")
    upload_index, upload = _step(build, "Upload immutable release artifact")
    assert source["run"].count(HEAD_SOURCE_BINDING) == 1
    assert "git fetch --force --no-tags" in source["run"]
    assert "target_commitish" in target["run"]
    assert "SOURCE_SHA" in target["run"]
    assert source_index < target_index < build_index < upload_index
    assert upload["uses"] == "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02"
    assert upload["with"]["path"] == "dist/*"
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["overwrite"] is False
    assert build["outputs"] == {
        "source_sha": "${{ steps.source.outputs.sha }}",
        "artifact_id": "${{ steps.upload.outputs.artifact-id }}",
        "artifact_digest": "${{ steps.upload.outputs.artifact-digest }}",
    }

    all_runs = "\n".join(step.get("run", "") for job in jobs.values() for step in _steps(job))
    assert all_runs.count("python -m build") == 1
    assert all_runs.count("gh release upload") == 1
    assert all_runs.count("sha256sum --check dist/SHA256SUMS") == 2
    assert "sha256sum dist/* > dist/SHA256SUMS" in all_runs
    assert "--clobber" not in all_runs

    for job_name in ("publish-pypi", "attach-github-release"):
        job = jobs[job_name]
        assert set(job["needs"]) == {"release-please", "build-release-artifact"}
        _, download = _step(job, "Download immutable release artifact")
        assert download["uses"] == "actions/download-artifact@d3f86a106a0bac45b974a628896c90dbdf5c8093"
        assert download["with"]["artifact-ids"] == "${{ needs.build-release-artifact.outputs.artifact_id }}"
        assert download["with"]["path"] == "dist"
        assert download["with"]["merge-multiple"] is True

    publish = jobs["publish-pypi"]
    assert publish["permissions"] == {"actions": "read", "contents": "read", "id-token": "write"}
    assert [step.get("name") for step in _steps(publish)] == [
        "Check out immutable source",
        "Download immutable release artifact",
        "Revalidate release immediately before PyPI",
        "Publish exact artifact to PyPI",
    ]
    verify_pypi_index, verify_pypi = _step(publish, "Revalidate release immediately before PyPI")
    assert _run_lines(verify_pypi)[-2:] == FINAL_VERIFIER_TAIL
    assert _steps(publish)[verify_pypi_index + 1]["uses"] == (
        "pypa/gh-action-pypi-publish@dc37677b2e1c63e2034f94d8a5b11f265b73ba33"
    )
    assert _steps(publish)[verify_pypi_index + 1]["with"]["packages-dir"] == "dist/"

    attach = jobs["attach-github-release"]
    assert attach["permissions"] == {"actions": "read", "contents": "write"}
    assert [step.get("name") for step in _steps(attach)] == [
        "Check out immutable source",
        "Download immutable release artifact",
        "Revalidate release immediately before GitHub upload",
        "Attach exact release artifacts without clobber",
    ]
    verify_gh_index, verify_gh = _step(attach, "Revalidate release immediately before GitHub upload")
    assert _run_lines(verify_gh)[-2:] == FINAL_VERIFIER_TAIL
    mutation = _steps(attach)[verify_gh_index + 1]
    assert mutation["name"] == "Attach exact release artifacts without clobber"
    assert mutation["run"] == GH_UPLOAD_COMMAND

    for verify in (verify_pypi, verify_gh):
        assert verify["env"]["ARTIFACT_ID"] == "${{ needs.build-release-artifact.outputs.artifact_id }}"
        assert verify["env"]["ARTIFACT_DIGEST"] == "${{ needs.build-release-artifact.outputs.artifact_digest }}"
        for required in (
            "gh api",
            "git fetch",
            "git rev-parse",
            "SOURCE_SHA",
            "ARTIFACT_ID",
            "ARTIFACT_DIGEST",
            "target_commitish",
            "sha256sum --check dist/SHA256SUMS",
            'test "${#wheels[@]}" -eq 1',
            'test "${#sdists[@]}" -eq 1',
            'test "${#files[@]}" -eq 3',
        ):
            assert required in verify["run"]
        lines = _run_lines(verify)
        digest_lines = [line for line in lines if "ARTIFACT_DIGEST" in line]
        assert digest_lines == [
            RAW_ARTIFACT_DIGEST_GUARD,
            ARTIFACT_METADATA_DIGEST_COMMAND,
            ARTIFACT_DIGEST_COMMAND,
        ]
        assert ARTIFACT_METADATA_COMMAND in lines
        assert ARTIFACT_ID_COMMAND in lines
        assert ARTIFACT_METADATA_DIGEST_COMMAND in lines
        assert [line for line in lines if ".expired" in line] == [ARTIFACT_EXPIRATION_COMMAND]
        assert ARTIFACT_HEAD_COMMAND in lines
        assert ARTIFACT_URL_COMMAND in lines
        assert ARTIFACT_ARCHIVE_COMMAND in lines
        assert ARTIFACT_DIGEST_COMMAND in lines


def test_ci_uses_real_floor_and_latest_dependency_resolution() -> None:
    _validate_ci_contract(CI_WORKFLOW.read_text(encoding="utf-8"))


def test_release_builds_once_and_reuses_one_identity_bound_artifact() -> None:
    _validate_release_contract(RELEASE_WORKFLOW.read_text(encoding="utf-8"))


def test_upload_artifact_and_api_digest_real_format_fixture() -> None:
    raw_digest = "28e3b433b85e7914ed9bcf832d393100d15a49b8fbe37d01438d0253c6ee0369"

    _validate_digest_fixture(raw_digest, f"sha256:{raw_digest}", raw_digest)


@pytest.mark.parametrize(
    ("metadata", "accepted"),
    [
        ('{"expired": false}', True),
        ('{"expired": true}', False),
        ("{}", False),
        ('{"expired": null}', False),
        ('{"expired": "false"}', False),
        ('{"expired":', False),
    ],
    ids=["false", "true", "missing", "null", "string", "malformed"],
)
def test_release_artifact_expiration_filter_is_fail_closed(metadata: str, accepted: bool) -> None:
    filters = _artifact_expiration_filters(RELEASE_WORKFLOW.read_text(encoding="utf-8"))
    assert filters[0] == filters[1]
    result = subprocess.run(
        [*_jq_command(), "-e", filters[0]],
        input=metadata,
        text=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    assert (result.returncode == 0) is accepted


def test_release_contract_ignores_adversarial_comment_and_decoy_text() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    tampered = text.replace("python -m build", "python -m pip --version", 1)
    tampered += (
        "\n# python -m build\n# gh release upload dist/*\n# SOURCE_SHA ARTIFACT_ID ARTIFACT_DIGEST target_commitish\n"
    )

    with pytest.raises(AssertionError):
        _validate_release_contract(tampered)


def test_release_source_binding_ignores_comment_decoy() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    tampered = text.replace(f"          {HEAD_SOURCE_BINDING}\n", "", 1)
    tampered += f"\n# {HEAD_SOURCE_BINDING}\n"

    with pytest.raises(AssertionError):
        _validate_release_contract(tampered)


def test_release_contract_rejects_duplicate_mapping_key() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    tampered = text.replace("jobs:\n", "jobs:\n  release-please: {}\n", 1)

    with pytest.raises(AssertionError):
        _validate_release_contract(tampered)


def test_release_contract_rejects_duplicate_and_unbound_upload_mutations() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    marker = "      - name: Attach exact release artifacts without clobber\n"
    duplicate = "      - name: Attach exact release artifacts without clobber\n        run: echo duplicate\n"
    unbound = '      - name: Shadow release mutation\n        run: gh release upload "$TAG" dist/* --clobber\n'

    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace(marker, duplicate + marker, 1))
    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace(marker, unbound + marker, 1))


def test_release_contract_rejects_indirect_clobber_and_extra_upload_commands() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    indirect_clobber = (
        "run: |\n"
        "          flags=(--clo bber)\n"
        '          gh release upload "$TAG" dist/*.whl dist/*.tar.gz "${flags[@]}" '
        '--repo "$GITHUB_REPOSITORY"'
    )
    extra_command = "run: |\n          " + GH_UPLOAD_COMMAND + "\n          echo tamper"

    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace("run: " + GH_UPLOAD_COMMAND, indirect_clobber, 1))
    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace("run: " + GH_UPLOAD_COMMAND, extra_command, 1))


def test_release_contract_rejects_post_verify_steps_and_nonfinal_sidecar_removal() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    post_verify_step = "      - name: Post-publish tamper\n        run: echo tamper\n"
    marker = "  attach-github-release:\n"
    gh_without_final_removal = "          true".join(text.rsplit("          rm dist/SHA256SUMS", 1))

    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace(marker, post_verify_step + marker, 1))
    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace("          rm dist/SHA256SUMS", "          true", 1))
    with pytest.raises(AssertionError):
        _validate_release_contract(gh_without_final_removal)


def test_release_contract_rejects_checksum_to_publish_tampering() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    checksum = "          sha256sum --check dist/SHA256SUMS"
    tamper = checksum + "\n          printf tamper >> dist/*.whl"
    py_pypi_tamper = text.replace(checksum, tamper, 1)
    before_gh, after_gh = text.rsplit(checksum, 1)
    github_tamper = before_gh + tamper + after_gh
    removal = "          rm dist/SHA256SUMS"
    post_removal_tamper = removal + "\n          printf tamper >> dist/*.whl"
    py_pypi_post_removal = text.replace(removal, post_removal_tamper, 1)
    before_gh_removal, after_gh_removal = text.rsplit(removal, 1)
    github_post_removal = before_gh_removal + post_removal_tamper + after_gh_removal

    for tampered in (py_pypi_tamper, github_tamper, py_pypi_post_removal, github_post_removal):
        with pytest.raises(AssertionError):
            _validate_release_contract(tampered)


def test_release_contract_rejects_prefixed_suffixed_variable_and_decoy_checksums() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    checksum = "          sha256sum --check dist/SHA256SUMS"
    prefix = "          true && sha256sum --check dist/SHA256SUMS"
    suffix = "          sha256sum --check dist/SHA256SUMS && true"
    variable_with_decoy = (
        "          # sha256sum --check dist/SHA256SUMS\n"
        '          checksum=(sha256sum --check "dist/SHA256SUMS")\n'
        '          "${checksum[@]}"'
    )

    for replacement in (prefix, suffix, variable_with_decoy):
        with pytest.raises(AssertionError):
            _validate_release_contract(text.replace(checksum, replacement, 1))


def test_release_contract_requires_exact_boolean_merged_downloads() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    setting = "          merge-multiple: true\n"

    for job_name in ("publish-pypi", "attach-github-release"):
        missing = _replace_once_in_job(text, job_name, setting, "")
        false_value = _replace_once_in_job(text, job_name, setting, "          merge-multiple: false\n")
        string_value = _replace_once_in_job(text, job_name, setting, '          merge-multiple: "true"\n')
        wrong_step = _replace_once_in_job(missing, job_name, "          fetch-depth: 0\n", setting)
        comment_decoy = _replace_once_in_job(
            missing, job_name, "          path: dist\n", "          path: dist\n# merge-multiple: true\n"
        )

        for tampered in (missing, false_value, string_value, wrong_step, comment_decoy):
            with pytest.raises((AssertionError, KeyError)):
                _validate_release_contract(tampered)


@pytest.mark.parametrize("legacy_boolean", ["yes", "on", "YES", "ON", "no", "off", "NO", "OFF"])
@pytest.mark.parametrize("job_name", ["publish-pypi", "attach-github-release"])
def test_release_contract_rejects_yaml_1_1_boolean_spellings(job_name: str, legacy_boolean: str) -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    canonical = "          merge-multiple: true\n"
    tampered = _replace_once_in_job(
        text,
        job_name,
        canonical,
        f"          merge-multiple: {legacy_boolean}\n",
    )

    with pytest.raises(AssertionError):
        _validate_release_contract(tampered)


@pytest.mark.parametrize("mixed_case_boolean", ["tRuE", "TrUe"])
@pytest.mark.parametrize("job_name", ["publish-pypi", "attach-github-release"])
def test_release_contract_rejects_non_core_mixed_case_boolean(job_name: str, mixed_case_boolean: str) -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    tampered = _replace_once_in_job(
        text,
        job_name,
        "          merge-multiple: true\n",
        f"          merge-multiple: {mixed_case_boolean}\n",
    )

    with pytest.raises(AssertionError):
        _validate_release_contract(tampered)


@pytest.mark.parametrize(
    ("core_boolean", "expected"),
    [
        ("true", True),
        ("True", True),
        ("TRUE", True),
        ("false", False),
        ("False", False),
        ("FALSE", False),
    ],
)
@pytest.mark.parametrize("job_name", ["publish-pypi", "attach-github-release"])
def test_release_contract_uses_yaml_1_2_core_boolean_semantics(
    job_name: str, core_boolean: str, expected: bool
) -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    candidate = _replace_once_in_job(
        text,
        job_name,
        "          merge-multiple: true\n",
        f"          merge-multiple: {core_boolean}\n",
    )
    workflow = _load_workflow(candidate)
    _, download = _step(workflow["jobs"][job_name], "Download immutable release artifact")
    assert download["with"]["merge-multiple"] is expected

    if expected:
        _validate_release_contract(candidate)
    else:
        with pytest.raises(AssertionError):
            _validate_release_contract(candidate)


@pytest.mark.parametrize("job_name", ["publish-pypi", "attach-github-release"])
def test_release_contract_accepts_semantic_boolean_in_quoted_and_flow_mappings(job_name: str) -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    canonical = "          merge-multiple: true\n"
    quoted_key = _replace_once_in_job(text, job_name, canonical, '          "merge-multiple": true\n')
    canonical_mapping = (
        "        with:\n"
        "          artifact-ids: ${{ needs.build-release-artifact.outputs.artifact_id }}\n"
        "          path: dist\n"
        "          merge-multiple: true\n"
    )
    flow_mapping = (
        "        with: {artifact-ids: '${{ needs.build-release-artifact.outputs.artifact_id }}', "
        "path: dist, merge-multiple: true}\n"
    )
    flow_style = _replace_once_in_job(text, job_name, canonical_mapping, flow_mapping)

    _validate_release_contract(quoted_key)
    _validate_release_contract(flow_style)


def test_release_contract_rejects_anchored_download_boolean() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    canonical = "          merge-multiple: true\n"

    for job_name in ("publish-pypi", "attach-github-release"):
        anchored = _replace_once_in_job(text, job_name, canonical, "          merge-multiple: &merged true\n")
        with pytest.raises(AssertionError):
            _validate_release_contract(anchored)


def test_release_contract_rejects_aliased_download_mapping() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    canonical = (
        "        with:\n"
        "          artifact-ids: ${{ needs.build-release-artifact.outputs.artifact_id }}\n"
        "          path: dist\n"
        "          merge-multiple: true\n"
    )
    anchored_mapping = (
        "    x-release-download-inputs: &release_download_inputs\n"
        "      artifact-ids: ${{ needs.build-release-artifact.outputs.artifact_id }}\n"
        "      path: dist\n"
        "      merge-multiple: true\n"
        "    steps:\n"
    )

    for job_name in ("publish-pypi", "attach-github-release"):
        aliased = _replace_once_in_job(text, job_name, canonical, "        with: *release_download_inputs\n")
        aliased = _replace_once_in_job(aliased, job_name, "    steps:\n", anchored_mapping)
        with pytest.raises(AssertionError):
            _validate_release_contract(aliased)


def test_release_contract_rejects_explicitly_tagged_download_boolean() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    canonical = "          merge-multiple: true\n"

    for job_name in ("publish-pypi", "attach-github-release"):
        tagged = _replace_once_in_job(text, job_name, canonical, "          merge-multiple: !!bool true\n")
        with pytest.raises(AssertionError):
            _validate_release_contract(tagged)


def test_release_contract_rejects_duplicate_and_merged_download_keys() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    canonical_flag = "          merge-multiple: true\n"
    canonical_mapping = (
        "        with:\n"
        "          artifact-ids: ${{ needs.build-release-artifact.outputs.artifact_id }}\n"
        "          path: dist\n"
        "          merge-multiple: true\n"
    )
    merged_mapping = (
        "        with:\n"
        "          <<:\n"
        "            artifact-ids: ${{ needs.build-release-artifact.outputs.artifact_id }}\n"
        "            path: dist\n"
        "          merge-multiple: true\n"
    )

    for job_name in ("publish-pypi", "attach-github-release"):
        duplicate = _replace_once_in_job(text, job_name, canonical_flag, canonical_flag * 2)
        merged = _replace_once_in_job(text, job_name, canonical_mapping, merged_mapping)
        for tampered in (duplicate, merged):
            with pytest.raises(AssertionError):
                _validate_release_contract(tampered)


def test_release_contract_rejects_unbound_artifact_digest_checks() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")

    with pytest.raises(AssertionError):
        _validate_release_contract(
            text.replace(ARTIFACT_ARCHIVE_COMMAND, ARTIFACT_ARCHIVE_COMMAND.replace("$ARTIFACT_ID", "123"), 1)
        )
    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace(ARTIFACT_DIGEST_COMMAND, "echo digest-not-checked", 1))
    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace(ARTIFACT_ID_COMMAND, "true", 1))
    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace(ARTIFACT_METADATA_DIGEST_COMMAND, "true", 1))


def test_release_contract_rejects_reversed_loose_stripped_and_decoy_digest_bindings() -> None:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    reversed_comparison = ARTIFACT_METADATA_DIGEST_COMMAND.replace(
        'test "$(jq -r \'.digest // empty\' <<< "$artifact_metadata")" = "sha256:$ARTIFACT_DIGEST"',
        'test "$ARTIFACT_DIGEST" = "$(jq -r \'.digest // empty\' <<< "$artifact_metadata")"',
    )
    loose_guard = '[[ "$ARTIFACT_DIGEST" =~ [0-9a-f]{64} ]]'
    strip_all = (
        'normalized_digest="${ARTIFACT_DIGEST//sha256:/}"\n'
        '          test "$(sha256sum "$artifact_archive" | cut -d\' \' -f1)" = "$normalized_digest"'
    )
    decoy = "          # " + ARTIFACT_METADATA_DIGEST_COMMAND + "\n"

    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace(ARTIFACT_METADATA_DIGEST_COMMAND, reversed_comparison, 1))
    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace(RAW_ARTIFACT_DIGEST_GUARD, loose_guard, 1))
    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace(ARTIFACT_DIGEST_COMMAND, strip_all, 1))
    with pytest.raises(AssertionError):
        _validate_release_contract(text.replace("          " + ARTIFACT_METADATA_DIGEST_COMMAND, decoy, 1))


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True, check=True)
    return result.stdout.strip()


def _bash_executable() -> str:
    git = shutil.which("git")
    assert git is not None
    if os.name == "nt":
        candidate = Path(git).resolve().parent.parent / "bin" / "bash.exe"
        if candidate.is_file():
            return str(candidate)
    bash = shutil.which("bash")
    assert bash is not None
    return bash


def test_release_source_capture_rejects_tag_move_after_checkout(tmp_path: Path) -> None:
    workflow = _load_workflow(RELEASE_WORKFLOW.read_text(encoding="utf-8"))
    _, source_step = _step(workflow["jobs"]["build-release-artifact"], "Capture immutable source identity")
    script = source_step["run"]

    remote = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    checkout = tmp_path / "checkout"
    _git(tmp_path, "init", "--bare", str(remote))
    seed.mkdir()
    _git(seed, "init", "--initial-branch=main")
    _git(seed, "config", "user.name", "Release Contract")
    _git(seed, "config", "user.email", "release-contract@example.invalid")
    (seed / "payload.txt").write_text("A", encoding="utf-8")
    _git(seed, "add", "payload.txt")
    _git(seed, "commit", "-m", "A")
    commit_a = _git(seed, "rev-parse", "HEAD")
    _git(seed, "tag", "v0.1.2")
    _git(seed, "remote", "add", "origin", str(remote))
    _git(seed, "push", "origin", "main", "refs/tags/v0.1.2")
    _git(tmp_path, "clone", str(remote), str(checkout))
    _git(checkout, "checkout", "--detach", "v0.1.2")

    environment = os.environ.copy()
    environment.update({"TAG": "v0.1.2", "GITHUB_OUTPUT": "source.out"})
    stable = subprocess.run(
        [_bash_executable(), "--noprofile", "--norc", "-euo", "pipefail", "-c", script],
        cwd=checkout,
        env=environment,
        text=True,
        capture_output=True,
    )
    assert stable.returncode == 0, stable.stderr
    assert f"sha={commit_a}" in (checkout / "source.out").read_text(encoding="utf-8")

    (seed / "payload.txt").write_text("B", encoding="utf-8")
    _git(seed, "commit", "-am", "B")
    _git(seed, "tag", "--force", "v0.1.2")
    _git(seed, "push", "--force", "origin", "refs/tags/v0.1.2")

    moved = subprocess.run(
        [_bash_executable(), "--noprofile", "--norc", "-euo", "pipefail", "-c", script],
        cwd=checkout,
        env=environment,
        text=True,
        capture_output=True,
    )
    assert moved.returncode != 0, "moved release tag must fail before build"


# -- ComfyUI API-format workflow dependency preflight contracts --


def _comfy_catalog() -> dict:
    return {
        "CheckpointLoaderSimple": {
            "input": {
                "required": {
                    "ckpt_name": [["installed_a.safetensors", "installed_b.safetensors"]],
                }
            },
            "output": ["MODEL", "CLIP", "VAE"],
        },
        "LoraLoader": {
            "input": {
                "required": {
                    "model": ["MODEL"],
                    "clip": ["CLIP"],
                    "lora_name": [["detail.safetensors", "style.safetensors"]],
                    "strength_model": ["FLOAT", {"default": 1.0}],
                    "strength_clip": ["FLOAT", {"default": 1.0}],
                }
            },
            "output": ["MODEL", "CLIP"],
        },
        "VAELoader": {
            "input": {
                "required": {
                    "vae_name": [["ae.safetensors", "vae_ft.safetensors"]],
                }
            },
            "output": ["VAE"],
        },
        "CLIPTextEncode": {
            "input": {
                "required": {
                    "text": ["STRING"],
                    "clip": ["CLIP"],
                }
            },
            "output": ["CONDITIONING"],
        },
        "LoadImage": {
            "input": {
                "required": {
                    "image": [["root.png"]],
                }
            },
            "output": ["IMAGE", "MASK"],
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
                    "sampler_name": ["COMBO", {"options": ["euler", "dpmpp_2m", "heun", "uni_pc"]}],
                    "scheduler": [["normal", "karras", "simple"]],
                    "denoise": ["FLOAT"],
                }
            },
            "output": ["LATENT"],
        },
        "EmptyLatentImage": {
            "input": {
                "required": {
                    "width": ["INT"],
                    "height": ["INT"],
                    "batch_size": ["INT"],
                }
            },
            "output": ["LATENT"],
        },
        "DynamicModeNode": {
            "input": {
                "required": {
                    "mode": [
                        "COMFY_DYNAMICCOMBO_V3",
                        {
                            "options": [
                                {"key": "fast", "inputs": {}},
                                {"key": "accurate", "inputs": {"required": {"steps": ["INT"]}}},
                            ]
                        },
                    ]
                }
            },
            "output": ["IMAGE"],
        },
        "VAEDecode": {
            "input": {
                "required": {
                    "samples": ["LATENT"],
                    "vae": ["VAE"],
                }
            },
            "output": ["IMAGE"],
        },
        "SaveImage": {
            "input": {
                "required": {
                    "images": ["IMAGE"],
                    "filename_prefix": ["STRING"],
                }
            },
            "output": [],
        },
    }


def test_audit_workflow_dependencies_ready_and_load_image_subfolder(monkeypatch) -> None:
    import httpx

    from dcc_mcp_comfyui.bridge import ComfyUIBridge

    catalog = _comfy_catalog()
    requested_paths: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        assert request.url.path == "/object_info"
        return httpx.Response(200, json=catalog)

    client_cls = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client_cls(transport=httpx.MockTransport(respond), **kw))

    workflow = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "installed_a.safetensors"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "castle", "clip": ["1", 1]}},
        "3": {"class_type": "EmptyLatentImage", "inputs": {"width": 512, "height": 512, "batch_size": 1}},
        "4": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["1", 0],
                "positive": ["2", 0],
                "negative": ["2", 0],
                "latent_image": ["3", 0],
                "seed": 1,
                "steps": 20,
                "cfg": 7.0,
                "sampler_name": "euler",
                "scheduler": "normal",
                "denoise": 1.0,
            },
        },
        "5": {"class_type": "VAEDecode", "inputs": {"samples": ["4", 0], "vae": ["1", 2]}},
        "6": {"class_type": "SaveImage", "inputs": {"images": ["5", 0], "filename_prefix": "out"}},
        "7": {"class_type": "LoadImage", "inputs": {"image": "uploads/sub/ref.png"}},
        "8": {"class_type": "DynamicModeNode", "inputs": {"mode": "fast"}},
    }

    report = ComfyUIBridge().audit_workflow_dependencies(workflow)

    assert report == {
        "ready": True,
        "node_count": 8,
        "errors": [],
        "missing_nodes": [],
        "missing_models": [],
        "invalid_enum_values": [],
        "incompatible_links": [],
        "missing_required_inputs": [],
    }
    assert requested_paths == ["/object_info"]


def test_audit_workflow_dependencies_classifies_missing_models_nodes_enums_and_links(monkeypatch) -> None:
    import httpx

    from dcc_mcp_comfyui.bridge import ComfyUIBridge

    catalog = _comfy_catalog()
    models_by_folder = {
        "checkpoints": ["ckpt_c.safetensors", "ckpt_a.safetensors", "ckpt_b.safetensors", "ckpt_d.safetensors"],
        "loras": ["detail.safetensors", "style.safetensors", "extra.safetensors"],
        "vae": ["ae.safetensors", "vae_ft.safetensors"],
    }

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/object_info":
            return httpx.Response(200, json=catalog)
        if request.url.path == "/models":
            return httpx.Response(200, json=list(models_by_folder))
        if request.url.path.startswith("/models/"):
            folder = request.url.path.split("/", 2)[2]
            return httpx.Response(200, json=models_by_folder.get(folder, []))
        return httpx.Response(404)

    client_cls = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client_cls(transport=httpx.MockTransport(respond), **kw))

    workflow = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "missing_ckpt.safetensors"}},
        "2": {
            "class_type": "LoraLoader",
            "inputs": {
                "model": ["1", 0],
                "clip": ["1", 1],
                "lora_name": "missing_lora.safetensors",
                "strength_model": 1.0,
                "strength_clip": 1.0,
            },
        },
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "missing_vae.safetensors"}},
        "4": {"class_type": "CustomMissingNode", "inputs": {}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": "test", "clip": ["1", 2]}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["1", 9], "vae": ["3", 0]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["99", 0]}},
        "8": {"class_type": "DynamicModeNode", "inputs": {"mode": "unknown_mode"}},
    }

    report = ComfyUIBridge().audit_workflow_dependencies(workflow, max_candidates_per_missing=2)

    assert report["ready"] is False
    assert report["errors"] == []
    assert report["missing_nodes"] == [{"node_id": "4", "class_type": "CustomMissingNode"}]

    missing_by_input = {item["input_name"]: item for item in report["missing_models"]}
    assert set(missing_by_input) == {"ckpt_name", "lora_name", "vae_name"}
    assert missing_by_input["ckpt_name"]["model_folder"] == "checkpoints"
    assert missing_by_input["ckpt_name"]["available_count"] == 6
    assert len(missing_by_input["ckpt_name"]["sample_candidates"]) == 2
    assert missing_by_input["lora_name"]["model_folder"] == "loras"
    assert missing_by_input["lora_name"]["available_count"] == 3
    assert len(missing_by_input["lora_name"]["sample_candidates"]) == 2
    assert missing_by_input["vae_name"]["model_folder"] == "vae"
    assert missing_by_input["vae_name"]["available_count"] == 2

    assert report["invalid_enum_values"] == [
        {
            "node_id": "8",
            "class_type": "DynamicModeNode",
            "input_name": "mode",
            "requested_value": "unknown_mode",
            "allowed_count": 2,
            "sample_allowed": ["fast", "accurate"],
        }
    ]
    assert report["missing_required_inputs"] == [
        {"node_id": "7", "class_type": "SaveImage", "input_name": "filename_prefix"}
    ]

    link_issues = {(item["node_id"], item["input_name"]): item for item in report["incompatible_links"]}
    assert link_issues[("5", "clip")]["actual_type"] == "VAE"
    assert link_issues[("5", "clip")]["expected_type"] == "CLIP"
    assert link_issues[("6", "samples")]["upstream_slot"] == 9
    assert link_issues[("6", "samples")]["actual_type"] is None
    assert link_issues[("6", "samples")]["expected_type"] == "LATENT"
    assert link_issues[("7", "images")]["upstream_node_id"] == "99"
    assert link_issues[("7", "images")]["actual_type"] is None
    assert link_issues[("7", "images")]["expected_type"] == "IMAGE"


def test_audit_workflow_dependencies_fails_closed_for_ui_and_oversized_workflows(monkeypatch) -> None:
    from dcc_mcp_comfyui.bridge import MAX_WORKFLOW_NODES, ComfyUIBridge

    bridge = ComfyUIBridge()
    called = False

    def fail_if_called():
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(bridge, "get_object_info", fail_if_called)

    ui_report = bridge.audit_workflow_dependencies({"nodes": [{"id": 1, "type": "SaveImage"}]})
    assert ui_report["ready"] is False
    assert ui_report["errors"]
    assert not called

    oversized = {str(i): {"class_type": "SaveImage", "inputs": {}} for i in range(MAX_WORKFLOW_NODES + 1)}
    size_report = bridge.audit_workflow_dependencies(oversized)
    assert size_report["ready"] is False
    assert size_report["node_count"] == MAX_WORKFLOW_NODES + 1
    assert size_report["errors"]
    assert not called


def test_audit_workflow_dependencies_skill_schema_declares_read_only_tool() -> None:
    tools_yaml = ROOT / "src" / "dcc_mcp_comfyui" / "skills" / "comfyui-workflow" / "tools.yaml"
    data = yaml.safe_load(tools_yaml.read_text(encoding="utf-8"))
    by_name = {tool["name"]: tool for tool in data["tools"]}
    tool = by_name["audit_workflow_dependencies"]
    assert tool["source_file"] == "scripts/audit_workflow_dependencies.py"
    assert tool["annotations"]["read_only_hint"] is True
    assert tool["annotations"]["destructive_hint"] is False
    assert tool["annotations"]["idempotent_hint"] is True
    assert tool["input_schema"]["properties"]["max_candidates_per_missing"]["maximum"] == 20
    assert set(tool["output_schema"]["properties"]["context"]["required"]) == {
        "ready",
        "node_count",
        "errors",
        "missing_nodes",
        "missing_models",
        "invalid_enum_values",
        "incompatible_links",
        "missing_required_inputs",
    }
