from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from travel_agent.tools.weather import OpenMeteoWeatherProvider, WeatherQuery


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="天气工具真实冒烟")
    parser.add_argument("city")
    parser.add_argument("start_date", help="YYYY-MM-DD")
    parser.add_argument("end_date", help="YYYY-MM-DD")
    args = parser.parse_args(argv)

    query = WeatherQuery(
        city=args.city,
        start_date=date.fromisoformat(args.start_date),
        end_date=date.fromisoformat(args.end_date),
    )
    provider = OpenMeteoWeatherProvider()
    try:
        result = provider.fetch(query)
    finally:
        provider.close()

    print(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
