import ast
import json
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Union

from dotenv import load_dotenv

from llm.llm_client import LLMTracker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT_ROOT / "config" / "developer.env"
load_dotenv(ENV_FILE, override=True)

SKILL_FILE = PROJECT_ROOT / "skills" / "developer_agent.md"
DEFAULT_PM_INPUT = PROJECT_ROOT / "outputs" / "pm" / "pm_output.json"
DEFAULT_ARCHITECTURE_INPUT = PROJECT_ROOT / "outputs" / "architecture" / "architecture_output.json"
DEFAULT_DESIGN_ROOT = PROJECT_ROOT / "outputs" / "design"
DEFAULT_DESIGN_INPUT = DEFAULT_DESIGN_ROOT / "design.json"
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "outputs" / "developer"
DEFAULT_MODEL = "meta-llama/llama-4-scout"

JsonInput = Union[str, Dict[str, Any], Path]

REQUIRED_RUNTIME_FILES = {
    "services/api/main.py",
    "services/api/requirements.txt",
    "services/api/.env.example",
    "services/api/README.md",
    "services/frontend/package.json",
    "services/frontend/index.html",
    "services/frontend/vite.config.ts",
    "services/frontend/tsconfig.json",
    "services/frontend/tsconfig.app.json",
    "services/frontend/tsconfig.node.json",
    "services/frontend/.env.example",
    "services/frontend/README.md",
    "services/frontend/src/main.tsx",
    "services/frontend/src/App.tsx",
    "services/frontend/src/router.tsx",
    "services/frontend/src/api/client.ts",
    "services/frontend/src/tokens.css",
    "services/frontend/src/vite-env.d.ts",
}


