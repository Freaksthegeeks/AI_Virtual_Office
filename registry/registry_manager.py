import json
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REGISTRY_DIR = PROJECT_ROOT / "registry"


def _write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def update_registry(stage: str, payload: Dict[str, Any]) -> None:
    project = payload.get("project") or payload.get("result", {}).get("project")
    state = {
        "stage": stage,
        "project": project,
        "latest_payload": payload,
    }
    _write_json(REGISTRY_DIR / "product_state.json", state)
    if stage == "pm":
        _write_json(REGISTRY_DIR / "product_spec.json", payload)
        _write_json(REGISTRY_DIR / "feature_registry.json", {"features": payload.get("features", [])})

