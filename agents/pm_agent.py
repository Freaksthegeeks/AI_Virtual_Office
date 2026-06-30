import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

from dotenv import load_dotenv

from llm.llm_client import LLMTracker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SKILL_FILE = PROJECT_ROOT / "skills" / "pm_agent.md"
ENV_FILE = PROJECT_ROOT / "config" / "pm.env"
DEFAULT_MODEL = "llama-3.3-70b-versatile"


def _read_file(path: Path) -> str:
    if not path.exists():
        raise FileNotFoundError(f"PM skill file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _extract_json(raw_output: str) -> Dict[str, Any]:
    try:
        parsed = json.loads(_strip_code_fence(raw_output))
    except json.JSONDecodeError as exc:
        raise ValueError(f"PM model returned invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("PM model output must be a single JSON object.")
    return parsed


def _validate_pm_ticket(ticket: Dict[str, Any]) -> None:
    if ticket.get("status") == "needs_clarification":
        if not ticket.get("question"):
            raise ValueError("Clarification response must include a question.")
        return

    required = ("task_id", "project", "phase", "assigned_to", "spec", "features", "workflow", "handoff_notes")
    missing = [field for field in required if field not in ticket]
    if missing:
        raise ValueError(f"PM ticket is missing required fields: {', '.join(missing)}")

    spec = ticket["spec"]
    if not isinstance(spec, dict):
        raise ValueError("PM ticket spec must be an object.")
    for field in ("goals", "constraints", "user_stories", "non_functional", "acceptance_criteria"):
        if not isinstance(spec.get(field), list) or not spec[field]:
            raise ValueError(f"PM ticket spec.{field} must be a non-empty array.")

    if not isinstance(ticket["features"], list) or not ticket["features"]:
        raise ValueError("PM ticket features must be a non-empty array.")
    feature_ids = [feature.get("id") for feature in ticket["features"] if isinstance(feature, dict)]
    if len(feature_ids) != len(ticket["features"]) or any(not feature_id for feature_id in feature_ids):
        raise ValueError("Every PM feature must include an id.")
    if len(feature_ids) != len(set(feature_ids)):
        raise ValueError("PM feature ids must be unique.")

    if not isinstance(ticket["workflow"], list) or not ticket["workflow"]:
        raise ValueError("PM ticket workflow must be a non-empty array.")


def _build_prompt(task_description: str, skill_text: str) -> str:
    return (
        f"{skill_text}\n\n"
        "ORCHESTRATOR OVERRIDE:\n"
        "Return only one valid JSON object matching the skill contract. "
        "The next Architecture agent will consume this exact JSON, so include "
        "project, spec, features, workflow, and handoff_notes with no markdown.\n\n"
        f"USER REQUEST:\n{task_description.strip()}\n\n"
        "Create the PM handoff now."
    )


class PmAgent:
    def __init__(self, model: Optional[str] = None, skill_file: Path = SKILL_FILE) -> None:
        load_dotenv(ENV_FILE, override=True)
        self.model = model or os.getenv("GROQ_MODEL", DEFAULT_MODEL)
        self.skill_file = Path(skill_file)
        self.skill_text = _read_file(self.skill_file)
        self.llm = LLMTracker(
            model=self.model,
            provider="groq",
            env_file=ENV_FILE,
            model_env="GROQ_MODEL",
            default_model=DEFAULT_MODEL,
        )

    def run(self, task_description: str) -> Dict[str, Any]:
        raw_output = self.llm.generate(
            prompt=_build_prompt(task_description, self.skill_text),
            event_name="pm_agent",
            metadata={"workflow": "requirements", "skill_file": str(self.skill_file)},
            max_new_tokens=2500,
            temperature=0.15,
        )
        ticket = _extract_json(raw_output)
        _validate_pm_ticket(ticket)
        return ticket


def pm_agent(task_description: str) -> Dict[str, Any]:
    return PmAgent().run(task_description)
