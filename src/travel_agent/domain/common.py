from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class GeoPoint(BaseModel):
    """WGS84 经纬度坐标，范围非法时直接拒绝。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    longitude: float = Field(ge=-180, le=180, description="经度")
    latitude: float = Field(ge=-90, le=90, description="纬度")
