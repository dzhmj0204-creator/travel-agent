from __future__ import annotations

import json
import time

from travel_agent.config import Settings
from travel_agent.services.llm import create_llm_client


SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


def main() -> int:
    settings = Settings()
    client = create_llm_client(settings)
    started = time.perf_counter()
    try:
        result = client.generate_json(
            system_prompt="You are a connectivity probe.",
            user_prompt='Return exactly {"ok": true}.',
            json_schema=SCHEMA,
        )
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            close()
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    print(
        json.dumps(
            {
                "provider": settings.llm_provider_name,
                "model": settings.llm_model,
                "latency_ms": elapsed_ms,
                "result": result,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
