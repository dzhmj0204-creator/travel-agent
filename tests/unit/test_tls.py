from __future__ import annotations

import datetime as dt

from travel_agent.services.tls import (
    certificate_validity,
    ensure_self_signed_certificate,
)


def test_self_signed_certificate_is_reused_and_can_be_forced(tmp_path) -> None:
    cert = tmp_path / "certs" / "localhost.pem"
    key = tmp_path / "certs" / "localhost-key.pem"

    assert ensure_self_signed_certificate(cert, key) is True
    assert cert.exists()
    assert key.exists()
    assert "BEGIN CERTIFICATE" in cert.read_text(encoding="ascii")
    assert "BEGIN PRIVATE KEY" in key.read_text(encoding="ascii")

    assert ensure_self_signed_certificate(cert, key) is False
    assert ensure_self_signed_certificate(cert, key, force=True) is True


def test_self_signed_certificate_has_localhost_sans(tmp_path) -> None:
    from cryptography import x509

    cert = tmp_path / "localhost.pem"
    key = tmp_path / "localhost-key.pem"
    ensure_self_signed_certificate(cert, key)

    parsed = x509.load_pem_x509_certificate(cert.read_bytes())
    san = parsed.extensions.get_extension_for_class(
        x509.SubjectAlternativeName
    ).value
    names = {str(entry.value) for entry in san}
    assert "localhost" in names
    assert "127.0.0.1" in names

    not_before, not_after = certificate_validity(cert)
    assert not_after > not_before
    assert not_after > dt.datetime.now(dt.UTC)
