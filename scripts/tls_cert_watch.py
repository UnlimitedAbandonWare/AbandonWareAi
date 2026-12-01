"""Read-only TLS inspection; optional observation file is never Caddy storage.

Exit 0 OK, 1 WARN, 2 FAIL, 3 observation unavailable. No issuance or reload.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import ssl
import tempfile
from datetime import datetime, timezone

UTC = timezone.utc
DAY = 86400


def utc_text(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def utc_parse(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def decode_der(der):
    # CPython's OpenSSL decoder reads only this temporary PUBLIC certificate.
    with tempfile.TemporaryDirectory(prefix="awx-public-cert-") as folder:
        public_cert = Path(folder) / "leaf.crt"
        public_cert.write_text(ssl.DER_cert_to_PEM_cert(der), encoding="ascii")
        decoded = ssl._ssl._test_decode_cert(str(public_cert))
    issuer = ", ".join(f"{k}={v}" for group in decoded["issuer"] for k, v in group)
    return {
        "fingerprintSha256": hashlib.sha256(der).hexdigest(), "issuer": issuer,
        "validFromUtc": utc_text(datetime.fromtimestamp(ssl.cert_time_to_seconds(decoded["notBefore"]), UTC)),
        "expiresAtUtc": utc_text(datetime.fromtimestamp(ssl.cert_time_to_seconds(decoded["notAfter"]), UTC)),
    }


def inspect_tls(domain, port, connect_host, timeout):
    # Metadata must still be readable for an EXPIRED certificate. Trust is
    # checked separately and never inferred from this inspection handshake.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    address = (connect_host or domain, port)
    with socket.create_connection(address, timeout=timeout) as connection:
        with context.wrap_socket(connection, server_hostname=domain) as stream:
            result = decode_der(stream.getpeercert(binary_form=True))
    try:
        with socket.create_connection(address, timeout=timeout) as connection:
            with ssl.create_default_context().wrap_socket(connection, server_hostname=domain):
                pass
        result["trustVerified"] = True
    except ssl.SSLCertVerificationError:
        result["trustVerified"] = False
    return result


def evaluate(certificate, now, automatic=True, previous=None, renewal_days=30):
    expiry = utc_parse(certificate["expiresAtUtc"])
    issued = utc_parse(certificate["validFromUtc"])
    remaining = (expiry - now).total_seconds() / DAY
    due = expiry.timestamp() - renewal_days * DAY
    same = bool(previous and previous.get("fingerprintSha256") == certificate["fingerprintSha256"])
    # A certificate change is observed only when the fingerprint changes.
    # notBefore is an issuance timestamp, not proof of a renewal event.
    renewal_observed = previous.get("lastRenewalObservedAtUtc") if same else None
    if previous and not same:
        renewal_observed = utc_text(now)
    first_seen = previous.get("firstSeenUtc", utc_text(now)) if same else utc_text(now)
    stuck = (automatic and same and remaining < renewal_days and
             now.timestamp() >= max(due, utc_parse(first_seen).timestamp()) + DAY)
    renewal = "NOT_AUTOMATED" if not automatic else (
        "STUCK" if stuck else "DUE_UNCONFIRMED" if remaining < renewal_days else "NOT_DUE")
    level, reason, code = "OK", "CERTIFICATE_HEALTHY", 0
    if remaining < 21:
        level, reason, code = "WARN", "CERTIFICATE_EXPIRING", 1
    if automatic and remaining < renewal_days and code == 0:
        level, reason, code = "WARN", "RENEWAL_DUE_UNCONFIRMED", 1
    if stuck:
        level, reason, code = "WARN", "RENEWAL_STUCK", 1
    if remaining < 7:
        level, reason, code = "FAIL", "CERTIFICATE_CRITICAL", 2
    if remaining <= 0:
        level, reason, code = "FAIL", "CERTIFICATE_EXPIRED", 2
    if issued > now:
        level, reason, code = "FAIL", "CERTIFICATE_NOT_YET_VALID", 2
    if certificate.get("trustVerified") is False and code < 2:
        level, reason, code = "FAIL", "TLS_CERTIFICATE_UNTRUSTED", 2
    return dict(certificate, checkedAtUtc=utc_text(now), remainingDays=math.floor(remaining),
                remainingDaysExact=round(remaining, 4), automaticRenewal=automatic,
                renewalStatus=renewal, renewalDueAtUtc=utc_text(datetime.fromtimestamp(due, UTC)),
                renewalPolicy="fixed-days-operational-heuristic; Caddy lifetime/ARI may differ",
                lastRenewalObservedAtUtc=renewal_observed, firstSeenUtc=first_seen,
                level=level, reasonCode=reason, exitCode=code)


def read_observation(path, domain, port):
    if not path or not path.exists():
        return None
    previous = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(previous, dict) or previous.get("domain") != domain or previous.get("port") != port:
        raise ValueError("observation_identity_mismatch")
    # Invalid history must not silently become a healthy fresh baseline.
    if not isinstance(previous.get("fingerprintSha256"), str) or not previous["fingerprintSha256"]:
        raise ValueError("observation_fingerprint_missing")
    if not isinstance(previous.get("firstSeenUtc"), str):
        raise ValueError("observation_time_invalid")
    utc_parse(previous["firstSeenUtc"])
    renewal = previous.get("lastRenewalObservedAtUtc")
    if renewal is not None:
        if not isinstance(renewal, str):
            raise ValueError("observation_renewal_time_invalid")
        utc_parse(renewal)
    return previous


def write_observation(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Unique temporary file avoids clobbering another watcher's in-flight write.
    handle, staging = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=True)
        os.replace(staging, path)
    finally:
        if os.path.exists(staging):
            os.unlink(staging)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--domain", default="abandonwareai.kro.kr")
    parser.add_argument("--port", type=int, default=443)
    parser.add_argument("--connect-host", help="Loopback inspection with domain SNI")
    parser.add_argument("--mode", choices=("auto", "manual"), default="auto")
    parser.add_argument("--timeout", type=float, default=3)
    parser.add_argument("--renewal-days", type=float, default=30)
    parser.add_argument("--state-file", type=Path, help="Optional JSON outside certificate storage")
    parser.add_argument("--read-only", action="store_true", help="Read history without updating it")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if not 1 <= args.port <= 65535 or not 0 < args.timeout <= 30 or not 0 < args.renewal_days <= 365:
            raise ValueError("invalid_limits")
        if args.state_file and (args.state_file.suffix.lower() != ".json" or
                              "caddy" in [part.lower() for part in args.state_file.resolve().parts]):
            raise ValueError("state_must_be_json_outside_caddy_storage")
        previous = read_observation(args.state_file, args.domain, args.port)
        certificate = inspect_tls(args.domain, args.port, args.connect_host, args.timeout)
        result = evaluate(certificate, datetime.now(UTC), args.mode == "auto", previous, args.renewal_days)
        result.update(domain=args.domain, port=args.port)
        if args.state_file and not args.read_only:
            write_observation(args.state_file, result)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result = {"domain": args.domain, "port": args.port, "level": "UNKNOWN",
                  "reasonCode": "TLS_OBSERVATION_UNAVAILABLE", "errorType": type(exc).__name__, "exitCode": 3}
    if args.json:
        print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    else:
        print("[TLS] " + " ".join(f"{key}={result.get(key, 'unknown')}" for key in
              ("level", "issuer", "expiresAtUtc", "remainingDays", "automaticRenewal", "lastRenewalObservedAtUtc", "reasonCode")))
    return result["exitCode"]


if __name__ == "__main__":
    raise SystemExit(main())
