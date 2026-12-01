from __future__ import annotations

from travel_agent.tools.curated_poi import CuratedPoiProvider
from travel_agent.tools.poi import PoiQuery


def test_known_city_returns_real_coordinates() -> None:
    provider = CuratedPoiProvider()

    result = provider.fetch(PoiQuery(city="杭州", limit=5))

    assert result.ok
    assert result.source == "curated-static"
    assert len(result.data) == 5
    assert result.data[0]["name"] == "西湖"
    assert result.data[0]["location"]["longitude"] == 120.1485


def test_city_suffix_is_normalized_and_limit_respected() -> None:
    provider = CuratedPoiProvider()

    result = provider.fetch(PoiQuery(city="杭州市", limit=2))

    assert result.ok
    assert len(result.data) == 2


def test_unknown_city_returns_empty_result() -> None:
    provider = CuratedPoiProvider()

    result = provider.fetch(PoiQuery(city="拉萨", limit=5))

    assert not result.ok
    assert result.error_code == "empty_result"
    assert "拉萨" in result.message


def test_keywords_filter_candidates() -> None:
    provider = CuratedPoiProvider()

    result = provider.fetch(PoiQuery(city="杭州", keywords=["博物馆"], limit=5))

    assert result.ok
    assert [item["name"] for item in result.data] == ["浙江省博物馆"]
