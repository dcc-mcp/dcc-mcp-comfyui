"""Typed entry point for constrained API-format workflow authoring."""

from __future__ import annotations

from typing import Any

from dcc_mcp_core.skill import run_main, skill_entry, skill_error, skill_success

from dcc_mcp_comfyui.skill_runtime import connected_bridge
from dcc_mcp_comfyui.workflow_store import create_workflow


@skill_entry
def main(
    template: str = "txt2img",
    workflow: dict[str, Any] | None = None,
    operations: list[dict[str, Any]] | None = None,
    validate: bool = True,
) -> dict:
    created = create_workflow(
        template=template if workflow is None else None,
        workflow=workflow,
        operations=operations,
    )
    validation: dict[str, Any] | None = None
    if validate:
        with connected_bridge() as bridge:
            validation = bridge.validate_workflow(created["workflow"])
        if not validation["valid"]:
            return skill_error(
                "Created workflow failed live validation.",
                "; ".join(validation["errors"]) or "invalid workflow",
                validation=validation,
                **created,
            )

    return skill_success(
        f"Workflow created with {created['node_count']} node(s) ({created['operations_applied']} operation(s) applied).",
        validation=validation,
        **created,
    )


if __name__ == "__main__":
    run_main(main)
