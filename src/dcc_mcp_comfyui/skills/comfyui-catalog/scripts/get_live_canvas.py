
"""Read the opted-in live ComfyUI layout."""

from dcc_mcp_core.skill import run_main, skill_entry, skill_success

from dcc_mcp_comfyui.skill_runtime import connected_bridge


@skill_entry
def main() -> dict:
    with connected_bridge() as bridge:
        canvas = bridge.get_live_canvas()
    return skill_success("ComfyUI canvas inspected.", **canvas)


if __name__ == "__main__":
    run_main(main)
