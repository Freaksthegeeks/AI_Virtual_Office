import argparse
import json

from orchestrator.workflow_executor import load_architecture, load_design, load_developer, run_pm


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Virtual AI Office workflow.")
    parser.add_argument("prompt", help="User prompt, for example: develop an application")
    parser.add_argument("--through", choices=["pm", "architecture", "design", "developer"], default="developer")
    args = parser.parse_args()

    pm_result = run_pm(args.prompt)
    run_id = pm_result["run_id"]
    result = pm_result
    if args.through in {"architecture", "design", "developer"}:
        result = load_architecture(run_id)
    if args.through in {"design", "developer"}:
        result = load_design(run_id)
    if args.through == "developer":
        result = load_developer(run_id)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

