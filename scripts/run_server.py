from __future__ import annotations

from pathlib import Path

import uvicorn

from travel_agent.config import Settings


def main() -> int:
    settings = Settings()
    if settings.auth_enabled and settings.auth_status != "ok":
        raise SystemExit(
            "Auth is enabled but incomplete. Run scripts/setup_auth.ps1 first. "
            f"Status: {settings.auth_status}"
        )

    if settings.https_enabled:
        cert = Path(settings.ssl_certfile)
        key = Path(settings.ssl_keyfile)
        if not cert.exists() or not key.exists():
            raise SystemExit(
                "HTTPS is enabled but the certificate is missing. "
                "Run: uv run python scripts/generate_cert.py"
            )
        print(f"HTTPS: https://{settings.app_host}:{settings.https_port}/")
        uvicorn.run(
            "travel_agent.api.app:app",
            host=settings.app_host,
            port=settings.https_port,
            ssl_certfile=str(cert),
            ssl_keyfile=str(key),
        )
    else:
        print(f"HTTP: http://{settings.app_host}:{settings.app_port}/")
        uvicorn.run(
            "travel_agent.api.app:app",
            host=settings.app_host,
            port=settings.app_port,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
