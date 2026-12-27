"""Typed entry point for querying one ComfyUI node contract."""

from __future__ import annotations

from dcc_mcp_core.skill import run_main, skill_entry, skill_success

from dcc_mcp_comfyui.skill_runtime import connected_bridge


@skill_entry
def main(node_class: str) -> dict:
    with connected_bridge() as bridge:
        result = bridge.get_node_type(node_class)
    contract = result["contract"]
    input_spec = contract.get("input", {}) if isinstance(contract, dict) else {}
    required_inputs = sorted(input_spec.get("required", {})) if isinstance(input_spec.get("required"), dict) else []
    optional_inputs = sorted(input_spec.get("optional", {})) if isinstance(input_spec.get("optional"), dict) else []
    output_types = contract.get("output", []) if isinstance(contract.get("output"), list) else []
    return skill_success(
        f"Retrieved contract for node '{result['name']}'.",
        name=result["name"],
        display_name=str(contract.get("display_name") or result["name"]),
        category=str(contract.get("category") or ""),
        output_node=contract.get("output_node") is True,
        python_module=contract.get("python_module"),
        required_inputs=required_inputs,
        optional_inputs=optional_inputs,
        output_types=output_types,
        contract=contract,
    )


if __name__ == "__main__":
    run_main(main)
