"""
Figma export.

Converts the geometry-augmented `design` JSON into a JSON payload that the
companion Figma plugin (figma-plugin/code.js) consumes to create REAL,
editable nodes inside a Figma file via the Plugin API.

Why not the REST API?
----------------------
Figma's REST API can read file contents and export images, but it cannot
create a new file or new nodes from outside Figma — that capability only
exists in the Plugin API, and a plugin can only operate on the file the
user currently has open in their own Figma editor. So the realistic,
correct architecture is:

    this code  --(writes)-->  figma_payload.json
                                     |
                          user opens Figma, runs our plugin,
                          plugin reads/pastes the JSON
                                     |
                          plugin calls figma.createFrame() etc.
                                     v
                          real, editable Figma nodes

This module produces that JSON payload deterministically — no LLM calls,
no hallucinated node trees. Every component type maps to a fixed node
template; unknown types fall back to a labeled placeholder frame.
"""

from __future__ import annotations

from typing import Any, Dict, List


def _hex_to_rgb(hex_color: str) -> Dict[str, float]:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return {"r": 0.8, "g": 0.8, "b": 0.8}
    r = int(h[0:2], 16) / 255
    g = int(h[2:4], 16) / 255
    b = int(h[4:6], 16) / 255
    return {"r": round(r, 4), "g": round(g, 4), "b": round(b, 4)}


def _px(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    return float(str(value).replace("px", "").strip() or 0)


def _tokens_to_figma_styles(tokens: Dict[str, Any]) -> Dict[str, Any]:
    colors = tokens.get("colors", {})
    radii = tokens.get("border_radius", {})
    type_scale = tokens.get("typography", {}).get("scale", {})
    return {
        "colors": {name: _hex_to_rgb(value) for name, value in colors.items()},
        "colorsHex": colors,
        "cornerRadius": {
            "sm": _px(radii.get("sm", "4px")),
            "md": _px(radii.get("md", "8px")),
            "lg": _px(radii.get("lg", "16px")),
            "full": 9999,
        },
        "fontFamily": tokens.get("typography", {}).get("font_family", "Inter"),
        "fontSize": {k: _px(v) for k, v in type_scale.items()},
        "fontWeight": tokens.get("typography", {}).get("weights", {}),
    }


def _placeholder_text_for(component: Dict[str, Any]) -> str:
    name = component.get("name", "Component")
    ctype = component.get("type", "card")
    return f"{name}\n({ctype})"


def _component_node(component: Dict[str, Any], placement: Dict[str, Any], colors_hex: Dict[str, str]) -> Dict[str, Any]:
    """
    Build a Figma-plugin-consumable node descriptor for one component
    instance. The plugin's code.js switches on `nodeType` to decide which
    figma.create*() call to make. Geometry comes straight from the
    layout engine; styling comes from design tokens.
    """
    ctype = component.get("type", "card")
    base: Dict[str, Any] = {
        "name": f"{component.get('id')}_{component.get('name', ctype)}",
        "componentRef": component.get("id"),
        "x": placement["x"],
        "y": placement["y"],
        "w": placement["w"],
        "h": placement["h"],
        "states": component.get("states", []),
    }

    type_map = {
        "nav": "NAVBAR",
        "button": "BUTTON",
        "card": "CARD",
        "table": "TABLE",
        "chart": "CHART_PLACEHOLDER",
        "form": "FORM",
        "modal": "MODAL",
        "map": "IMAGE_PLACEHOLDER",
        "video": "IMAGE_PLACEHOLDER",
        "badge": "BADGE",
        "skeleton": "SKELETON",
        "list": "LIST",
        "filter": "FILTER_BAR",
    }
    base["nodeType"] = type_map.get(ctype, "GENERIC_FRAME")
    base["label"] = _placeholder_text_for(component)

    if ctype == "table":
        base["columns"] = [p["name"] for p in component.get("props", [])][:6] or ["col_1", "col_2", "col_3"]
    if ctype == "form":
        base["fields"] = [p["name"] for p in component.get("props", [])][:8] or ["field_1", "field_2"]
    if ctype == "nav":
        base["items"] = (component.get("props", [{}]) or [{}])[0].get("description", "Nav items")

    base["fillHex"] = colors_hex.get("surface", "#ffffff")
    base["strokeHex"] = colors_hex.get("text_secondary", "#94a3b8")
    base["primaryHex"] = colors_hex.get("primary", "#4F46E5")
    base["textHex"] = colors_hex.get("text_primary", "#0f172a")

    return base


def _section_node(section: Dict[str, Any], components_by_id: Dict[str, Dict[str, Any]], colors_hex: Dict[str, str]) -> Dict[str, Any]:
    geometry = section.get("geometry", {"x": 0, "y": 0, "w": 1440, "h": 200, "placements": []})
    children = []
    for placement in geometry.get("placements", []):
        component = components_by_id.get(placement["component_id"])
        if component is None:
            continue
        relative_placement = {
            **placement,
            "x": placement["x"] - geometry["x"],
            "y": placement["y"] - geometry["y"],
        }
        children.append(_component_node(component, relative_placement, colors_hex))

    return {
        "nodeType": "SECTION_FRAME",
        "name": f"{section.get('id')}_{section.get('name', 'Section')}",
        "position": section.get("position"),
        "x": geometry["x"], "y": geometry["y"],
        "w": geometry["w"], "h": geometry["h"],
        "description": section.get("description", ""),
        "children": children,
    }


def design_to_figma_payload(design_with_geometry: Dict[str, Any]) -> Dict[str, Any]:
    """
    Top-level entry point. Returns a JSON-serializable dict shaped as:
      {
        "project": str,
        "styles": {...tokens mapped to Figma-friendly values...},
        "pages": [ { "name": screen name, "frame": {...node tree...} }, ... ]
      }
    This is what gets written to figma_payload.json and pasted into the
    plugin's UI (or fetched by the plugin from your backend).
    """
    components_by_id = {c["id"]: c for c in design_with_geometry["components"]}
    tokens = design_with_geometry["design_tokens"]
    styles = _tokens_to_figma_styles(tokens)
    colors_hex = styles["colorsHex"]

    pages = []
    for screen in design_with_geometry["screens"]:
        geometry = screen.get("geometry", {"x": 0, "y": 0, "w": 1440, "h": 900})
        section_nodes = [
            _section_node(section, components_by_id, colors_hex)
            for section in screen.get("sections", [])
        ]
        pages.append({
            "name": f"{screen['id']} — {screen['name']}",
            "frame": {
                "nodeType": "SCREEN_FRAME",
                "name": screen["name"],
                "route": screen.get("route", ""),
                "x": geometry["x"], "y": geometry["y"],
                "w": geometry["w"], "h": geometry["h"],
                "backgroundHex": colors_hex.get("background", "#f8fafc"),
                "children": section_nodes,
            },
        })

    return {
        "project": design_with_geometry["project"],
        "design_version": design_with_geometry.get("design_version", "1.0"),
        "styles": styles,
        "pages": pages,
        "navigation": design_with_geometry.get("navigation", {}),
    }
