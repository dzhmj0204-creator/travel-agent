from __future__ import annotations

import pytest
from pydantic import ValidationError

from travel_agent.domain.common import GeoPoint
from travel_agent.tools.route import (
    HaversineRouteProvider,
    RouteEstimate,
    RouteQuery,
    StaticRouteProvider,
)
from travel_agent.domain.tools import ToolResult


BEIJING = GeoPoint(longitude=116.4074, latitude=39.9042)
SHANGHAI = GeoPoint(longitude=121.4737, latitude=31.2304)


def _query(
    mode: str = "walk",
    origin: GeoPoint = BEIJING,
    destination: GeoPoint = SHANGHAI,
) -> RouteQuery:
    return RouteQuery(origin=origin, destination=destination, mode=mode)


def test_beijing_to_shanghai_distance_uses_road_factor() -> None:
    provider = HaversineRouteProvider()
    result = provider.estimate(_query("walk"))

    assert result.ok is True
    assert result.source == "estimate"
    estimate = RouteEstimate.model_validate(result.data)
    assert 1300 <= estimate.distance_km <= 1350
    assert estimate.mode == "walk"
    assert estimate.minutes > 0


def test_walk_is_slower_than_drive() -> None:
    provider = HaversineRouteProvider()
    walk = provider.estimate(_query("walk"))
    drive = provider.estimate(_query("drive"))

    assert walk.ok is True
    assert drive.ok is True
    walk_estimate = RouteEstimate.model_validate(walk.data)
    drive_estimate = RouteEstimate.model_validate(drive.data)
    assert walk_estimate.distance_km == drive_estimate.distance_km
    assert walk_estimate.minutes > drive_estimate.minutes


def test_zero_distance_returns_zero_minutes() -> None:
    provider = HaversineRouteProvider()
    result = provider.estimate(_query("walk", BEIJING, BEIJING))

    assert result.ok is True
    estimate = RouteEstimate.model_validate(result.data)
    assert estimate.distance_km == 0
    assert estimate.minutes == 0


def test_invalid_mode_is_rejected() -> None:
    with pytest.raises(ValidationError):
        RouteQuery(
            origin=BEIJING,
            destination=SHANGHAI,
            mode="flight",
        )


def test_static_route_provider_returns_fixed_result() -> None:
    fixed = ToolResult.success(
        tool="route",
        data=RouteEstimate(
            distance_km=1.0,
            minutes=13,
            mode="walk",
            source="static",
        ).model_dump(mode="json"),
        source="static",
    )
    provider = StaticRouteProvider(fixed)
    result = provider.estimate(_query())

    assert result is fixed
    assert len(provider.calls) == 1
