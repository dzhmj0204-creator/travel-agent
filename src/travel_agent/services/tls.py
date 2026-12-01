from __future__ import annotations

import datetime as dt
import ipaddress
import os
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


def _build_certificate(
    *,
    common_name: str,
    hostnames: tuple[str, ...],
    valid_days: int,
) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Travel Agent Local"),
        ]
    )
    now = dt.datetime.now(dt.UTC)
    dns_names: list[x509.GeneralName] = []
    ip_names: list[x509.GeneralName] = []
    for name in hostnames:
        try:
            ip_names.append(x509.IPAddress(ipaddress.ip_address(name)))
        except ValueError:
            dns_names.append(x509.DNSName(name))
    san = x509.SubjectAlternativeName([*dns_names, *ip_names])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=valid_days))
        .add_extension(san, critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_encipherment=True,
                key_cert_sign=True,
                crl_sign=True,
                content_commitment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    return key, cert


def certificate_validity(path: Path) -> tuple[dt.datetime, dt.datetime]:
    cert = x509.load_pem_x509_certificate(path.read_bytes())
    return cert.not_valid_before_utc, cert.not_valid_after_utc


def ensure_self_signed_certificate(
    cert_path: Path,
    key_path: Path,
    *,
    common_name: str = "localhost",
    hostnames: tuple[str, ...] = ("localhost", "127.0.0.1", "::1"),
    valid_days: int = 825,
    force: bool = False,
) -> bool:
    """Create a local trusted-by-exception certificate; return True if written."""

    if not force and cert_path.exists() and key_path.exists():
        try:
            _, not_after = certificate_validity(cert_path)
        except Exception:  # noqa: BLE001 - 损坏的证书应当重建
            pass
        else:
            if not_after > dt.datetime.now(dt.UTC) + dt.timedelta(days=30):
                return False

    cert_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key, cert = _build_certificate(
        common_name=common_name,
        hostnames=hostnames,
        valid_days=valid_days,
    )
    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return True
