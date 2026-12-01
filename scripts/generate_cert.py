from __future__ import annotations

import argparse
from pathlib import Path

from travel_agent.config import Settings
from travel_agent.services.tls import ensure_self_signed_certificate


def main() -> int:
    settings = Settings()
    parser = argparse.ArgumentParser(
        description="Generate a local self-signed certificate for HTTPS.",
    )
    parser.add_argument("--cert", default=settings.ssl_certfile)
    parser.add_argument("--key", default=settings.ssl_keyfile)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    created = ensure_self_signed_certificate(
        Path(args.cert),
        Path(args.key),
        force=args.force,
    )
    state = "created" if created else "already valid"
    print(f"Certificate {state}: {args.cert}")
    print(f"Private key: {args.key}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
