from __future__ import annotations

from travel_agent.services.events import EventChannel


def test_channel_replays_buffered_events_and_tracks_subscribers() -> None:
    channel = EventChannel(buffer_size=10)
    channel.subscribe()
    first = channel.publish("node_start", {"node": "extract_request"})
    second = channel.publish("node_end", {"node": "extract_request"})

    pending, closed = channel.wait_after(0, 0.01)

    assert [event.id for event in pending] == [first.id, second.id]
    assert closed is False
    assert channel.subscriber_count == 1

    channel.unsubscribe()
    assert channel.subscriber_count == 0


def test_channel_closes_after_done_and_keeps_replay() -> None:
    channel = EventChannel()
    channel.publish("done", {"outcome": "planned"})
    channel.close()

    pending, closed = channel.wait_after(0, 0.01)

    assert closed is True
    assert len(pending) == 1
    assert pending[0].event == "done"


def test_channel_wait_returns_empty_on_timeout() -> None:
    channel = EventChannel()

    pending, closed = channel.wait_after(0, 0.01)

    assert pending == []
    assert closed is False
