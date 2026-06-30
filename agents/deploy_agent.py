from typing import Any, Dict


class DeployAgent:
    """Reserved for a future explicit deployment stage."""

    def run(self, *_args: Any, **_kwargs: Any) -> Dict[str, str]:
        return {"status": "not_configured", "agent": "deploy"}

