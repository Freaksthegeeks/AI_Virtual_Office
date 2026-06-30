"""
Deterministic layout engine.

Takes the existing `design` JSON (screens -> sections -> component ids) and
computes real pixel geometry (x, y, w, h) for every screen, section, and
component instance. This is intentionally NOT an LLM call: coordinate math
must be exact and non-overlapping, and an LLM is the wrong tool for that.

The geometry computed here is consumed by services/figma_export.py to build the
Figma Plugin API payload.

Canvas conventions
-------------------
- Desktop canvas width: 1440px (a common Figma desktop frame width).
- Layouts supported: "sidebar-main", "full-width", "split", "dashboard",
  "auth", "modal". Unknown layouts fall back to "full-width".
- Sections are stacked top-to-bottom inside their layout region unless the
  layout defines fixed regions (e.g. sidebar-main has a fixed left rail).
- Components inside a section are stacked top-to-bottom and given full
  section width, except inside a "header" section where they are placed
  left-to-right (typical navbar pattern).
"""

from __future__ import annotations

from typing import Any, Dict, List

CANVAS_WIDTH = 1440
HEADER_HEIGHT = 72
SIDEBAR_WIDTH = 260
GUTTER = 24
COMPONENT_GAP = 16
DEFAULT_COMPONENT_HEIGHT = 160
HEADER_COMPONENT_HEIGHT = 40


def _region_for_layout(layout: str) -> Dict[str, Dict[str, float]]:
    """
    Return named regions (header/sidebar/main/footer/overlay) with fixed
    x, y, w bounds for a given layout type. Height is resolved later once
    we know how much content each region must hold.
    """
    layout = layout if layout in {
        "sidebar-main", "full-width", "split", "dashboard", "auth", "modal",
    } else "full-width"

    if layout == "sidebar-main":
        return {
            "header": {"x": 0, "w": CANVAS_WIDTH},
            "sidebar": {"x": 0, "w": SIDEBAR_WIDTH},
            "main": {"x": SIDEBAR_WIDTH, "w": CANVAS_WIDTH - SIDEBAR_WIDTH},
            "footer": {"x": 0, "w": CANVAS_WIDTH},
            "overlay": {"x": CANVAS_WIDTH * 0.15, "w": CANVAS_WIDTH * 0.7},
        }
    if layout == "split":
        half = CANVAS_WIDTH / 2
        return {
            "header": {"x": 0, "w": CANVAS_WIDTH},
            "sidebar": {"x": 0, "w": half},  # left pane reuses 'sidebar' slot
            "main": {"x": half, "w": half},  # right pane
            "footer": {"x": 0, "w": CANVAS_WIDTH},
            "overlay": {"x": CANVAS_WIDTH * 0.15, "w": CANVAS_WIDTH * 0.7},
        }
    if layout in {"auth", "modal"}:
        modal_w = 480
        return {
            "header": {"x": 0, "w": CANVAS_WIDTH},
            "sidebar": {"x": (CANVAS_WIDTH - modal_w) / 2, "w": modal_w},
            "main": {"x": (CANVAS_WIDTH - modal_w) / 2, "w": modal_w},
            "footer": {"x": 0, "w": CANVAS_WIDTH},
            "overlay": {"x": (CANVAS_WIDTH - modal_w) / 2, "w": modal_w},
        }
    # full-width, dashboard
    return {
        "header": {"x": 0, "w": CANVAS_WIDTH},
        "sidebar": {"x": 0, "w": CANVAS_WIDTH},
        "main": {"x": 0, "w": CANVAS_WIDTH},
        "footer": {"x": 0, "w": CANVAS_WIDTH},
        "overlay": {"x": CANVAS_WIDTH * 0.15, "w": CANVAS_WIDTH * 0.7},
    }


def _component_height(component: Dict[str, Any], in_header: bool) -> int:
    if in_header:
        return HEADER_COMPONENT_HEIGHT
    sizing = {
        "table": 320,
        "chart": 280,
        "map": 280,
        "video": 240,
        "form": 260,
        "card": 140,
        "list": 220,
        "filter": 64,
        "nav": 56,
        "badge": 32,
        "button": 44,
        "modal": 320,
        "skeleton": 80,
    }
    return sizing.get(component.get("type"), DEFAULT_COMPONENT_HEIGHT)


