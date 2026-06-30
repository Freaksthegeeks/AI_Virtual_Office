# Virtual AI Office

Unified orchestration app for the PM, Architecture, Design, and Developer agents.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Open `http://127.0.0.1:8000`.

Agent-specific API keys and model settings live in `config/pm.env`, `config/architecture.env`, `config/design.env`, and `config/developer.env`.

## Figma Plugin

The Figma importer lives in `figma-plugin/`. In Figma, import that folder as a development plugin, then paste a generated `outputs/design/<Project>/figma_payload.json` payload into the plugin UI.
