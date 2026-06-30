from typing import Any, Dict


class TestingAgent:
    """Reserved for a future explicit testing stage."""

    def run(self, *_args: Any, **_kwargs: Any) -> Dict[str, str]:
        return {"status": "not_configured", "agent": "testing"}

