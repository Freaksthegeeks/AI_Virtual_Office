import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from dotenv import load_dotenv

from services.figma_export import design_to_figma_payload
from services.layout_engine import layout_design
from llm.llm_client import LLMTracker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SKILL_FILE = PROJECT_ROOT / "skills" / "design_agent.md"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "outputs" / "design"
ENV_FILE = PROJECT_ROOT / "config" / "design.env"
DEFAULT_MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"
REQUIRED_TOKEN_GROUPS = {
    "colors",
    "typography",
    "spacing",
    "breakpoints",
    "border_radius",
    "shadows",
}
REQUIRED_COLORS = {
    "primary",
    "primary_dark",
    "secondary",
    "background",
    "surface",
    "text_primary",
    "text_secondary",
    "error",
    "success",
    "warning",
}


def _read_file(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f"Design skill file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _parse_json_object(raw: str, label: str) -> Dict[str, Any]:
    try:
        parsed = json.loads(_strip_code_fence(raw))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label} returned invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{label} must be a single JSON object.")
    return parsed


def _parse_architecture(architecture: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
    parsed = architecture if isinstance(architecture, dict) else _parse_json_object(
        architecture, "Architecture input"
    )
    required = ("project", "components", "tech_stack", "api_surface", "handoff_notes")
    missing = [field for field in required if field not in parsed]
    if missing:
        raise ValueError(f"Architecture input is missing fields: {', '.join(missing)}")
    if not isinstance(parsed["components"], list):
        raise ValueError("Architecture field 'components' must be an array.")
    return parsed


def _safe_name(value: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip()).strip("._")
    return name or "design"


def _validate_design(architecture: Dict[str, Any], design: Dict[str, Any]) -> None:
    required = (
        "project",
        "design_version",
        "screens",
        "components",
        "design_tokens",
        "navigation",
        "interaction_flows",
        "handoff_notes",
    )
    missing = [field for field in required if field not in design]
    if missing:
        raise ValueError(f"Design output is missing fields: {', '.join(missing)}")
    if design["project"] != architecture["project"]:
        raise ValueError("Design project name does not match the architecture.")
    if not isinstance(design["screens"], list) or not isinstance(design["components"], list):
        raise ValueError("Design screens and components must be arrays.")

    screen_ids = {screen.get("id") for screen in design["screens"]}
    if None in screen_ids or len(screen_ids) != len(design["screens"]):
        raise ValueError("Every design screen must have a unique id.")
    for screen in design["screens"]:
        for field in ("name", "route", "feature_ids", "sections"):
            if field not in screen:
                raise ValueError(f"Screen {screen['id']} is missing {field}.")

    component_ids = {component.get("id") for component in design["components"]}
    if None in component_ids or len(component_ids) != len(design["components"]):
        raise ValueError("Every design component must have a unique id.")
    for component in design["components"]:
        for field in ("name", "used_in_screens", "states", "interactions"):
            if field not in component:
                raise ValueError(f"Component {component['id']} is missing {field}.")
        unknown_screens = set(component["used_in_screens"]).difference(screen_ids)
        if unknown_screens:
            raise ValueError(
                f"Component {component['id']} references unknown screens: "
                f"{', '.join(sorted(unknown_screens))}"
            )

    for screen in design["screens"]:
        for section in screen.get("sections", []):
            for field in ("position", "components"):
                if field not in section:
                    raise ValueError(
                        f"Section {section.get('id')} in screen {screen['id']} is missing {field}."
                    )
            unknown_components = set(section["components"]).difference(component_ids)
            if unknown_components:
                raise ValueError(
                    f"Section {section.get('id')} references unknown components: "
                    f"{', '.join(sorted(unknown_components))}"
                )

    tokens = design["design_tokens"]
    missing_groups = REQUIRED_TOKEN_GROUPS.difference(tokens)
    if missing_groups:
        raise ValueError(f"Design tokens are missing: {', '.join(sorted(missing_groups))}")
    missing_colors = REQUIRED_COLORS.difference(tokens["colors"])
    if missing_colors:
        raise ValueError(f"Design colors are missing: {', '.join(sorted(missing_colors))}")

    expected_features = {
        feature_id
        for component in architecture["components"]
        for feature_id in component.get("feature_ids", [])
    }
    mapped_features = {
        feature_id for screen in design["screens"] for feature_id in screen["feature_ids"]
    }
    unmapped = expected_features.difference(mapped_features)
    if unmapped:
        raise ValueError(f"Design leaves features unmapped: {', '.join(sorted(unmapped))}")

    frontend_ids = {
        component["id"]
        for component in architecture["components"]
        if component.get("type") == "frontend"
    }
    mapped_arch_components = {
        component.get("arch_component_ref") for component in design["components"]
    }
    unmapped_frontend = frontend_ids.difference(mapped_arch_components)
    if unmapped_frontend:
        raise ValueError(
            "Design leaves frontend components unmapped: "
            f"{', '.join(sorted(unmapped_frontend))}"
        )


def _first_screen_id(design: Dict[str, Any]) -> str:
    screens = design.get("screens")
    if isinstance(screens, list) and screens:
        first = screens[0]
        if isinstance(first, dict) and first.get("id"):
            return first["id"]
    return "screen_main"


def _ensure_default_screen(design: Dict[str, Any], architecture: Dict[str, Any]) -> None:
    if isinstance(design.get("screens"), list) and design["screens"]:
        return
    feature_ids = sorted(
        {
            feature_id
            for component in architecture.get("components", [])
            for feature_id in component.get("feature_ids", [])
        }
    )
    design["screens"] = [
        {
            "id": "screen_main",
            "name": f"{architecture['project']} Workspace",
            "route": "/",
            "layout": "dashboard",
            "feature_ids": feature_ids,
            "sections": [
                {
                    "id": "section_main",
                    "name": "Main workspace",
                    "position": "main",
                    "components": [],
                }
            ],
        }
    ]


def _normalise_design(architecture: Dict[str, Any], design: Dict[str, Any]) -> Dict[str, Any]:
    """Fill deterministic handoff gaps that do not need another LLM call."""
    design.setdefault("project", architecture["project"])
    design.setdefault("design_version", "1.0")
    design.setdefault("components", [])
    design.setdefault("interaction_flows", [])
    design.setdefault("handoff_notes", "Generated design handoff normalized by the orchestrator.")

    _ensure_default_screen(design, architecture)
    screen_id = _first_screen_id(design)
    screen = next(screen for screen in design["screens"] if screen.get("id") == screen_id)
    screen.setdefault("route", "/")
    screen.setdefault("feature_ids", [])
    screen.setdefault("sections", [])
    if not screen["sections"]:
        screen["sections"].append(
            {
                "id": f"{screen_id}_main",
                "name": "Main workspace",
                "position": "main",
                "components": [],
            }
        )

    main_section = screen["sections"][0]
    main_section.setdefault("id", f"{screen_id}_main")
    main_section.setdefault("name", "Main workspace")
    main_section.setdefault("position", "main")
    main_section.setdefault("components", [])

    for feature_id in sorted(
        {
            feature_id
            for component in architecture.get("components", [])
            for feature_id in component.get("feature_ids", [])
        }
    ):
        if feature_id not in screen["feature_ids"]:
            screen["feature_ids"].append(feature_id)

    if not isinstance(design.get("navigation"), dict):
        design["navigation"] = {
            "primary": [
                {
                    "label": screen.get("name", architecture["project"]),
                    "route": screen.get("route", "/"),
                    "screen_id": screen_id,
                }
            ],
            "default_screen": screen_id,
        }

    mapped_arch_components = {
        component.get("arch_component_ref")
        for component in design.get("components", [])
        if isinstance(component, dict)
    }
    existing_component_ids = {
        component.get("id")
        for component in design.get("components", [])
        if isinstance(component, dict)
    }
    existing_component_ids.discard(None)

    for arch_component in architecture.get("components", []):
        if arch_component.get("type") != "frontend":
            continue
        if arch_component["id"] in mapped_arch_components:
            continue
        component_id = f"ux_{arch_component['id'].lower()}"
        suffix = 2
        while component_id in existing_component_ids:
            component_id = f"ux_{arch_component['id'].lower()}_{suffix}"
            suffix += 1
        feature_ids = arch_component.get("feature_ids", [])
        for feature_id in feature_ids:
            if feature_id not in screen["feature_ids"]:
                screen["feature_ids"].append(feature_id)
        design["components"].append(
            {
                "id": component_id,
                "name": f"{arch_component.get('name', arch_component['id'])} Experience",
                "type": "card",
                "arch_component_ref": arch_component["id"],
                "used_in_screens": [screen_id],
                "states": ["default", "loading", "error"],
                "interactions": [
                    f"Supports {arch_component.get('responsibility', 'the frontend workflow')}"
                ],
                "props": [
                    {
                        "name": "feature_ids",
                        "type": "string[]",
                        "description": ", ".join(feature_ids),
                    }
                ],
            }
        )
        main_section["components"].append(component_id)
        existing_component_ids.add(component_id)

    return design


def _build_design_prompt(architecture: Dict[str, Any], skill_text: str) -> str:
    return (
        f"{skill_text}\n\nARCHITECTURE ARTIFACT:\n"
        f"{json.dumps(architecture, indent=2)}\n\n"
        "Create Part 1, the design artifact, now. Return only one valid JSON object. "
        "Even when the architecture has no explicit frontend component, create a practical "
        "operator-facing screen that maps all feature IDs and API capabilities. Run the "
        "quality gate before responding."
    )


def _build_repair_prompt(
    architecture: Dict[str, Any],
    invalid_design: str,
    validation_error: str,
    skill_text: str,
) -> str:
    expected_features = sorted(
        {
            feature_id
            for component in architecture["components"]
            for feature_id in component.get("feature_ids", [])
        }
    )
    return (
        f"{skill_text}\n\nARCHITECTURE ARTIFACT:\n"
        f"{json.dumps(architecture, indent=2)}\n\n"
        f"INVALID DESIGN ARTIFACT:\n{invalid_design}\n\n"
        f"VALIDATION ERROR:\n{validation_error}\n\n"
        f"Repair the design artifact. The screens must collectively map these feature IDs: "
        f"{json.dumps(expected_features)}. Preserve valid content, fix every validation "
        "problem, run the quality gate, and return only one valid JSON object."
    )


def _css_var_name(group: str, key: str) -> str:
    prefixes = {
        "colors": "color",
        "typography.scale": "font-size",
        "typography.weights": "font-weight",
        "spacing": "space",
        "breakpoints": "breakpoint",
        "border_radius": "radius",
        "shadows": "shadow",
    }
    return f"--{prefixes[group]}-{key.replace('_', '-')}"


def _tokens_css(tokens: Dict[str, Any]) -> str:
    declarations: List[str] = []
    for key, value in tokens["colors"].items():
        declarations.append(f"  {_css_var_name('colors', key)}: {value};")
    declarations.append(f"  --font-family: {tokens['typography']['font_family']};")
    for key, value in tokens["typography"]["scale"].items():
        declarations.append(f"  {_css_var_name('typography.scale', key)}: {value};")
    for key, value in tokens["typography"]["weights"].items():
        declarations.append(f"  {_css_var_name('typography.weights', key)}: {value};")
    for group in ("spacing", "breakpoints", "border_radius", "shadows"):
        for key, value in tokens[group].items():
            declarations.append(f"  {_css_var_name(group, key)}: {value};")
    return ":root {\n" + "\n".join(declarations) + "\n}\n"


class DesignAgent:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        skill_file: Path = SKILL_FILE,
        output_dir: Path = DEFAULT_OUTPUT_DIR,
        llm: Optional[LLMTracker] = None,
    ) -> None:
        load_dotenv(ENV_FILE, override=True)
        self.skill_file = Path(skill_file)
        self.skill_text = _read_file(self.skill_file)
        self.output_dir = Path(output_dir)
        self.llm = llm or LLMTracker(
            model=model or os.getenv("GROQ_MODEL", DEFAULT_MODEL),
            provider="groq",
            env_file=ENV_FILE,
            model_env="GROQ_MODEL",
            default_model=DEFAULT_MODEL,
        )

    def run(self, architecture_input: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
        architecture = _parse_architecture(architecture_input)
        raw_design = self.llm.generate(
            prompt=_build_design_prompt(architecture, self.skill_text),
            event_name="design_agent_artifact",
            metadata={"project": architecture["project"], "workflow": "design"},
            max_new_tokens=7000,
            temperature=0.15,
        )
        try:
            design = _parse_json_object(raw_design, "Design model")
            design = _normalise_design(architecture, design)
            _validate_design(architecture, design)
        except ValueError as first_error:
            print(
                f"[WARN] Design artifact failed validation; requesting repair: {first_error}",
                flush=True,
            )
            repaired_output = self.llm.generate(
                prompt=_build_repair_prompt(
                    architecture, raw_design, str(first_error), self.skill_text
                ),
                event_name="design_agent_repair",
                metadata={
                    "project": architecture["project"],
                    "workflow": "design",
                    "validation_error": str(first_error),
                },
                max_new_tokens=7000,
                temperature=0.05,
            )
            design = _parse_json_object(repaired_output, "Repaired design model")
            design = _normalise_design(architecture, design)
            _validate_design(architecture, design)

        # Everything past this point is deterministic — no further LLM calls.
        # The LLM's job (inferring screens/components/tokens from architecture)
        # is done; turning that into pixel geometry and a Figma payload is
        # geometry and templating, not judgment.
        design_with_geometry = layout_design(design)
        generated_files = self._write_output(architecture, design_with_geometry)
        project_dir = generated_files[0].parent
        figma_payload_path = project_dir / "figma_payload.json"
        figma_payload = json.loads(figma_payload_path.read_text(encoding="utf-8"))
        return {
            "design": design_with_geometry,
            "figma_payload": figma_payload,
            "output_dir": str(project_dir),
            "output_slug": project_dir.name,
            "files": [str(path.relative_to(project_dir)) for path in generated_files],
        }

    def _write_output(
        self, architecture: Dict[str, Any], design: Dict[str, Any]
    ) -> List[Path]:
        """
        Writes two artifacts, neither of which requires another LLM call:
          - design.json        full design tree, now with layout geometry
          - figma_payload.json import this into the companion Figma plugin
                                (figma-plugin/) to create real, editable
                                Figma nodes - see services/figma_export.py for why
                                this can't be a single downloadable .fig file
        """
        project_dir = self.output_dir / _safe_name(architecture["project"])
        project_dir.mkdir(parents=True, exist_ok=True)
        files: List[Path] = []

        design_path = project_dir / "design.json"
        design_path.write_text(json.dumps(design, indent=2), encoding="utf-8")
        files.append(design_path)

        figma_payload = design_to_figma_payload(design)
        figma_path = project_dir / "figma_payload.json"
        figma_path.write_text(json.dumps(figma_payload, indent=2), encoding="utf-8")
        files.append(figma_path)

        # Kept as a bonus, free export: design tokens as CSS custom
        # properties, in case the team also wires this into a hand-built
        # frontend rather than Figma alone.
        css_path = project_dir / "tokens.css"
        css_path.write_text(_tokens_css(design["design_tokens"]), encoding="utf-8")
        files.append(css_path)

        return files


def design_agent(
    architecture_input: Union[str, Dict[str, Any]], output_dir: Path = DEFAULT_OUTPUT_DIR
) -> Dict[str, Any]:
    return DesignAgent(output_dir=output_dir).run(architecture_input)
