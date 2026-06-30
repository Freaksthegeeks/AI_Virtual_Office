from pathlib import Path
from typing import Any, Dict, Optional

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from observability.langfuse_client import flush_langfuse, initialize_langfuse
from orchestrator.workflow_executor import (
    OUTPUT_ROOT,
    get_run_status,
    load_architecture,
    load_design,
    load_developer,
    run_pm,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = PROJECT_ROOT / "static"

load_dotenv(PROJECT_ROOT / ".env")

app = FastAPI(title="Virtual AI Office", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/outputs", StaticFiles(directory=OUTPUT_ROOT), name="outputs")


class PromptRequest(BaseModel):
    user_prompt: str
    run_id: Optional[str] = None


class RunRequest(BaseModel):
    run_id: str


@app.on_event("startup")
def startup() -> None:
    try:
        initialize_langfuse()
    except Exception as exc:
        print(f"[WARN] Langfuse initialization skipped: {exc}", flush=True)


@app.on_event("shutdown")
def shutdown() -> None:
    flush_langfuse()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "app": "virtual-ai-office", "outputs": str(OUTPUT_ROOT)}


@app.post("/api/run/pm")
def api_run_pm(request: PromptRequest):
    try:
        return run_pm(request.user_prompt, request.run_id)
    except Exception as exc:
        return JSONResponse(status_code=500, content={"error": str(exc)})


@app.post("/api/run/architecture")
def api_run_architecture(request: RunRequest):
    try:
        return load_architecture(request.run_id)
    except FileNotFoundError as exc:
        return JSONResponse(status_code=409, content={"error": str(exc)})
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"error": str(exc)})
    except Exception as exc:
        return JSONResponse(status_code=500, content={"error": str(exc)})


@app.post("/api/run/design")
def api_run_design(request: RunRequest):
    try:
        return load_design(request.run_id)
    except FileNotFoundError as exc:
        return JSONResponse(status_code=409, content={"error": str(exc)})
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"error": str(exc)})
    except Exception as exc:
        return JSONResponse(status_code=500, content={"error": str(exc)})


@app.post("/api/run/developer")
def api_run_developer(request: RunRequest):
    try:
        return load_developer(request.run_id)
    except FileNotFoundError as exc:
        return JSONResponse(status_code=409, content={"error": str(exc)})
    except ValueError as exc:
        return JSONResponse(status_code=422, content={"error": str(exc)})
    except Exception as exc:
        return JSONResponse(status_code=500, content={"error": str(exc)})


@app.get("/api/run/{run_id}")
def api_run_status(run_id: str):
    try:
        return get_run_status(run_id)
    except FileNotFoundError as exc:
        return JSONResponse(status_code=404, content={"error": str(exc)})