def layout_design(design: Dict[str, Any]) -> Dict[str, Any]:
    """
    Mutates a deep-copied version of `design`, attaching a `geometry` block
    to every screen, section, and section->component placement. Returns the
    augmented design. Does not change any existing field — purely additive,
    so _validate_design() still passes on the result.
    """
    import copy

    design = copy.deepcopy(design)
    components_by_id = {c["id"]: c for c in design["components"]}

    for screen in design["screens"]:
        layout = screen.get("layout", "full-width")
        regions = _region_for_layout(layout)

        # Bucket sections by their declared position.
        sections_by_position: Dict[str, List[Dict[str, Any]]] = {}
        for section in screen.get("sections", []):
            pos = section.get("position", "main")
            sections_by_position.setdefault(pos, []).append(section)

        cursor_y: Dict[str, float] = {
            "header": 0, "sidebar": HEADER_HEIGHT, "main": HEADER_HEIGHT,
            "footer": 0, "overlay": 0,
        }
        max_main_bottom = HEADER_HEIGHT

        for position in ("header", "sidebar", "main", "overlay", "footer"):
            region = regions[position]
            if position == "footer":
                # Footer always starts below whichever of sidebar/main ran
                # longest, regardless of how tall the header was.
                cursor_y["footer"] = max(cursor_y["footer"], max_main_bottom)
            for section in sections_by_position.get(position, []):
                sec_x = region["x"] + (GUTTER if position in {"sidebar", "main"} else 0)
                sec_w = region["w"] - (GUTTER * 2 if position in {"sidebar", "main"} else 0)
                sec_y = cursor_y[position] + (GUTTER if position in {"sidebar", "main"} else 0)

                comp_ids = section.get("components", [])
                in_header = position == "header"
                comp_h = [
                    _component_height(components_by_id.get(cid, {}), in_header)
                    for cid in comp_ids
                ]

                placements = []
                if in_header and comp_ids:
                    # left-to-right within header (navbar pattern)
                    n = len(comp_ids)
                    slot_w = (sec_w - GUTTER * (n - 1)) / n if n else sec_w
                    for i, cid in enumerate(comp_ids):
                        placements.append({
                            "component_id": cid,
                            "x": round(sec_x + i * (slot_w + GUTTER)),
                            "y": round(sec_y + (HEADER_HEIGHT - HEADER_COMPONENT_HEIGHT) / 2),
                            "w": round(slot_w),
                            "h": HEADER_COMPONENT_HEIGHT,
                        })
                    section_h = HEADER_HEIGHT
                else:
                    # top-to-bottom stack
                    running_y = sec_y
                    for cid, h in zip(comp_ids, comp_h):
                        placements.append({
                            "component_id": cid,
                            "x": round(sec_x),
                            "y": round(running_y),
                            "w": round(sec_w),
                            "h": h,
                        })
                        running_y += h + COMPONENT_GAP
                    section_h = (running_y - sec_y - COMPONENT_GAP) if comp_ids else 80

                section["geometry"] = {
                    "x": round(sec_x), "y": round(sec_y),
                    "w": round(sec_w), "h": round(max(section_h, 40)),
                    "placements": placements,
                }

                if position == "header":
                    cursor_y["header"] = sec_y + HEADER_HEIGHT
                    cursor_y["sidebar"] = max(cursor_y["sidebar"], cursor_y["header"])
                    cursor_y["main"] = max(cursor_y["main"], cursor_y["header"])
                elif position == "footer":
                    cursor_y["footer"] = sec_y + section_h + GUTTER
                else:
                    cursor_y[position] = sec_y + section_h + GUTTER
                    max_main_bottom = max(max_main_bottom, cursor_y[position])

        total_h = max(cursor_y["footer"], max_main_bottom, HEADER_HEIGHT + 200)
        screen["geometry"] = {
            "x": 0, "y": 0,
            "w": CANVAS_WIDTH, "h": round(total_h),
            "layout": layout,
        }

    return design
