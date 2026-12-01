from __future__ import annotations

from travel_agent.services.auth import (
    LoginThrottle,
    hash_password,
    is_valid_password_hash,
    safe_next_path,
    verify_password,
)


def test_password_hash_roundtrip_and_salt_uniqueness() -> None:
    first = hash_password("correct horse battery")
    second = hash_password("correct horse battery")
    assert first.startswith("scrypt$")
    assert first != second
    assert verify_password("correct horse battery", first)
    assert not verify_password("wrong password", first)


def test_password_hash_rejects_short_and_malformed_input() -> None:
    try:
        hash_password("short")
    except ValueError as exc:
        assert "8" in str(exc)
    else:
        raise AssertionError("short password should fail")

    assert not verify_password("anything", "")
    assert not verify_password("anything", "pbkdf2$1$2$3$4$5")
    assert not verify_password("anything", "scrypt$x$8$1$abc$def")
    assert not verify_password("anything", "scrypt$16384$8$1$$")


def test_hash_structure_validation() -> None:
    assert is_valid_password_hash(hash_password("correct horse battery"))
    assert not is_valid_password_hash("")
    assert not is_valid_password_hash("not-a-hash")
    assert not is_valid_password_hash("scrypt$1$8$1$c2FsdA$aGFzaA")


def test_safe_next_path_blocks_offsite_redirects() -> None:
    assert safe_next_path("/trip/abc") == "/trip/abc"
    assert safe_next_path("//evil.example") == "/"
    assert safe_next_path("/\\evil.example") == "/"
    assert safe_next_path("/trip\r\nLocation: //evil") == "/"
    assert safe_next_path("https://evil.example") == "/"
    assert safe_next_path("trip/abc") == "/"
    assert safe_next_path(None) == "/"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_login_throttle_locks_resets_and_expires() -> None:
    clock = FakeClock()
    throttle = LoginThrottle(
        max_failures=2,
        window_seconds=60,
        lock_seconds=30,
        clock=clock,
    )
    assert throttle.retry_after("ip:user") == 0
    assert throttle.record_failure("ip:user") == 0
    assert throttle.record_failure("ip:user") == 30
    assert throttle.retry_after("ip:user") == 30

    clock.now += 31
    assert throttle.retry_after("ip:user") == 0
    assert throttle.record_failure("ip:user") == 0

    throttle.reset("ip:user")
    assert throttle.record_failure("ip:user") == 0
    assert throttle.record_failure("ip:user") == 30


def test_login_throttle_prunes_old_failures() -> None:
    clock = FakeClock()
    throttle = LoginThrottle(
        max_failures=2,
        window_seconds=10,
        lock_seconds=30,
        clock=clock,
    )
    throttle.record_failure("key")
    clock.now += 11
    assert throttle.record_failure("key") == 0
    assert throttle.record_failure("key") == 30