def _read_file(path: Path, label: str) -> str:
    if not path.exists():
        raise FileNotFoundError(f"{label} file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped

    lines = stripped.splitlines()[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _parse_json_input(value: JsonInput, label: str) -> Dict[str, Any]:
    if isinstance(value, dict):
        parsed = value
    else:
        if isinstance(value, Path):
            text = _read_file(value, label)
        else:
            text = value
        try:
            parsed = json.loads(_strip_code_fence(text))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{label} must be a valid JSON object: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ValueError(f"{label} must be a single JSON object.")
    return parsed


def _require_fields(data: Dict[str, Any], fields: tuple, label: str) -> None:
    missing = [field for field in fields if field not in data]
    if missing:
        raise ValueError(f"{label} is missing required fields: {', '.join(missing)}")


def _validate_pm_ticket(ticket: Dict[str, Any]) -> None:
    _require_fields(
        ticket,
        ("project", "spec", "features", "workflow", "handoff_notes"),
        "PM ticket",
    )
    if not isinstance(ticket["features"], list) or not ticket["features"]:
        raise ValueError("PM ticket field 'features' must be a non-empty array.")
    feature_ids = [feature.get("id") for feature in ticket["features"]]
    if any(not feature_id for feature_id in feature_ids):
        raise ValueError("Every PM ticket feature must have an id.")
    if len(feature_ids) != len(set(feature_ids)):
        raise ValueError("PM ticket feature ids must be unique.")


def _validate_architecture(architecture: Dict[str, Any]) -> None:
    _require_fields(
        architecture,
        (
            "project",
            "components",
            "data_models",
            "tech_stack",
            "adrs",
            "api_surface",
            "handoff_notes",
        ),
        "Architecture handoff",
    )
    if not isinstance(architecture["components"], list):
        raise ValueError("Architecture field 'components' must be an array.")
    if not isinstance(architecture["api_surface"], list):
        raise ValueError("Architecture field 'api_surface' must be an array.")
    if not isinstance(architecture["data_models"], list):
        raise ValueError("Architecture field 'data_models' must be an array.")


def _validate_design(design: Dict[str, Any]) -> None:
    _require_fields(
        design,
        (
            "project",
            "screens",
            "components",
            "design_tokens",
            "navigation",
            "interaction_flows",
        ),
        "Design handoff",
    )
    if not isinstance(design["screens"], list):
        raise ValueError("Design field 'screens' must be an array.")
    if not isinstance(design["components"], list):
        raise ValueError("Design field 'components' must be an array.")


def _validate_handoffs(
    ticket: Dict[str, Any],
    architecture: Dict[str, Any],
    design: Dict[str, Any],
) -> None:
    _validate_pm_ticket(ticket)
    _validate_architecture(architecture)
    _validate_design(design)

    projects = {ticket["project"], architecture["project"], design["project"]}
    if len(projects) != 1:
        raise ValueError(
            "Project names do not match across PM, architecture, and design handoffs."
        )

    pm_features = {feature["id"] for feature in ticket["features"]}
    architecture_features = {
        feature_id
        for component in architecture["components"]
        for feature_id in component.get("feature_ids", [])
    }
    design_features = {
        feature_id
        for screen in design["screens"]
        for feature_id in screen.get("feature_ids", [])
    }
    unknown = (architecture_features | design_features).difference(pm_features)
    if unknown:
        raise ValueError(
            "Architecture/design reference unknown PM features: "
            + ", ".join(sorted(unknown))
        )


def _resolve_asset_path(design_root: Path, relative_path: str) -> Path:
    root = design_root.resolve()
    candidate = (root / relative_path).resolve()
    if candidate != root and root not in candidate.parents:
        raise ValueError(f"Design asset path escapes its root: {relative_path}")
    if not candidate.is_file():
        raise FileNotFoundError(f"Design asset not found: {candidate}")
    return candidate


def load_design_assets(
    design: Dict[str, Any],
    design_root: Path,
) -> Dict[str, str]:
    asset_paths = set()
    css_file = design.get("css_file")
    if css_file:
        asset_paths.add(css_file)
    for collection in ("screens", "components"):
        for item in design.get(collection, []):
            html_file = item.get("html_file")
            if html_file:
                asset_paths.add(html_file)

    assets: Dict[str, str] = {}
    for relative_path in sorted(asset_paths):
        path = _resolve_asset_path(Path(design_root), relative_path)
        assets[relative_path] = path.read_text(encoding="utf-8")
    return assets


def load_default_inputs() -> Dict[str, Any]:
    pm_ticket = _parse_json_input(DEFAULT_PM_INPUT, "PM ticket")
    architecture = _parse_json_input(
        DEFAULT_ARCHITECTURE_INPUT, "Architecture handoff"
    )
    design = _parse_json_input(DEFAULT_DESIGN_INPUT, "Design handoff")
    _validate_handoffs(pm_ticket, architecture, design)
    return {
        "pm_ticket": pm_ticket,
        "architecture": architecture,
        "design": design,
    }


def _build_prompt(
    ticket: Dict[str, Any],
    architecture: Dict[str, Any],
    design: Dict[str, Any],
    design_assets: Dict[str, str],
    skill_text: str,
) -> str:
    response_contract = {
        "project": ticket["project"],
        "developer_version": "1.0",
        "manifest": {
            "backend": {"framework": "string or null", "root": "string", "files": []},
            "frontend": {
                "framework": "string or null",
                "root": "string",
                "files": [],
            },
            "shared": {"files": []},
        },
        "files": [
            {
                "path": "relative/posix/path",
                "description": "purpose",
                "feature_ids": ["F001"],
                "screen_id": None,
                "content": "complete file content",
            }
        ],
        "coverage": {
            "feature_ids": ["every PM feature id"],
            "endpoints": ["every architecture endpoint exactly"],
            "entities": ["every architecture entity exactly"],
            "screens": ["every design screen id exactly"],
            "components": ["every design component id exactly"],
        },
        "required_runtime_files": sorted(REQUIRED_RUNTIME_FILES),
        "handoff_notes": "implementation and run notes",
    }
    return (
        f"{skill_text}\n\n"
        "ORCHESTRATOR OVERRIDE:\n"
        "Return only one valid JSON object. Do not use ===FILE delimiters. "
        "Put every complete generated file in the top-level files array. "
        "The manifest file entries and files[].path values must match exactly. "
        "Use safe relative POSIX paths only; no absolute paths or '..'. "
        "Do not omit files, use placeholders, or truncate content. "
        "The generated application must be runnable from README commands after "
        "installing dependencies; include every required runtime file listed in "
        "the response contract.\n\n"
        f"REQUIRED RESPONSE CONTRACT:\n{json.dumps(response_contract, indent=2)}\n\n"
        f"PROJECT MANAGER HANDOFF:\n{json.dumps(ticket, indent=2)}\n\n"
        f"ARCHITECTURE HANDOFF:\n{json.dumps(architecture, indent=2)}\n\n"
        f"DESIGN HANDOFF:\n{json.dumps(design, indent=2)}\n\n"
        f"DESIGN SOURCE ASSETS:\n{json.dumps(design_assets, indent=2)}\n\n"
        "Generate the complete runnable project now and run the skill quality gate "
        "before responding."
    )


def _extract_json(raw_output: str) -> Dict[str, Any]:
    cleaned = _strip_code_fence(raw_output)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        decoder = json.JSONDecoder()
        parsed = None
        for index, char in enumerate(cleaned):
            if char != "{":
                continue
            try:
                candidate, _ = decoder.raw_decode(cleaned[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict):
                parsed = candidate
                break
        if parsed is None:
            raise ValueError(f"Developer model returned invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Developer model output must be a single JSON object.")
    return parsed


def _normalise_output_path(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Every generated file must have a non-empty path.")
    path = PurePosixPath(value.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or "." in path.parts:
        raise ValueError(f"Unsafe generated file path: {value}")
    return path.as_posix()


def _canonical_output_path(path: str) -> str:
    normalized = _normalise_output_path(path)
    if normalized == ".env.example":
        return "services/api/.env.example"
    return normalized


def _manifest_paths(manifest: Dict[str, Any]) -> set:
    paths = set()
    for section_name in ("backend", "frontend", "shared"):
        section = manifest.get(section_name, {})
        for entry in section.get("files", []):
            if not isinstance(entry, dict) or "path" not in entry:
                raise ValueError(
                    f"Manifest section '{section_name}' contains an invalid file entry."
                )
            paths.add(_canonical_output_path(entry["path"]))
    return paths


def _normalise_generated_file_metadata(output: Dict[str, Any]) -> None:
    manifest = output.get("manifest")
    files = output.get("files")
    if not isinstance(manifest, dict) or not isinstance(files, list):
        return

    manifest_entries: Dict[str, Dict[str, Any]] = {}
    for section_name in ("backend", "frontend", "shared"):
        section = manifest.get(section_name, {})
        if not isinstance(section, dict):
            continue
        for entry in section.get("files", []):
            if not isinstance(entry, dict) or not entry.get("path"):
                continue
            try:
                path = _normalise_output_path(entry["path"])
            except ValueError:
                continue
            manifest_entries[path] = entry

    for generated_file in files:
        if not isinstance(generated_file, dict) or not generated_file.get("path"):
            continue
        try:
            path = _canonical_output_path(generated_file["path"])
        except ValueError:
            continue
        generated_file["path"] = path
        manifest_entry = manifest_entries.get(path, {})
        if not generated_file.get("description"):
            generated_file["description"] = (
                manifest_entry.get("description")
                or f"Generated project file: {path}"
            )
        if "feature_ids" not in generated_file:
            generated_file["feature_ids"] = manifest_entry.get("feature_ids", [])
        if "screen_id" not in generated_file:
            generated_file["screen_id"] = manifest_entry.get("screen_id")


def _coerce_manifest_file_entry(entry: Any) -> Optional[Dict[str, Any]]:
    if isinstance(entry, str) and entry.strip():
        return {"path": entry.strip()}
    if isinstance(entry, dict):
        path = entry.get("path") or entry.get("file") or entry.get("name")
        if isinstance(path, str) and path.strip():
            coerced = dict(entry)
            coerced["path"] = path.strip()
            return coerced
    return None


def _dedupe_manifest_entries(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    deduped: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for entry in entries:
        path = entry["path"]
        if path not in deduped:
            deduped[path] = dict(entry)
            order.append(path)
            continue
        merged = dict(deduped[path])
        merged.update({key: value for key, value in entry.items() if value not in (None, [], "")})
        deduped[path] = merged
    return [deduped[path] for path in order]


def _score_generated_file_entry(entry: Dict[str, Any]) -> tuple:
    content = entry.get("content")
    description = entry.get("description")
    feature_ids = entry.get("feature_ids")
    screen_id = entry.get("screen_id")
    return (
        1 if isinstance(content, str) and content.strip() else 0,
        len(content) if isinstance(content, str) else 0,
        1 if isinstance(description, str) and description.strip() else 0,
        len(feature_ids) if isinstance(feature_ids, list) else 0,
        1 if screen_id else 0,
    )


def _dedupe_generated_files(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    deduped: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for generated_file in files:
        path = generated_file["path"]
        if path not in deduped:
            deduped[path] = dict(generated_file)
            order.append(path)
            continue
        current = deduped[path]
        if _score_generated_file_entry(generated_file) > _score_generated_file_entry(current):
            merged = dict(current)
            merged.update(generated_file)
            deduped[path] = merged
            continue
        merged = dict(generated_file)
        merged.update(current)
        deduped[path] = merged
    return [deduped[path] for path in order]


def _repair_output_shape(ticket: Dict[str, Any], design: Dict[str, Any], output: Dict[str, Any]) -> None:
    if not isinstance(output.get("project"), str) or not output.get("project"):
        output["project"] = ticket["project"]
    if not isinstance(output.get("developer_version"), str) or not output.get("developer_version"):
        output["developer_version"] = "1.0"
    if not isinstance(output.get("handoff_notes"), str):
        output["handoff_notes"] = ""
    if not isinstance(output.get("coverage"), dict):
        output["coverage"] = {}

    files = output.get("files")
    if not isinstance(files, list):
        files = []
        output["files"] = files

    manifest = output.get("manifest")
    if not isinstance(manifest, dict):
        manifest = {}
        output["manifest"] = manifest

    manifest_paths = {"backend": [], "frontend": [], "shared": []}
    for generated_file in files:
        if not isinstance(generated_file, dict):
            continue
        path = generated_file.get("path")
        if not isinstance(path, str) or not path.strip():
            continue
        normalized = _canonical_output_path(path)
        generated_file["path"] = normalized
        if normalized.startswith("services/api/"):
            manifest_paths["backend"].append({"path": normalized})
        elif normalized.startswith("services/frontend/"):
            manifest_paths["frontend"].append({"path": normalized})
        else:
            manifest_paths["shared"].append({"path": normalized})

    for section_name in ("backend", "frontend", "shared"):
        section = manifest.get(section_name)
        if not isinstance(section, dict):
            section = {}
            manifest[section_name] = section
        raw_entries = section.get("files")
        entries: List[Dict[str, Any]] = []
        if isinstance(raw_entries, list):
            for entry in raw_entries:
                coerced = _coerce_manifest_file_entry(entry)
                if coerced is None:
                    continue
                try:
                    coerced["path"] = _canonical_output_path(coerced["path"])
                except ValueError:
                    continue
                entries.append(coerced)
        if not entries:
            entries = manifest_paths[section_name]
        section["files"] = _dedupe_manifest_entries(entries)

    known_paths = {
        entry["path"]
        for section_name in ("backend", "frontend", "shared")
        for entry in manifest[section_name]["files"]
        if isinstance(entry, dict) and isinstance(entry.get("path"), str)
    }
    for required_path in sorted(REQUIRED_RUNTIME_FILES):
        if required_path in known_paths:
            continue
        section_name = "backend" if required_path.startswith("services/api/") else "frontend"
        manifest[section_name]["files"].append({"path": required_path})
        known_paths.add(required_path)

    default_page_path = _default_frontend_page_path(design)
    if default_page_path not in known_paths:
        manifest["frontend"]["files"].append({"path": default_page_path})


def _normalise_coverage_metadata(
    ticket: Dict[str, Any],
    architecture: Dict[str, Any],
    design: Dict[str, Any],
    output: Dict[str, Any],
) -> None:
    coverage = output.get("coverage")
    if not isinstance(coverage, dict):
        coverage = {}
        output["coverage"] = coverage

    # Coverage is deterministic handoff metadata. The orchestrator owns these
    # canonical values rather than relying on the model to repeat them exactly.
    coverage["feature_ids"] = [
        feature["id"] for feature in ticket["features"]
    ]
    coverage["endpoints"] = [
        endpoint["endpoint"] for endpoint in architecture["api_surface"]
    ]
    coverage["entities"] = [
        model["entity"] for model in architecture["data_models"]
    ]
    coverage["screens"] = [
        screen["id"] for screen in design["screens"]
    ]
    coverage["components"] = [
        component["id"] for component in design["components"]
    ]


def _identifier(value: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^0-9a-zA-Z_]+", "_", value).strip("_").lower()
    if not cleaned:
        cleaned = fallback
    if cleaned[0].isdigit():
        cleaned = f"{fallback}_{cleaned}"
    return cleaned


def _pascal_case(value: str, fallback: str = "Generated") -> str:
    words = re.findall(r"[A-Za-z0-9]+", value)
    result = "".join(word[:1].upper() + word[1:] for word in words)
    return result or fallback


def _human_label(value: str) -> str:
    return re.sub(r"[_-]+", " ", value).strip().title() or "Generated"


def _project_context(ticket: Dict[str, Any], architecture: Dict[str, Any]) -> Dict[str, Any]:
    project = ticket.get("project", "Generated Application")
    lower_project = project.lower()
    goals = ticket.get("spec", {}).get("goals", [])
    constraints = ticket.get("spec", {}).get("constraints", [])
    acceptance = ticket.get("spec", {}).get("acceptance_criteria", [])
    domain = "operations"
    eyebrow = "Live system view"
    emphasis = acceptance[0] if acceptance else (goals[0] if goals else "System status")
    if "kitchen" in lower_project or "hotel" in lower_project or "food" in lower_project:
        domain = "kitchen"
        eyebrow = "Hotel kitchen operations"
        emphasis = constraints[0] if constraints else emphasis
    elif "clinic" in lower_project or "patient" in lower_project or "appointment" in lower_project:
        domain = "clinical"
        eyebrow = "Care operations"
    elif "inventory" in lower_project:
        domain = "inventory"
        eyebrow = "Inventory control"
    return {
        "project": project,
        "domain": domain,
        "eyebrow": eyebrow,
        "emphasis": emphasis,
        "goals": goals,
        "constraints": constraints,
    }


def _design_token_value(design: Dict[str, Any], category: str, key: str, fallback: str) -> str:
    tokens = design.get("design_tokens", {})
    values = tokens.get(category, {}) if isinstance(tokens, dict) else {}
    value = values.get(key) if isinstance(values, dict) else None
    return value if isinstance(value, str) and value.strip() else fallback


def _design_font_family(design: Dict[str, Any]) -> str:
    typography = design.get("design_tokens", {}).get("typography", {})
    font_family = typography.get("font_family") if isinstance(typography, dict) else None
    return font_family if isinstance(font_family, str) and font_family.strip() else '"Segoe UI", Tahoma, Geneva, Verdana, sans-serif'


def _default_frontend_page_path(design: Dict[str, Any]) -> str:
    first_screen = (design.get("screens") or [{"name": "Dashboard"}])[0]
    page_name = _pascal_case(first_screen.get("name", "Dashboard"), "Dashboard")
    return f"services/frontend/src/pages/{page_name}.tsx"


def _frontend_function_name(prefix: str, domain: str) -> str:
    return prefix + _pascal_case(domain, "Records")


def _endpoint_parts(endpoint: str) -> tuple:
    parts = endpoint.strip().split(maxsplit=1)
    if len(parts) != 2:
        return "GET", endpoint.strip() or "/api/records"
    return parts[0].upper(), parts[1].strip()


def _domain_from_route(route: str) -> str:
    pieces = [piece for piece in route.strip("/").split("/") if piece and not piece.startswith("{")]
    if pieces and pieces[0] == "api":
        pieces = pieces[1:]
    return _identifier(pieces[0] if pieces else "records", "records")


def _domain_from_path(path: str) -> str:
    name = PurePosixPath(path).stem
    name = re.sub(r"(_service|_router|_api)$", "", name)
    name = re.sub(r"^(use|Use)", "", name)
    return _identifier(name, "records")


def _matching_endpoints(domain: str, architecture: Dict[str, Any]) -> List[Dict[str, str]]:
    matches = []
    for endpoint in architecture.get("api_surface", []):
        raw = endpoint.get("endpoint", "")
        method, route = _endpoint_parts(raw)
        if _domain_from_route(route) == domain:
            matches.append({"method": method, "route": route})
    if matches:
        return matches
    return [{"method": "GET", "route": f"/api/{domain.replace('_', '-')}"}]


def _python_type(field_type: str) -> str:
    normalized = field_type.lower()
    if any(token in normalized for token in ("int", "number")):
        return "int"
    if any(token in normalized for token in ("float", "double", "decimal")):
        return "float"
    if "bool" in normalized:
        return "bool"
    if "list" in normalized or "array" in normalized:
        return "list"
    if "dict" in normalized or "json" in normalized or "object" in normalized:
        return "dict"
    return "str"


def _sample_value(field_name: str, field_type: str) -> Any:
    typed = _python_type(field_type)
    if typed == "int":
        return 1
    if typed == "float":
        return 1.0
    if typed == "bool":
        return True
    if typed == "list":
        return []
    if typed == "dict":
        return {}
    if field_name.lower() == "id":
        return "sample-1"
    return f"Sample {_human_label(field_name)}"


def _entity_for_model_path(path: str, architecture: Dict[str, Any]) -> Dict[str, Any]:
    stem = PurePosixPath(path).stem.lower()
    for model in architecture.get("data_models", []):
        if model.get("entity", "").lower() == stem:
            return model
    return {"entity": _pascal_case(stem, "Record"), "fields": [{"name": "id", "type": "str"}]}


def _model_content(path: str, architecture: Dict[str, Any]) -> str:
    entity = _entity_for_model_path(path, architecture)
    class_name = _pascal_case(entity.get("entity", "Record"), "Record")
    fields = entity.get("fields") or [{"name": "id", "type": "str"}]
    lines = ["from pydantic import BaseModel", "", "", f"class {class_name}(BaseModel):"]
    for field in fields:
        name = _identifier(field.get("name", "field"), "field")
        lines.append(f"    {name}: {_python_type(str(field.get('type', 'str')))}")
    return "\n".join(lines) + "\n"


def _generic_records(architecture: Dict[str, Any], domain: str) -> List[Dict[str, Any]]:
    models = architecture.get("data_models", [])
    selected = models[0] if models else {"entity": domain, "fields": [{"name": "id", "type": "str"}]}
    for model in models:
        if domain in _identifier(model.get("entity", ""), "record"):
            selected = model
            break
    record = {
        _identifier(field.get("name", "field"), "field"): _sample_value(
            field.get("name", "field"),
            str(field.get("type", "str")),
        )
        for field in selected.get("fields", [])
    }
    if "id" not in record:
        record["id"] = "sample-1"
    return [record]


def _python_literal(value: Any) -> str:
    return repr(value)


def _service_content(path: str, architecture: Dict[str, Any]) -> str:
    domain = _domain_from_path(path)
    records = _python_literal(_generic_records(architecture, domain))
    return f"""RECORDS = {records}


def list_records():
    return RECORDS


def update_record(payload):
    record = dict(payload)
    if not record.get("id"):
        record["id"] = f"{{domain}}-{{len(RECORDS) + 1}}"
    for index, current in enumerate(RECORDS):
        if current.get("id") == record.get("id"):
            RECORDS[index] = record
            return record
    RECORDS.append(record)
    return record
"""


def _router_content(path: str, architecture: Dict[str, Any]) -> str:
    domain = _domain_from_path(path)
    service_module = f"{domain}_service"
    endpoints = _matching_endpoints(domain, architecture)
    prefix = endpoints[0]["route"].rstrip("/")
    for endpoint in endpoints:
        route = endpoint["route"].rstrip("/")
        if route.count("/") < prefix.count("/"):
            continue
        prefix_parts = prefix.strip("/").split("/")
        route_parts = route.strip("/").split("/")
        shared = []
        for left, right in zip(prefix_parts, route_parts):
            if left != right:
                break
            shared.append(left)
        prefix = "/" + "/".join(shared)
    if not prefix.startswith("/api"):
        prefix = f"/api/{domain.replace('_', '-')}"

    lines = [
        "from typing import Dict",
        "",
        "from fastapi import APIRouter",
        f"from services.{service_module} import list_records, update_record",
        "",
        f'router = APIRouter(prefix="{prefix}", tags=["{domain.replace("_", "-")}"])',
        "",
    ]
    used_names = set()
    for endpoint in endpoints:
        method = endpoint["method"].lower()
        route = endpoint["route"].rstrip("/")
        subpath = route[len(prefix):] if route.startswith(prefix) else ""
        subpath = subpath or ""
        fn_name = _identifier(f"{method}_{domain}_{subpath}", "handler")
        while fn_name in used_names:
            fn_name = f"{fn_name}_{len(used_names)}"
        used_names.add(fn_name)
        lines.append(f'@router.{method}("{subpath}")')
        if method in {"post", "put", "patch"}:
            lines.extend([f"def {fn_name}(payload: Dict):", "    return update_record(payload)", ""])
        else:
            lines.extend([f"def {fn_name}():", "    return list_records()", ""])
    return "\n".join(lines).rstrip() + "\n"


def _main_content(ticket: Dict[str, Any], architecture: Dict[str, Any]) -> str:
    title = ticket.get("project", "Generated Application")
    lines = [
        "from typing import Dict",
        "",
        "from fastapi import FastAPI",
        "from fastapi.middleware.cors import CORSMiddleware",
        "",
        f'app = FastAPI(title="{title} API")',
        "app.add_middleware(",
        "    CORSMiddleware,",
        '    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],',
        "    allow_credentials=True,",
        '    allow_methods=["*"],',
        '    allow_headers=["*"],',
        ")",
        "",
        "",
        '@app.get("/health")',
        "def health():",
        '    return {"status": "ok"}',
        "",
    ]
    used_names = {"health"}
    for endpoint in architecture.get("api_surface", []):
        method, route = _endpoint_parts(endpoint.get("endpoint", "GET /api/records"))
        domain = _domain_from_route(route)
        records = _python_literal(_generic_records(architecture, domain))
        fn_name = _identifier(f"{method.lower()}_{domain}_{route}", "handler")
        while fn_name in used_names:
            fn_name = f"{fn_name}_{len(used_names)}"
        used_names.add(fn_name)
        lines.extend([f'@app.{method.lower()}("{route}")'])
        if method.lower() in {"post", "put", "patch"}:
            lines.extend(
                [
                    f"def {fn_name}(payload: Dict):",
                    '    return {"status": "updated", "record": payload}',
                    "",
                ]
            )
        else:
            lines.extend([f"def {fn_name}():", f"    return {records}", ""])
    return "\n".join(lines)


def _api_client_content(path: str, architecture: Dict[str, Any]) -> str:
    if path.endswith("client.ts"):
        return """import axios from "axios";

const apiClient = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8001",
  timeout: 8000,
});

export default apiClient;
"""
    domain = _domain_from_path(path)
    endpoint = next(
        (
            item["route"]
            for item in _matching_endpoints(domain, architecture)
            if item["method"] == "GET"
        ),
        f"/api/{domain.replace('_', '-')}",
    )
    fetch_name = _frontend_function_name("fetch", domain)
    return f"""import apiClient from "./client";

export type { _pascal_case(domain, "Record") }Record = Record<string, unknown>;

export async function {fetch_name}(): Promise<{_pascal_case(domain, "Record")}Record[]> {{
  const response = await apiClient.get<{_pascal_case(domain, "Record")}Record[]>("{endpoint}");
  return response.data;
}}
"""


def _hook_content(path: str) -> str:
    domain = _domain_from_path(path)
    fetch_name = _frontend_function_name("fetch", domain)
    hook_name = _frontend_function_name("use", domain)
    type_name = f"{_pascal_case(domain, 'Record')}Record"
    return f"""import {{ useEffect, useState }} from "react";

import {{ {fetch_name}, type {type_name} }} from "../api/{domain}";

export function {hook_name}() {{
  const [data, setData] = useState<{type_name}[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {{
    {fetch_name}()
      .then(setData)
      .catch((err: Error) => setError(err.message))
      .finally(() => setLoading(false));
  }}, []);

  return {{ data, loading, error }};
}}
"""


def _component_content(path: str) -> str:
    name = _pascal_case(PurePosixPath(path).stem, "GeneratedPanel")
    title = _human_label(PurePosixPath(path).stem)
    return f"""interface Props {{
  data?: Record<string, unknown>[];
}}

export function {name}({{ data = [] }}: Props) {{
  return (
    <section className="panel">
      <h2>{title}</h2>
      <div className="record-list">
        {{data.map((record, index) => (
          <article className="record-card" key={{String(record.id ?? index)}}>
            {{Object.entries(record).map(([key, value]) => (
              <span key={{key}}>
                <strong>{{key}}</strong> {{String(value)}}
              </span>
            ))}}
          </article>
        ))}}
      </div>
    </section>
  );
}}
"""


def _page_content(path: str, ticket: Dict[str, Any], architecture: Dict[str, Any]) -> str:
    title = PurePosixPath(path).stem
    context = _project_context(ticket, architecture)
    project = context["project"]
    endpoints = [
        {"label": endpoint.get("description") or endpoint.get("endpoint"), "endpoint": _endpoint_parts(endpoint.get("endpoint", ""))[1]}
        for endpoint in architecture.get("api_surface", [])
        if _endpoint_parts(endpoint.get("endpoint", ""))[0] == "GET"
    ] or [{"label": "Records", "endpoint": "/api/records"}]
    endpoints_json = json.dumps(endpoints, indent=2)
    return f"""import {{ useEffect, useState }} from "react";

import apiClient from "../api/client";

const endpoints = {endpoints_json};

export function {_pascal_case(title, "GeneratedPage")}() {{
  const [data, setData] = useState<Record<string, unknown[]>>({{}});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {{
    Promise.all(
      endpoints.map((item) =>
        apiClient.get(item.endpoint).then((response) => [item.label, response.data] as const)
      )
    )
      .then((entries) => setData(Object.fromEntries(entries)))
      .catch((err: Error) => setError(err.message))
      .finally(() => setLoading(false));
  }}, []);

  return (
    <main className="dashboard">
      <header className="dashboard-header">
        <div>
          <p>{context["eyebrow"]}</p>
          <h1>{_human_label(title)}</h1>
        </div>
        <aside className="headline-note">{context["emphasis"]}</aside>
      </header>
      {{loading && <p className="state">Loading application data...</p>}}
      {{error && <p className="state error">Unable to load data: {{error}}</p>}}
      {{!loading && !error && (
        <div className="dashboard-grid">
          {{Object.entries(data).map(([label, records]) => (
            <section className="panel" key={{label}}>
              <h2>{{label}}</h2>
              <div className="record-list">
                {{records.map((record, index) => (
                  <article className="record-card" key={{String((record as Record<string, unknown>).id ?? index)}}>
                    {{Object.entries(record as Record<string, unknown>).map(([key, value]) => (
                      <span key={{key}}>
                        <strong>{{key}}</strong> {{String(value)}}
                      </span>
                    ))}}
                  </article>
                ))}}
              </div>
            </section>
          ))}}
        </div>
      )}}
    </main>
  );
}}
"""


def _frontend_static_content(path: str, ticket: Dict[str, Any], design: Dict[str, Any]) -> Optional[str]:
    context = _project_context(ticket, {})
    project = context["project"]
    package_name = _project_slug(project)
    first_screen = (design.get("screens") or [{"route": "/", "name": "Dashboard"}])[0]
    page_name = _pascal_case(first_screen.get("name", "Dashboard"), "Dashboard")
    if path == "services/frontend/.env.example":
        return "VITE_API_BASE_URL=http://localhost:8001\n"
    if path == "services/frontend/README.md":
        return f"""# {project} Frontend

## Setup

```powershell
cd services/frontend
npm install
npm run dev
```

Open `http://localhost:5173` after the Vite server starts.

This frontend expects the generated API at `http://localhost:8001`. Copy `.env.example` to `.env` if you need to change `VITE_API_BASE_URL`.
"""
    if path == "services/frontend/index.html":
        return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>{project}</title>
  </head>
  <body>
    <div id="root"></div>
    <script type="module" src="/src/main.tsx"></script>
  </body>
</html>
"""
    if path == "services/frontend/package.json":
        return json.dumps(
            {
                "name": package_name,
                "private": True,
                "version": "1.0.0",
                "type": "module",
                "scripts": {
                    "dev": "vite --host 0.0.0.0",
                    "build": "tsc -p tsconfig.json && vite build",
                    "preview": "vite preview",
                },
                "dependencies": {
                    "axios": "^1.7.2",
                    "react": "^18.2.0",
                    "react-dom": "^18.2.0",
                    "react-router-dom": "^6.23.1",
                },
                "devDependencies": {
                    "@types/react": "^18.2.66",
                    "@types/react-dom": "^18.2.22",
                    "@vitejs/plugin-react": "^4.2.1",
                    "typescript": "^5.4.5",
                    "vite": "^5.2.11",
                },
            },
            indent=2,
        ) + "\n"
    if path == "services/frontend/src/main.tsx":
        return """import React from "react";
import ReactDOM from "react-dom/client";

import App from "./App";
import "./tokens.css";

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
"""
    if path == "services/frontend/src/vite-env.d.ts":
        return '/// <reference types="vite/client" />\n'
    if path == "services/frontend/src/App.tsx":
        return """import { RouterProvider } from "react-router-dom";

import { router } from "./router";

export default function App() {
  return <RouterProvider router={router} />;
}
"""
    if path == "services/frontend/src/router.tsx":
        route = first_screen.get("route", "/")
        return f"""import {{ createBrowserRouter, Navigate, useRouteError }} from "react-router-dom";

import {{ {page_name} }} from "./pages/{page_name}";

function RouteError() {{
  const error = useRouteError() as {{ statusText?: string; message?: string }};

  return (
    <main className="dashboard">
      <section className="state error">
        <h1>Something went wrong</h1>
        <p>{{error?.statusText || error?.message || "The application could not load this route."}}</p>
      </section>
    </main>
  );
}}

function NotFound() {{
  return (
    <main className="dashboard">
      <section className="state">
        <h1>Page not found</h1>
        <p>Open the generated application from its home page or configured dashboard route.</p>
      </section>
    </main>
  );
}}

export const router = createBrowserRouter([
  {{
    path: "/",
    element: {('<' + page_name + ' />') if route == '/' else f'<Navigate to="{route}" replace />'},
    errorElement: <RouteError />,
  }},
  {{
    path: "{route}",
    element: <{page_name} />,
    errorElement: <RouteError />,
  }},
  {{
    path: "*",
    element: <NotFound />,
  }},
]);
"""
    if path == "services/frontend/src/tokens.css":
        font_family = _design_font_family(design)
        primary = _design_token_value(design, "colors", "primary", "#2f6fed")
        primary_dark = _design_token_value(design, "colors", "primary_dark", "#1f4fb3")
        secondary = _design_token_value(design, "colors", "secondary", "#f0b429")
        background = _design_token_value(design, "colors", "background", "#f4f7f9")
        surface = _design_token_value(design, "colors", "surface", "#ffffff")
        text_primary = _design_token_value(design, "colors", "text_primary", "#243241")
        text_secondary = _design_token_value(design, "colors", "text_secondary", "#65758b")
        error = _design_token_value(design, "colors", "error", "#b42318")
        success = _design_token_value(design, "colors", "success", "#18794e")
        warning = _design_token_value(design, "colors", "warning", "#b26a00")
        return f""":root {{
  --color-primary: {primary};
  --color-primary-dark: {primary_dark};
  --color-secondary: {secondary};
  --color-background: {background};
  --color-surface: {surface};
  --color-text: {text_primary};
  --color-text-muted: {text_secondary};
  --color-error: {error};
  --color-success: {success};
  --color-warning: {warning};
  --shadow-soft: 0 18px 40px rgba(15, 23, 42, 0.08);
  font-family: {font_family};
  color: var(--color-text);
  background:
    radial-gradient(circle at top left, color-mix(in srgb, var(--color-secondary) 22%, transparent) 0, transparent 32%),
    linear-gradient(180deg, color-mix(in srgb, var(--color-background) 82%, white) 0%, var(--color-background) 100%);
}}

* {{
  box-sizing: border-box;
}}

html, body, #root {{
  min-height: 100%;
}}

body {{
  margin: 0;
}}

.dashboard {{
  min-height: 100vh;
  padding: 32px;
}}

.dashboard-header {{
  align-items: end;
  display: grid;
  gap: 16px;
  grid-template-columns: minmax(0, 1fr) minmax(220px, 320px);
  margin-bottom: 28px;
}}

.dashboard-header p {{
  color: var(--color-text-muted);
  font-size: 14px;
  font-weight: 600;
  letter-spacing: 0.04em;
  margin: 0 0 6px;
  text-transform: uppercase;
}}

.dashboard-header h1 {{
  font-size: clamp(32px, 4vw, 48px);
  line-height: 1;
  margin: 0;
}}

.headline-note {{
  align-self: stretch;
  background: linear-gradient(135deg, var(--color-primary), var(--color-primary-dark));
  border-radius: 8px;
  box-shadow: var(--shadow-soft);
  color: white;
  display: flex;
  font-size: 14px;
  font-weight: 600;
  justify-content: center;
  padding: 18px;
  text-align: center;
}}

.dashboard-grid {{
  display: grid;
  gap: 18px;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
}}

.panel,
.state {{
  background: color-mix(in srgb, var(--color-surface) 92%, white);
  border: 1px solid color-mix(in srgb, var(--color-primary) 10%, #d7dde5);
  border-radius: 8px;
  box-shadow: var(--shadow-soft);
  padding: 20px;
}}

.panel h2 {{
  font-size: 18px;
  margin: 0 0 16px;
}}

.record-list {{
  display: grid;
  gap: 12px;
}}

.record-card {{
  background: linear-gradient(180deg, rgba(255,255,255,0.8), rgba(255,255,255,0.98));
  border: 1px solid color-mix(in srgb, var(--color-primary) 12%, #e4ebf1);
  border-radius: 6px;
  display: grid;
  gap: 8px;
  padding: 14px;
}}

.record-card span {{
  align-items: baseline;
  display: flex;
  gap: 12px;
  justify-content: space-between;
}}

.record-card strong {{
  color: var(--color-text-muted);
  font-size: 12px;
  font-weight: 700;
  text-transform: uppercase;
}}

.state {{
  font-weight: 600;
}}

.error {{
  color: var(--color-error);
}}

@media (max-width: 860px) {{
  .dashboard {{
    padding: 20px;
  }}

  .dashboard-header {{
    grid-template-columns: 1fr;
  }}
}}
"""
    if path == "services/frontend/tsconfig.json":
        return """{
  "compilerOptions": {
    "target": "ES2020",
    "useDefineForClassFields": true,
    "lib": ["DOM", "DOM.Iterable", "ES2020"],
    "allowJs": false,
    "skipLibCheck": true,
    "esModuleInterop": true,
    "allowSyntheticDefaultImports": true,
    "strict": true,
    "forceConsistentCasingInFileNames": true,
    "module": "ESNext",
    "moduleResolution": "Node",
    "resolveJsonModule": true,
    "isolatedModules": true,
    "noEmit": true,
    "jsx": "react-jsx"
  },
  "include": ["src"]
}
"""
    if path in {"services/frontend/tsconfig.app.json", "services/frontend/tsconfig.node.json"}:
        return '{ "extends": "./tsconfig.json" }\n'
    if path == "services/frontend/vite.config.ts":
        return """import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
  },
});
"""
    return None


def _fallback_scaffold_content(
    path: str,
    ticket: Dict[str, Any],
    architecture: Dict[str, Any],
    design: Dict[str, Any],
) -> Optional[str]:
    project = ticket.get("project", "Generated Application")
    if path == "services/api/.env.example":
        return "APP_NAME=Generated API\nCORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173\n"
    if path == "services/api/README.md":
        return f"""# {project} API

## Setup

```powershell
cd services/api
python -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
pip install -r requirements.txt
uvicorn main:app --reload --port 8001
```

The API runs at `http://localhost:8001`.
"""
    if path == "services/api/requirements.txt":
        return "fastapi==0.110.0\nuvicorn[standard]==0.29.0\npydantic==2.7.1\npython-dotenv==1.0.1\n"
    if path == "services/api/main.py":
        return _main_content(ticket, architecture)
    if path.startswith("services/api/models/") and path.endswith(".py"):
        return _model_content(path, architecture)
    if path.startswith("services/api/services/") and path.endswith(".py"):
        return _service_content(path, architecture)
    if path.startswith("services/api/routers/") and path.endswith(".py"):
        return _router_content(path, architecture)
    frontend_content = _frontend_static_content(path, ticket, design)
    if frontend_content is not None:
        return frontend_content
    if path.startswith("services/frontend/src/api/") and path.endswith(".ts"):
        return _api_client_content(path, architecture)
    if path.startswith("services/frontend/src/hooks/") and path.endswith(".ts"):
        return _hook_content(path)
    if path.startswith("services/frontend/src/components/") and path.endswith(".tsx"):
        return _component_content(path)
    if path.startswith("services/frontend/src/pages/") and path.endswith(".tsx"):
        return _page_content(path, ticket, architecture)
    return None


def _repair_missing_manifest_content(
    ticket: Dict[str, Any],
    architecture: Dict[str, Any],
    design: Dict[str, Any],
    output: Dict[str, Any],
) -> None:
    manifest = output.get("manifest")
    files = output.get("files")
    if not isinstance(manifest, dict) or not isinstance(files, list):
        return

    existing_paths = {
        _normalise_output_path(generated_file["path"])
        for generated_file in files
        if isinstance(generated_file, dict) and generated_file.get("path")
    }
    manifest_entries: Dict[str, Dict[str, Any]] = {}
    for section_name in ("backend", "frontend", "shared"):
        section = manifest.get(section_name, {})
        if not isinstance(section, dict):
            continue
        for entry in section.get("files", []):
            if isinstance(entry, dict) and entry.get("path"):
                path = _canonical_output_path(entry["path"])
                manifest_entries[path] = entry

    for path, entry in sorted(manifest_entries.items()):
        content = _fallback_scaffold_content(path, ticket, architecture, design)
        if path in existing_paths:
            for generated_file in files:
                if not isinstance(generated_file, dict):
                    continue
                if generated_file.get("path") != path:
                    continue
                if not generated_file.get("description"):
                    generated_file["description"] = (
                        entry.get("description") or f"Generated project file: {path}"
                    )
                if "feature_ids" not in generated_file:
                    generated_file["feature_ids"] = entry.get("feature_ids", [])
                if "screen_id" not in generated_file:
                    generated_file["screen_id"] = entry.get("screen_id")
                if (
                    content is not None
                    and (not isinstance(generated_file.get("content"), str) or not generated_file["content"].strip())
                ):
                    generated_file["content"] = content
            continue
        if content is None:
            continue
        files.append(
            {
                "path": path,
                "description": entry.get("description")
                or f"Generated project file: {path}",
                "feature_ids": entry.get("feature_ids", []),
                "screen_id": entry.get("screen_id"),
                "content": content,
            }
        )
        existing_paths.add(path)

    output["files"] = _dedupe_generated_files(
        [
            generated_file
            for generated_file in files
            if isinstance(generated_file, dict) and generated_file.get("path")
        ]
    )


def _validate_coverage(
    actual: Dict[str, Any],
    expected_key: str,
    expected_values: set,
) -> None:
    values = actual.get(expected_key)
    if not isinstance(values, list):
        raise ValueError(f"Coverage field '{expected_key}' must be an array.")
    missing = expected_values.difference(values)
    if missing:
        raise ValueError(
            f"Developer output does not cover {expected_key}: "
            + ", ".join(sorted(missing))
        )


def _files_by_path(output: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {
        generated_file["path"]: generated_file
        for generated_file in output["files"]
        if isinstance(generated_file, dict) and isinstance(generated_file.get("path"), str)
    }


def _require_file_text(files_by_path: Dict[str, Dict[str, Any]], path: str) -> str:
    generated_file = files_by_path.get(path)
    if generated_file is None:
        raise ValueError(f"Developer output is missing required runtime file: {path}")
    content = generated_file.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError(f"Required runtime file is empty: {path}")
    return content


def _validate_frontend_package_json(content: str) -> None:
    try:
        package = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(f"services/frontend/package.json is invalid JSON: {exc}") from exc

    scripts = package.get("scripts")
    if not isinstance(scripts, dict):
        raise ValueError("services/frontend/package.json must define scripts.")
    for script in ("dev", "build"):
        if not scripts.get(script):
            raise ValueError(
                f"services/frontend/package.json must define a '{script}' script."
            )

    dependencies = package.get("dependencies")
    dev_dependencies = package.get("devDependencies")
    if not isinstance(dependencies, dict):
        dependencies = {}
    if not isinstance(dev_dependencies, dict):
        dev_dependencies = {}
    required_packages = {
        "react",
        "react-dom",
        "vite",
        "typescript",
        "@vitejs/plugin-react",
    }
    installed_packages = set(dependencies) | set(dev_dependencies)
    missing = required_packages.difference(installed_packages)
    if missing:
        raise ValueError(
            "services/frontend/package.json is missing required packages: "
            + ", ".join(sorted(missing))
        )


def _validate_required_runtime_files(output: Dict[str, Any]) -> None:
    files_by_path = _files_by_path(output)
    missing = REQUIRED_RUNTIME_FILES.difference(files_by_path)
    if missing:
        raise ValueError(
            "Developer output is missing required runtime files: "
            + ", ".join(sorted(missing))
        )

    frontend_package = _require_file_text(
        files_by_path,
        "services/frontend/package.json",
    )
    _validate_frontend_package_json(frontend_package)

    frontend_readme = _require_file_text(
        files_by_path,
        "services/frontend/README.md",
    ).lower()
    for phrase in ("npm install", "npm run dev", "localhost:5173"):
        if phrase not in frontend_readme:
            raise ValueError(
                "services/frontend/README.md must tell the user to run "
                f"'{phrase}'."
            )

    backend_requirements = _require_file_text(
        files_by_path,
        "services/api/requirements.txt",
    ).lower()
    for package in ("fastapi", "uvicorn"):
        if package not in backend_requirements:
            raise ValueError(
                "services/api/requirements.txt must include "
                f"'{package}'."
            )

    backend_readme = _require_file_text(
        files_by_path,
        "services/api/README.md",
    ).lower()
    for phrase in ("pip install -r requirements.txt", "uvicorn", "localhost:8001"):
        if phrase not in backend_readme:
            raise ValueError(
                "services/api/README.md must tell the user to run "
                f"'{phrase}'."
            )

    backend_main = _require_file_text(files_by_path, "services/api/main.py")
    try:
        ast.parse(backend_main)
    except SyntaxError as exc:
        raise ValueError(f"services/api/main.py contains invalid Python: {exc}") from exc

    frontend_router = _require_file_text(files_by_path, "services/frontend/src/router.tsx")
    required_router_fragments = (
        'path: "/"',
        'path: "*"',
        "errorElement",
    )
    for fragment in required_router_fragments:
        if fragment not in frontend_router:
            raise ValueError(
                "services/frontend/src/router.tsx must define a home route, "
                f"catch-all route, and route error UI; missing {fragment}."
            )


def _validate_developer_output(
    ticket: Dict[str, Any],
    architecture: Dict[str, Any],
    design: Dict[str, Any],
    output: Dict[str, Any],
) -> None:
    _require_fields(
        output,
        (
            "project",
            "developer_version",
            "manifest",
            "files",
            "coverage",
            "handoff_notes",
        ),
        "Developer output",
    )
    if output["project"] != ticket["project"]:
        raise ValueError("Developer output project does not match the input handoffs.")
    if not isinstance(output["manifest"], dict):
        raise ValueError("Developer output 'manifest' must be an object.")
    if not isinstance(output["files"], list) or not output["files"]:
        raise ValueError("Developer output 'files' must be a non-empty array.")

    generated_paths = []
    for generated_file in output["files"]:
        if not isinstance(generated_file, dict):
            raise ValueError("Every generated file entry must be an object.")
        _require_fields(
            generated_file,
            ("path", "description", "content"),
            "Generated file",
        )
        generated_file["path"] = _normalise_output_path(generated_file["path"])
        if not isinstance(generated_file["content"], str):
            raise ValueError(
                f"Generated file content must be text: {generated_file['path']}"
            )
        generated_paths.append(generated_file["path"])

    if len(generated_paths) != len(set(generated_paths)):
        raise ValueError("Developer output contains duplicate file paths.")

    manifest_paths = _manifest_paths(output["manifest"])
    file_paths = set(generated_paths)
    if manifest_paths != file_paths:
        missing_content = manifest_paths.difference(file_paths)
        missing_manifest = file_paths.difference(manifest_paths)
        details = []
        if missing_content:
            details.append("missing content: " + ", ".join(sorted(missing_content)))
        if missing_manifest:
            details.append("missing manifest entries: " + ", ".join(sorted(missing_manifest)))
        raise ValueError("Manifest/file mismatch; " + "; ".join(details))

    _validate_required_runtime_files(output)

    coverage = output["coverage"]
    if not isinstance(coverage, dict):
        raise ValueError("Developer output 'coverage' must be an object.")
    _validate_coverage(
        coverage,
        "feature_ids",
        {feature["id"] for feature in ticket["features"]},
    )
    _validate_coverage(
        coverage,
        "endpoints",
        {endpoint["endpoint"] for endpoint in architecture["api_surface"]},
    )
    _validate_coverage(
        coverage,
        "entities",
        {model["entity"] for model in architecture["data_models"]},
    )
    _validate_coverage(
        coverage,
        "screens",
        {screen["id"] for screen in design["screens"]},
    )
    _validate_coverage(
        coverage,
        "components",
        {component["id"] for component in design["components"]},
    )


def _build_repair_prompt(
    original_prompt: str,
    raw_output: str,
    validation_error: str,
) -> str:
    return (
        f"{original_prompt}\n\n"
        "REPAIR REQUIRED:\n"
        f"The previous JSON failed validation with this exact error:\n"
        f"{validation_error}\n\n"
        "Correct the previous output below. Preserve complete file contents that "
        "are already valid, add any missing required fields/files/coverage, and "
        "return only the complete corrected JSON object. Every files[] item must "
        "contain path, description, feature_ids, screen_id, and content.\n\n"
        f"PREVIOUS OUTPUT:\n{raw_output}"
    )


def _parse_and_validate_output(
    ticket: Dict[str, Any],
    architecture: Dict[str, Any],
    design: Dict[str, Any],
    raw_output: str,
) -> Dict[str, Any]:
    output = _extract_json(raw_output)
    _repair_output_shape(ticket, design, output)
    _normalise_generated_file_metadata(output)
    _normalise_coverage_metadata(ticket, architecture, design, output)
    _repair_missing_manifest_content(ticket, architecture, design, output)
    _validate_developer_output(ticket, architecture, design, output)
    return output


def _project_slug(project: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", project.lower()).strip("-")
    return slug or "generated-project"


def materialize_project(
    output: Dict[str, Any],
    output_root: Path = DEFAULT_OUTPUT_ROOT,
) -> Path:
    root = Path(output_root).resolve() / _project_slug(output["project"])
    root.mkdir(parents=True, exist_ok=True)

    for generated_file in output["files"]:
        relative_path = Path(*PurePosixPath(generated_file["path"]).parts)
        target = (root / relative_path).resolve()
        if root != target and root not in target.parents:
            raise ValueError(f"Unsafe generated file path: {generated_file['path']}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(generated_file["content"], encoding="utf-8")

    manifest_path = root / "developer-manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "project": output["project"],
                "developer_version": output["developer_version"],
                "manifest": output["manifest"],
                "coverage": output["coverage"],
                "handoff_notes": output["handoff_notes"],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return root


class DeveloperAgent:
    def __init__(
        self,
        model: Optional[str] = None,
        skill_file: Path = SKILL_FILE,
        llm: Optional[LLMTracker] = None,
    ) -> None:
        load_dotenv(ENV_FILE, override=True)
        self.model = model or os.getenv("OPENROUTER_MODEL", DEFAULT_MODEL)
        self.skill_file = Path(skill_file)
        self.skill_text = _read_file(self.skill_file, "Developer skill")
        self.llm = llm or LLMTracker(
            model=self.model,
            provider="openrouter",
            env_file=ENV_FILE,
            model_env="OPENROUTER_MODEL",
            default_model=DEFAULT_MODEL,
        )

    def run(
        self,
        pm_ticket: JsonInput,
        architecture: JsonInput,
        design: JsonInput,
        design_root: Path = DEFAULT_DESIGN_ROOT,
        design_assets: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        ticket_data = _parse_json_input(pm_ticket, "PM ticket")
        architecture_data = _parse_json_input(architecture, "Architecture handoff")
        design_data = _parse_json_input(design, "Design handoff")
        _validate_handoffs(ticket_data, architecture_data, design_data)

        assets = (
            design_assets
            if design_assets is not None
            else load_design_assets(design_data, Path(design_root))
        )
        prompt = _build_prompt(
            ticket_data,
            architecture_data,
            design_data,
            assets,
            self.skill_text,
        )
        generation_metadata = {
            "project": ticket_data["project"],
            "skill_file": str(self.skill_file),
            "workflow": "development",
            "feature_count": len(ticket_data["features"]),
            "screen_count": len(design_data["screens"]),
        }
        max_new_tokens = int(os.getenv("DEVELOPER_MAX_TOKENS", "8192"))
        raw_output = self.llm.generate(
            prompt=prompt,
            event_name="developer_agent",
            metadata=generation_metadata,
            max_new_tokens=max_new_tokens,
            temperature=0.1,
        )
        try:
            return _parse_and_validate_output(
                ticket_data,
                architecture_data,
                design_data,
                raw_output,
            )
        except ValueError as exc:
            repair_output = self.llm.generate(
                prompt=_build_repair_prompt(prompt, raw_output, str(exc)),
                event_name="developer_agent_repair",
                metadata={
                    **generation_metadata,
                    "validation_error": str(exc),
                },
                max_new_tokens=max_new_tokens,
                temperature=0.0,
            )
            return _parse_and_validate_output(
                ticket_data,
                architecture_data,
                design_data,
                repair_output,
            )


def developer_agent(
    pm_ticket: JsonInput,
    architecture: JsonInput,
    design: JsonInput,
    design_root: Path = DEFAULT_DESIGN_ROOT,
    design_assets: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    return DeveloperAgent().run(
        pm_ticket=pm_ticket,
        architecture=architecture,
        design=design,
        design_root=design_root,
        design_assets=design_assets,
    )
