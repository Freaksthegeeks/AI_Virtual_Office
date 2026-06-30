import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional
from uuid import uuid4

from agents.arch_agent import architecture_agent
from agents.design_agent import design_agent
from agents.developer_agent import developer_agent, materialize_project
from agents.pm_agent import pm_agent
from observability.langfuse_client import flush_langfuse
from registry.registry_manager import update_registry

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_ROOT = PROJECT_ROOT / "outputs"
RUNS_ROOT = OUTPUT_ROOT / "runs"

STAGE_FILES = {
    "pm": "pm_output.json",
    "architecture": "architecture_output.json",
    "design": "design_output.json",
    "developer": "developer_output.json",
}


def _json_default(value: Any) -> str:
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=_json_default), encoding="utf-8")


def _read_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Required stage output not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Stage output must be a JSON object: {path}")
    return data


def _run_dir(run_id: str) -> Path:
    return RUNS_ROOT / run_id


def _stage_path(run_id: str, stage: str) -> Path:
    return _run_dir(run_id) / STAGE_FILES[stage]


def _latest_path(stage: str) -> Path:
    return OUTPUT_ROOT / stage / STAGE_FILES[stage]


def _save_stage(run_id: str, stage: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    stage_path = _stage_path(run_id, stage)
    _write_json(stage_path, payload)
    _write_json(_latest_path(stage), payload)
    update_registry(stage, payload)
    try:
        flush_langfuse()
    except Exception:
        pass
    return {
        "run_id": run_id,
        "stage": stage,
        "output_file": str(stage_path),
        "latest_file": str(_latest_path(stage)),
        "result": payload,
    }


def start_run(user_prompt: str) -> Dict[str, Any]:
    if not user_prompt.strip():
        raise ValueError("User prompt is required.")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    run_dir = _run_dir(run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    metadata = {
        "run_id": run_id,
        "user_prompt": user_prompt.strip(),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _write_json(run_dir / "run.json", metadata)
    return metadata


def run_pm(user_prompt: str, run_id: Optional[str] = None) -> Dict[str, Any]:
    metadata = start_run(user_prompt) if run_id is None else {"run_id": run_id}
    ticket = pm_agent(user_prompt)
    return _save_stage(metadata["run_id"], "pm", ticket)


def load_architecture(run_id: str) -> Dict[str, Any]:
    ticket = _read_json(_stage_path(run_id, "pm"))
    architecture = architecture_agent(ticket)
    return _save_stage(run_id, "architecture", architecture)


def load_design(run_id: str) -> Dict[str, Any]:
    architecture = _read_json(_stage_path(run_id, "architecture"))
    result = design_agent(architecture, output_dir=OUTPUT_ROOT / "design")
    payload = {
        "project": result["design"]["project"],
        "design": result["design"],
        "figma_payload": result["figma_payload"],
        "output_dir": result["output_dir"],
        "output_slug": result["output_slug"],
        "files": result["files"],
    }
    return _save_stage(run_id, "design", payload)


def load_developer(run_id: str) -> Dict[str, Any]:
    ticket = _read_json(_stage_path(run_id, "pm"))
    architecture = _read_json(_stage_path(run_id, "architecture"))
    design_payload = _read_json(_stage_path(run_id, "design"))
    design = design_payload["design"]
    output = developer_agent(
        pm_ticket=ticket,
        architecture=architecture,
        design=design,
        design_root=Path(design_payload.get("output_dir", OUTPUT_ROOT / "design")),
        design_assets={},
    )
    project_dir = materialize_project(output, OUTPUT_ROOT / "developer")
    payload = {
        "project": output["project"],
        "developer": output,
        "output_dir": str(project_dir),
        "files_written": len(output["files"]),
    }
    saved = _save_stage(run_id, "developer", payload)
    run_project_dir = _run_dir(run_id) / "developer_project"
    if run_project_dir.exists():
        shutil.rmtree(run_project_dir)
    shutil.copytree(project_dir, run_project_dir)
    saved["project_copy"] = str(run_project_dir)
    return saved


def get_run_status(run_id: str) -> Dict[str, Any]:
    run_dir = _run_dir(run_id)
    if not run_dir.exists():
        raise FileNotFoundError(f"Run not found: {run_id}")
    stages = {}
    for stage in STAGE_FILES:
        path = _stage_path(run_id, stage)
        stages[stage] = {"complete": path.exists(), "file": str(path)}
    metadata = _read_json(run_dir / "run.json") if (run_dir / "run.json").exists() else {"run_id": run_id}
    return {"run": metadata, "stages": stages}

