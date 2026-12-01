from __future__ import annotations

from travel_agent.config import Settings
from travel_agent.persistence.repository import SqlTripStore
from travel_agent.services.store import InMemoryTripStore, TripStore


def create_trip_store(settings: Settings) -> TripStore:
    """有 DATABASE_URL 时使用 SQL 仓储，否则退回进程内存储。"""

    database_url = settings.database_url.strip()
    if database_url:
        return SqlTripStore(database_url)
    return InMemoryTripStore()
