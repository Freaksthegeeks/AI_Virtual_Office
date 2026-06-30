import json
import os
from pathlib import Path
from typing import Any, Dict, Optional, Union

from dotenv import load_dotenv

from llm.llm_client import LLMTracker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SKILL_FILE = PROJECT_ROOT / "skills" / "arch_agent.md"
ENV_FILE = PROJECT_ROOT / "config" / "architecture.env"
DEFAULT_MODEL = "llama-3.3-70b-versatile"


def _read_file(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f"Architecture skill file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped

    lines = stripped.splitlines()
    lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _parse_ticket(ticket: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
    if isinstance(ticket, dict):
        parsed = ticket
    else:
        try:
            parsed = json.loads(_strip_code_fence(ticket))
        except json.JSONDecodeError as exc:
            raise ValueError(f"PM input must be valid JSON: {exc}") from exc

    required = ("project", "spec", "features", "workflow", "handoff_notes")
    missing = [field for field in required if field not in parsed]
    if missing:
        raise ValueError(f"PM ticket is missing required fields: {', '.join(missing)}")

    if not isinstance(parsed["features"], list):
        raise ValueError("PM ticket field 'features' must be an array.")

    feature_ids = [feature.get("id") for feature in parsed["features"]]
    if any(not feature_id for feature_id in feature_ids):
        raise ValueError("Every PM ticket feature must have an id.")

    return parsed


def _extract_json(raw_output: str) -> Dict[str, Any]:
    text = _strip_code_fence(raw_output)

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Architecture model returned invalid JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ValueError("Architecture model output must be a single JSON object.")
    return parsed


def _validate_architecture(ticket: Dict[str, Any], architecture: Dict[str, Any]) -> None:
    required = (
        "project",
        "architecture_version",
        "components",
        "data_flow",
        "data_models",
        "tech_stack",
        "adrs",
        "api_surface",
        "open_questions",
        "handoff_notes",
    )
    missing = [field for field in required if field not in architecture]
    if missing:
        raise ValueError(f"Architecture output is missing fields: {', '.join(missing)}")

    if architecture["project"] != ticket["project"]:
        raise ValueError("Architecture project name does not match the PM ticket.")

    components = architecture["components"]
    if not isinstance(components, list) or not components:
        raise ValueError("Architecture output must contain at least one component.")

    component_ids = {component.get("id") for component in components}
    if None in component_ids or len(component_ids) != len(components):
        raise ValueError("Every component must have a unique id.")

    required_component_fields = {
        "id",
        "name",
        "type",
        "tech",
        "responsibility",
        "exposes",
        "consumes",
        "feature_ids",
    }
    for component in components:
        missing_fields = required_component_fields.difference(component)
        if missing_fields:
            raise ValueError(
                f"Component {component.get('id', '<unknown>')} is missing: "
                f"{', '.join(sorted(missing_fields))}"
            )
        unknown_consumers = set(component["consumes"]).difference(component_ids)
        if unknown_consumers:
            raise ValueError(
                f"Component {component['id']} consumes unknown components: "
                f"{', '.join(sorted(unknown_consumers))}"
            )

    expected_features = {feature["id"] for feature in ticket["features"]}
    mapped_features = {
        feature_id
        for component in components
        for feature_id in component.get("feature_ids", [])
    }
    unmapped = expected_features.difference(mapped_features)
    if unmapped:
        raise ValueError(f"Architecture leaves features unmapped: {', '.join(sorted(unmapped))}")

    for flow in architecture["data_flow"]:
        if not flow.get("from") or not flow.get("to"):
            raise ValueError("Every data flow must include 'from' and 'to' component ids.")
        unknown = {flow["from"], flow["to"]}.difference(component_ids)
        if unknown:
            raise ValueError(
                f"Data flow references unknown components: {', '.join(sorted(unknown))}"
            )

    stack_keys = {
        "frontend",
        "backend",
        "database",
        "cache",
        "queue",
        "file_storage",
        "infrastructure",
        "ci_cd",
    }
    missing_stack = stack_keys.difference(architecture["tech_stack"])
    if missing_stack:
        raise ValueError(f"Tech stack is missing: {', '.join(sorted(missing_stack))}")


def _build_prompt(ticket: Dict[str, Any], skill_text: str) -> str:
    return (
        f"{skill_text}\n\n"
        "PROJECT MANAGER TICKET:\n"
        f"{json.dumps(ticket, indent=2)}\n\n"
        "Create the architecture now. Return only one valid JSON object. "
        "Run the quality gate from the skill instructions before responding."
    )


class ArchitectureAgent:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        skill_file: Path = SKILL_FILE,
        llm: Optional[LLMTracker] = None,
    ) -> None:
        load_dotenv(ENV_FILE, override=True)
        self.model = model or os.getenv("GROQ_MODEL", DEFAULT_MODEL)
        self.skill_file = Path(skill_file)
        self.skill_text = _read_file(self.skill_file)
        self.llm = llm or LLMTracker(
            model=self.model,
            provider="groq",
            env_file=ENV_FILE,
            model_env="GROQ_MODEL",
            default_model=DEFAULT_MODEL,
        )

    def run(self, pm_ticket: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
        ticket = _parse_ticket(pm_ticket)
        raw_output = self.llm.generate(
            prompt=_build_prompt(ticket, self.skill_text),
            event_name="architecture_agent",
            metadata={
                "project": ticket["project"],
                "skill_file": str(self.skill_file),
                "workflow": "architecture",
            },
            max_new_tokens=5000,
            temperature=0.1,
        )
        architecture = _extract_json(raw_output)
        _validate_architecture(ticket, architecture)
        return architecture


def architecture_agent(pm_ticket: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
    return ArchitectureAgent().run(pm_ticket)
