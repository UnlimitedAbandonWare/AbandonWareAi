#!/usr/bin/env python3
"""tech_radar_probe.py — isolated upstream library and web-platform radar.

Reads configs/tech-radar-watchlist.json and probes upstream Maven Central, npm,
and MDN browser-compat-data sources.  The probe is deliberately conservative:

* every HTTP endpoint is called at most once (no retry loop, especially 401/403/429);
* upstream/auth/network failures are captured in the report and do not crash the scan;
* Maven upgrade experiments are admitted only when their base jar classes target
  Java 17 or lower (class-file major version <= 61);
* LangChain4j stays on the 1.0.1 line, including the documented embeddings beta line;
* generated experiments are metadata-only files under var/tech-radar/ and never patch
  production source or rename existing configuration properties.

`--dry-run` validates configuration and local invariants without network or writes.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

SCHEMA = "awx.tech-radar.v1"
WATCHLIST_SCHEMA = "awx.tech-radar-watchlist.v1"
CANDIDATE_SCHEMA = "awx.tech-radar-candidate.v1"
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "configs" / "tech-radar-watchlist.json"
DEFAULT_OUT_DIR = ROOT / "var" / "tech-radar"
MAVEN_CENTRAL = "https://repo1.maven.org/maven2"
NPM_REGISTRY = "https://registry.npmjs.org"
BCD_BASE = "https://raw.githubusercontent.com/mdn/browser-compat-data/main/"
OSV_QUERY = "https://api.osv.dev/v1/query"
USER_AGENT = "awx-tech-radar-probe/1.0"
ACCESS_LIMITED_STATUSES = {401, 403, 429}
JAVA_17_MAJOR = 61
LANGCHAIN_GROUP = "dev.langchain4j"
LANGCHAIN_PIN = "1.0.1"
MAX_JAR_BYTES = 30 * 1024 * 1024
MAX_METADATA_BYTES = 2 * 1024 * 1024
MAX_OSV_BYTES = 4 * 1024 * 1024

GRADLE_LEXEME = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.DOTALL)
BUILD_COORDINATE = re.compile(r'"([\w.-]+):([\w.-]+)(?::([^"\s]+))?"')
LOCK_COORDINATE = re.compile(r"^([\w.-]+):([\w.-]+):([^=\s]+)=", re.MULTILINE)
PRERELEASE = re.compile(
    r"(?:^|[-_.])(?:snapshot|alpha|beta|rc|milestone|dev|pre|ea)(?:[-_.0-9]|$)|(?:^|[-_.])m\d+(?:$|[-_.])",
    re.IGNORECASE,
)


class ConfigError(ValueError):
    """The watchlist is structurally invalid."""


class ProbeNetworkError(OSError):
    """Network transport failed before an HTTP status was available."""


@dataclass
class HttpResponse:
    status: int
    body: bytes
    url: str
    truncated: bool = False

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self) -> dict[str, Any]:
        value = json.loads(self.text())
        if not isinstance(value, dict):
            raise ValueError("expected a JSON object")
        return value


class UrllibHttpClient:
    """Single-attempt stdlib HTTP client used by the live probe."""

    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout

    def request(self, method: str, url: str, body: bytes | None = None,
                headers: dict[str, str] | None = None, max_bytes: int | None = None) -> HttpResponse:
        request_headers = {"User-Agent": USER_AGENT, "Accept": "application/json, text/xml, */*"}
        if headers:
            request_headers.update(headers)
        req = urllib.request.Request(url, data=body, headers=request_headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:  # noqa: S310 - fixed public upstreams
                payload = response.read(max_bytes + 1) if max_bytes else response.read()
                status = getattr(response, "status", response.getcode())
                truncated = bool(max_bytes and len(payload) > max_bytes)
                return HttpResponse(status, payload[:max_bytes] if max_bytes else payload, url, truncated)
        except urllib.error.HTTPError as exc:
            payload = exc.read(max_bytes + 1) if max_bytes else exc.read()
            truncated = bool(max_bytes and len(payload) > max_bytes)
            return HttpResponse(exc.code, payload[:max_bytes] if max_bytes else payload, url, truncated)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ProbeNetworkError(f"{type(exc).__name__}: {exc}") from exc


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def scan_id_from_time(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "", value)[:20] or "scan"


def status_kind(status: int) -> str:
    if status in ACCESS_LIMITED_STATUSES:
        return "access_limited"
    if status == 404:
        return "not_found"
    if 200 <= status < 300:
        return "ok"
    return "http_error"


def is_prerelease(version: str) -> bool:
    return bool(PRERELEASE.search(version or ""))


def version_sort_key(version: str) -> tuple[int, ...]:
    """Return a conservative numeric key for semver-like Maven/npm versions."""
    base, separator, qualifier = (version or "").partition("-")
    if not separator:
        base, separator, qualifier = (version or "").partition("_")
    numeric = [int(part) for part in re.findall(r"\d+", base)[:8]]
    numeric += [0] * (8 - len(numeric))
    qualifier_numbers = [int(part) for part in re.findall(r"\d+", qualifier)[:3]]
    qualifier_numbers += [0] * (3 - len(qualifier_numbers))
    release_weight = 0 if is_prerelease(version) else 1
    return tuple(numeric + [release_weight] + qualifier_numbers)


def newer_than(candidate: str, current: str) -> bool:
    return version_sort_key(candidate) > version_sort_key(current)


def choose_candidate(versions: list[str], current: str, include_prereleases: bool = False) -> str | None:
    unique = list(dict.fromkeys(version for version in versions if version))
    candidates = [version for version in unique if newer_than(version, current)]
    if not include_prereleases:
        stable = [version for version in candidates if not is_prerelease(version)]
        if stable:
            candidates = stable
    if not candidates:
        return None
    return max(candidates, key=version_sort_key)


def parse_maven_metadata(text: str) -> dict[str, Any]:
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ValueError(f"maven metadata XML parse failed: {exc}") from exc
    versioning = root.find("versioning")
    if versioning is None:
        raise ValueError("maven metadata lacks versioning")
    versions = [node.text.strip() for node in versioning.findall("./versions/version")
                if node.text and node.text.strip()]
    return {
        "latest": (versioning.findtext("latest") or "").strip() or None,
        "release": (versioning.findtext("release") or "").strip() or None,
        "lastUpdated": (versioning.findtext("lastUpdated") or "").strip() or None,
        "versions": versions,
    }


def pom_java_requirements(pom_xml: str) -> list[int]:
    """Extract numeric Java requirements directly present in a POM."""
    try:
        root = ElementTree.fromstring(pom_xml)
    except ElementTree.ParseError:
        return []
    keys = {
        "maven.compiler.release", "maven.compiler.target", "maven.compiler.source",
        "java.version", "jdk.version", "release", "target", "source",
    }
    found: list[int] = []
    properties_name = ""
    in_properties = False
    for element in root.iter():
        name = element.tag.rsplit("}", 1)[-1]
        if name == "properties":
            in_properties = True
            continue
        if not in_properties:
            # Maven compiler configuration can also carry <release>/<source>/<target>.
            if name not in {"release", "source", "target"}:
                continue
        text = (element.text or "").strip()
        if not re.fullmatch(r"(?:1\.)?\d+", text):
            continue
        value = int(text.split(".")[-1])
        dotted = f"{properties_name}.{name}" if properties_name else name
        if name in keys or dotted in keys or name in {"release", "source", "target"}:
            found.append(value)
    return found


def scan_class_major_versions(jar_bytes: bytes, max_entries: int = 5000) -> dict[str, Any]:
    """Scan base jar classes and return the maximum class-file major version.

    META-INF/versions/* entries are intentionally ignored: multi-release jars can
    carry optional newer-version implementations while their Java base remains
    compatible with Java 17.
    """
    majors: list[int] = []
    scanned = 0
    truncated = False
    try:
        archive = zipfile.ZipFile(io.BytesIO(jar_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError("candidate artifact is not a readable jar/zip") from exc
    with archive:
        for info in archive.infolist():
            if scanned >= max_entries:
                truncated = True
                break
            name = info.filename
            upper = name.upper()
            if not name.endswith(".class") or upper.startswith("META-INF/VERSIONS/"):
                continue
            scanned += 1
            try:
                with archive.open(info) as class_file:
                    header = class_file.read(8)
            except (KeyError, RuntimeError, zipfile.BadZipFile):
                continue
            if len(header) >= 8 and header[:4] == b"\xca\xfe\xba\xbe":
                majors.append(int.from_bytes(header[6:8], "big"))
    return {
        "maxClassMajor": max(majors) if majors else None,
        "classesScanned": scanned,
        "scanTruncated": truncated,
    }


def maven_urls(group: str, artifact: str, version: str | None = None) -> dict[str, str]:
    base = f"{MAVEN_CENTRAL}/{group.replace('.', '/')}/{artifact}"
    urls = {"metadata": f"{base}/maven-metadata.xml"}
    if version:
        urls["pom"] = f"{base}/{version}/{artifact}-{version}.pom"
        urls["jar"] = f"{base}/{version}/{artifact}-{version}.jar"
    return urls


def normalize_osv_vulnerability(vulnerability: dict[str, Any]) -> dict[str, Any]:
    fixed: list[str] = []
    for affected in vulnerability.get("affected", []) or []:
        for version_range in affected.get("ranges", []) or []:
            for event in version_range.get("events", []) or []:
                if "fixed" in event:
                    fixed.append(str(event["fixed"]))
    severities: list[str] = []
    for severity in vulnerability.get("severity", []) or []:
        if isinstance(severity, dict) and severity.get("score"):
            severities.append(str(severity["score"]))
    database_specific = vulnerability.get("database_specific") or {}
    if database_specific.get("severity"):
        severities.append(str(database_specific["severity"]))
    return {
        "id": vulnerability.get("id"),
        "aliases": vulnerability.get("aliases", []) or [],
        "summary": vulnerability.get("summary") or "",
        "modified": vulnerability.get("modified"),
        "fixedVersions": sorted(set(fixed)),
        "severities": sorted(set(severities)),
    }


def query_osv(client: Any, ecosystem: str, package_name: str, version: str) -> dict[str, Any]:
    payload = json.dumps({
        "package": {"name": package_name, "ecosystem": ecosystem},
        "version": version,
    }, separators=(",", ":")).encode("utf-8")
    try:
        response = client.request(
            "POST", OSV_QUERY, body=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            max_bytes=MAX_OSV_BYTES,
        )
    except ProbeNetworkError as exc:
        return {"status": "error", "error": str(exc), "vulnerabilities": []}
    kind = status_kind(response.status)
    if response.status != 200:
        return {"status": kind, "httpStatus": response.status, "vulnerabilities": []}
    try:
        body = response.json()
    except (ValueError, TypeError) as exc:
        return {"status": "error", "error": f"OSV JSON parse failed: {exc}", "vulnerabilities": []}
    vulnerabilities = [normalize_osv_vulnerability(item)
                       for item in body.get("vulns", []) or [] if isinstance(item, dict)]
    return {"status": "ok", "vulnerabilities": vulnerabilities}


def java_requirement_status(requirements: list[int], maximum: int) -> str | None:
    if not requirements:
        return None
    highest = max(requirements)
    if highest > maximum:
        return f"POM requires Java {highest}"
    return None


def check_maven_java_guard(client: Any, entry: dict[str, Any], candidate: str,
                           maximum_major: int) -> dict[str, Any]:
    urls = maven_urls(entry["group"], entry["artifact"], candidate)
    guard: dict[str, Any] = {
        "status": "unknown", "maximumAllowedMajor": maximum_major,
        "artifact": f"{entry['group']}:{entry['artifact']}:{candidate}",
    }
    try:
        jar_response = client.request("GET", urls["jar"], max_bytes=MAX_JAR_BYTES)
    except ProbeNetworkError as exc:
        guard.update({"reason": f"jar fetch failed: {exc}", "url": urls["jar"]})
        return guard
    guard["jarHttpStatus"] = jar_response.status
    if jar_response.status in ACCESS_LIMITED_STATUSES:
        guard.update({"reason": f"HTTP {jar_response.status} while reading jar", "accessLimited": True,
                      "url": urls["jar"]})
        return guard
    if jar_response.status == 200 and not jar_response.truncated:
        try:
            scan = scan_class_major_versions(jar_response.body)
        except ValueError as exc:
            guard.update({"reason": str(exc), "url": urls["jar"]})
            return guard
        guard.update(scan)
        if scan["maxClassMajor"] is None:
            guard.update({"reason": "jar contains no base class files", "url": urls["jar"]})
            return guard
        if scan["maxClassMajor"] > maximum_major:
            guard.update({
                "status": "blocked",
                "reason": f"class major {scan['maxClassMajor']} exceeds Java 17 major {maximum_major}",
                "url": urls["jar"],
            })
            return guard
        guard.update({"status": "pass", "reason": "base jar classes are Java 17 compatible",
                      "url": urls["jar"]})
        return guard
    if jar_response.status == 200 and jar_response.truncated:
        guard.update({"reason": "jar exceeded probe byte cap", "url": urls["jar"]})
        return guard
    if jar_response.status != 404:
        guard.update({"reason": f"jar HTTP {jar_response.status}", "url": urls["jar"]})
        return guard

    # Some Maven artifacts are POM-only.  This is a distinct single probe, not a retry.
    try:
        pom_response = client.request("GET", urls["pom"], max_bytes=MAX_METADATA_BYTES)
    except ProbeNetworkError as exc:
        guard.update({"reason": f"pom fetch failed after jar 404: {exc}", "url": urls["pom"]})
        return guard
    guard["pomHttpStatus"] = pom_response.status
    if pom_response.status in ACCESS_LIMITED_STATUSES:
        guard.update({"reason": f"HTTP {pom_response.status} while reading POM", "accessLimited": True,
                      "url": urls["pom"]})
        return guard
    if pom_response.status != 200:
        guard.update({"reason": f"jar 404 and POM HTTP {pom_response.status}", "url": urls["pom"]})
        return guard
    requirements = pom_java_requirements(pom_response.text())
    guard["pomJavaRequirements"] = requirements
    violation = java_requirement_status(requirements, 17)
    if violation:
        guard.update({"status": "blocked", "reason": violation, "url": urls["pom"]})
    else:
        guard.update({"status": "pass", "reason": "POM-only artifact has no Java requirement above 17",
                      "url": urls["pom"]})
    return guard


def base_entry_result(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": entry["id"],
        "ecosystem": entry["ecosystem"],
        "currentVersion": entry.get("currentVersion"),
        "probeStatus": "ok",
        "latestUpstreamVersion": None,
        "candidateVersion": None,
        "vulnerabilities": [],
        "deprecations": [],
        "findings": [],
        "errors": [],
    }


def merge_osv(result: dict[str, Any], osv: dict[str, Any]) -> None:
    result["vulnerabilityProbeStatus"] = osv["status"]
    if osv.get("httpStatus"):
        result["vulnerabilityProbeHttpStatus"] = osv["httpStatus"]
    result["vulnerabilities"] = osv.get("vulnerabilities", [])
    if result["vulnerabilities"]:
        result["findings"].append({"type": "cve", "count": len(result["vulnerabilities"])})
    if osv["status"] != "ok":
        detail = osv.get("error") or f"OSV HTTP {osv.get('httpStatus', 'unknown')}"
        result["errors"].append({"source": "osv", "kind": osv["status"], "detail": detail})


def finish_probe_status(result: dict[str, Any]) -> dict[str, Any]:
    kinds = {error.get("kind") for error in result["errors"]}
    if "access_limited" in kinds:
        result["probeStatus"] = "access_limited"
    elif result["errors"]:
        result["probeStatus"] = "error"
    elif result["findings"]:
        result["probeStatus"] = "findings"
    else:
        result["probeStatus"] = "ok"
    return result


def scan_maven(entry: dict[str, Any], client: Any, invariants: dict[str, Any]) -> dict[str, Any]:
    result = base_entry_result(entry)
    result["package"] = f"{entry['group']}:{entry['artifact']}"
    metadata_url = maven_urls(entry["group"], entry["artifact"])["metadata"]
    result["upstreamUrl"] = metadata_url
    metadata_error = None
    try:
        response = client.request("GET", metadata_url, max_bytes=MAX_METADATA_BYTES)
    except ProbeNetworkError as exc:
        metadata_error = {"source": "maven-metadata", "kind": "network_error", "detail": str(exc)}
        response = None
    if response is not None:
        result["metadataHttpStatus"] = response.status
        if response.status == 200:
            try:
                metadata = parse_maven_metadata(response.text())
            except ValueError as exc:
                metadata_error = {"source": "maven-metadata", "kind": "parse_error", "detail": str(exc)}
            else:
                versions = metadata["versions"]
                fallback = [version for version in (metadata.get("release"), metadata.get("latest")) if version]
                candidate = choose_candidate(versions or fallback, entry["currentVersion"],
                                             bool(entry.get("includePrereleases")))
                result["latestUpstreamVersion"] = metadata.get("release") or metadata.get("latest") or (
                    versions[-1] if versions else None)
                result["versionsObserved"] = len(versions)
                result["currentVersionPresent upstream"] = entry["currentVersion"] in versions
                if candidate:
                    result["candidateVersion"] = candidate
                    result["findings"].append({"type": "upstream_release", "version": candidate})
                    maximum_major = int(invariants.get("java", {}).get("maximumMajorVersion", JAVA_17_MAJOR))
                    result["javaGuard"] = check_maven_java_guard(client, entry, candidate, maximum_major)
        else:
            metadata_error = {
                "source": "maven-metadata", "kind": status_kind(response.status),
                "detail": f"HTTP {response.status}",
            }
    if metadata_error:
        result["errors"].append(metadata_error)
    merge_osv(result, query_osv(client, "Maven", result["package"], entry["currentVersion"]))
    return finish_probe_status(result)


def scan_npm(entry: dict[str, Any], client: Any, invariants: dict[str, Any]) -> dict[str, Any]:
    del invariants  # npm artifacts have no Java bytecode; the global invariant is still reported.
    result = base_entry_result(entry)
    package = entry["package"]
    result["package"] = package
    url = f"{NPM_REGISTRY}/{urllib.parse.quote(package, safe='@')}"
    result["upstreamUrl"] = url
    try:
        response = client.request("GET", url, max_bytes=MAX_METADATA_BYTES)
    except ProbeNetworkError as exc:
        result["errors"].append({"source": "npm-registry", "kind": "network_error", "detail": str(exc)})
        merge_osv(result, query_osv(client, "npm", package, entry["currentVersion"]))
        return finish_probe_status(result)
    result["registryHttpStatus"] = response.status
    if response.status == 200:
        try:
            document = response.json()
            versions = document.get("versions", {}) or {}
            latest = ((document.get("dist-tags") or {}).get("latest"))
            result["latestUpstreamVersion"] = latest
            current_info = versions.get(entry["currentVersion"], {}) or {}
            latest_info = versions.get(latest, {}) or {} if latest else {}
            for label, version, info in (
                ("current", entry["currentVersion"], current_info),
                ("latest", latest, latest_info),
            ):
                deprecated = info.get("deprecated") if isinstance(info, dict) else None
                if deprecated:
                    result["deprecations"].append({
                        "version": version, "scope": label, "message": str(deprecated),
                    })
            if result["deprecations"]:
                result["findings"].append({"type": "deprecation", "count": len(result["deprecations"])})
            if latest and newer_than(latest, entry["currentVersion"]) and not latest_info.get("deprecated"):
                result["candidateVersion"] = latest
                result["findings"].append({"type": "upstream_release", "version": latest})
                result["javaGuard"] = {"status": "not_applicable", "reason": "npm package"}
        except (ValueError, TypeError, AttributeError) as exc:
            result["errors"].append({"source": "npm-registry", "kind": "parse_error", "detail": str(exc)})
    else:
        result["errors"].append({
            "source": "npm-registry", "kind": status_kind(response.status),
            "detail": f"HTTP {response.status}",
        })
    merge_osv(result, query_osv(client, "npm", package, entry["currentVersion"]))
    return finish_probe_status(result)


def lookup_bcd_compat(document: dict[str, Any], path: str) -> dict[str, Any]:
    node: Any = document
    for segment in path.split("."):
        if not isinstance(node, dict) or segment not in node:
            raise KeyError(f"BCD path missing at {segment}")
        node = node[segment]
    if not isinstance(node, dict) or not isinstance(node.get("__compat"), dict):
        raise KeyError("BCD path does not contain __compat")
    return node["__compat"]


def bcd_status_name(status: dict[str, Any]) -> str:
    if status.get("deprecated"):
        return "deprecated"
    if status.get("standard_track"):
        return "standard_track"
    if status.get("experimental"):
        return "experimental"
    return "unclassified"


def scan_web_platform(entry: dict[str, Any], client: Any, invariants: dict[str, Any]) -> dict[str, Any]:
    del invariants  # web-platform features have no jar artifacts.
    result = base_entry_result(entry)
    result["feature"] = entry.get("feature")
    bcd_file = entry["bcdFile"]
    url = urllib.parse.urljoin(BCD_BASE, bcd_file)
    result["upstreamUrl"] = url
    try:
        response = client.request("GET", url, max_bytes=MAX_METADATA_BYTES)
    except ProbeNetworkError as exc:
        result["errors"].append({"source": "browser-compat-data", "kind": "network_error", "detail": str(exc)})
        return finish_probe_status(result)
    result["bcdHttpStatus"] = response.status
    if response.status != 200:
        result["errors"].append({
            "source": "browser-compat-data", "kind": status_kind(response.status),
            "detail": f"HTTP {response.status}",
        })
        return finish_probe_status(result)
    try:
        compat = lookup_bcd_compat(response.json(), entry["bcdPath"])
        status = compat.get("status", {}) or {}
        observed = bcd_status_name(status)
        result["platformStatus"] = observed
        result["platformStatusDetail"] = {
            "experimental": bool(status.get("experimental")),
            "standard_track": bool(status.get("standard_track")),
            "deprecated": bool(status.get("deprecated")),
        }
        support = compat.get("support", {}) or {}
        result["supportSummary"] = {
            browser: (support.get(browser, {}) or {}).get("version_added")
            if isinstance(support.get(browser), dict) else support.get(browser)
            for browser in ("chrome", "firefox", "safari", "edge")
            if browser in support
        }
        expected = entry.get("currentStatus")
        if observed == "deprecated":
            result["deprecations"].append({
                "feature": entry.get("feature"), "message": "MDN browser-compat-data marks this feature deprecated",
            })
            result["findings"].append({"type": "deprecation", "count": 1})
        elif expected and observed != expected:
            result["findings"].append({
                "type": "platform_status_change", "from": expected, "to": observed,
            })
    except (ValueError, TypeError, KeyError) as exc:
        result["errors"].append({"source": "browser-compat-data", "kind": "parse_error", "detail": str(exc)})
    return finish_probe_status(result)


def scan_entry(entry: dict[str, Any], client: Any, invariants: dict[str, Any]) -> dict[str, Any]:
    if entry["ecosystem"] == "maven":
        return scan_maven(entry, client, invariants)
    if entry["ecosystem"] == "npm":
        return scan_npm(entry, client, invariants)
    if entry["ecosystem"] == "web-platform":
        return scan_web_platform(entry, client, invariants)
    raise ConfigError(f"unsupported ecosystem {entry['ecosystem']}")


def validate_watchlist(config: dict[str, Any]) -> None:
    if not isinstance(config, dict):
        raise ConfigError("watchlist must be a JSON object")
    if config.get("schemaVersion") != WATCHLIST_SCHEMA:
        raise ConfigError(f"schemaVersion must be {WATCHLIST_SCHEMA}")
    entries = config.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ConfigError("entries must be a non-empty list")
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ConfigError(f"entries[{index}] must be an object")
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", entry_id):
            raise ConfigError(f"entries[{index}].id is missing or unsafe")
        if entry_id in seen:
            raise ConfigError(f"duplicate entry id {entry_id}")
        seen.add(entry_id)
        ecosystem = entry.get("ecosystem")
        if ecosystem not in {"maven", "npm", "web-platform"}:
            raise ConfigError(f"{entry_id}: unsupported ecosystem {ecosystem}")
        if ecosystem == "maven":
            for key in ("group", "artifact", "currentVersion"):
                if not entry.get(key):
                    raise ConfigError(f"{entry_id}: missing {key}")
        elif ecosystem == "npm":
            for key in ("package", "currentVersion"):
                if not entry.get(key):
                    raise ConfigError(f"{entry_id}: missing {key}")
        else:
            for key in ("feature", "bcdPath", "bcdFile"):
                if not entry.get(key):
                    raise ConfigError(f"{entry_id}: missing {key}")


def load_watchlist(path: Path) -> dict[str, Any]:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot load {path}: {exc}") from exc
    validate_watchlist(config)
    return config


def gradle_text(content: str) -> str:
    return GRADLE_LEXEME.sub(lambda match: match[0] if match[0].startswith('"') else " ", content)


def read_text_if_exists(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return ""


def yaml_property_paths(content: str) -> set[str]:
    paths: list[tuple[int, str]] = []
    values: set[str] = set()
    for line in content.splitlines():
        if line.strip() in ("---", "..."):
            paths.clear()
        match = re.match(r"^( *)([\w.-]+):(?:[ \t]+(.*)|$)", line)
        if not match:
            continue
        indent, key, raw = match.groups()
        while paths and paths[-1][0] >= len(indent):
            paths.pop()
        scalar = re.split(r"\s+#|^#", raw or "", maxsplit=1)[0].strip()
        if not scalar:
            paths.append((len(indent), key))
            continue
        values.add(".".join([part for _, part in paths] + [key]))
    return values


def scan_java17_invariant(root: Path) -> dict[str, Any]:
    path = root / "build.gradle.kts"
    build = gradle_text(read_text_if_exists(path))
    settings = {
        key: re.findall(rf'\b{key}\s*=\s*(?:JavaVersion\.VERSION_)?([\w]+)', build)
        for key in ("sourceCompatibility", "targetCompatibility")
    }
    settings["toolchain"] = [
        value.strip(' \t"') for value in re.findall(r"\bJavaLanguageVersion\.of\(([^)]*)\)", build)
    ] + re.findall(r"\bjvmToolchain\s*\(\s*([^)\s]+)\s*\)", build)
    violations: list[dict[str, str]] = []
    for key, values in settings.items():
        for value in values:
            if value != "17":
                violations.append({"code": "java_version", "detail": f"{key} is {value}, not 17"})
    if not (settings["sourceCompatibility"] or settings["toolchain"]):
        violations.append({"code": "java_version", "detail": "no explicit Java 17 sourceCompatibility/toolchain"})
    return {"status": "pass" if not violations else "fail", "settings": settings, "violations": violations}


def langchain_version_allowed(version: str | None, artifact: str, pin: str = LANGCHAIN_PIN,
                              embeddings_prefix: str = "langchain4j-embeddings") -> bool:
    if not version:
        return False
    if artifact.startswith(embeddings_prefix):
        return version == pin or version.startswith(pin + "-")
    return version == pin


def scan_langchain_invariant(root: Path, invariant_config: dict[str, Any]) -> dict[str, Any]:
    pin = invariant_config.get("pin", LANGCHAIN_PIN)
    embeddings_prefix = invariant_config.get("embeddingsArtifactPrefix", "langchain4j-embeddings")
    violations: list[dict[str, str]] = []
    observed: dict[str, list[str]] = {}
    for relative, pattern in (("build.gradle.kts", BUILD_COORDINATE), ("gradle.lockfile", LOCK_COORDINATE)):
        content = read_text_if_exists(root / relative)
        if not content:
            continue
        for group, artifact, version in pattern.findall(content):
            if group != LANGCHAIN_GROUP:
                continue
            version_value = version or None
            observed.setdefault(artifact, [])
            if version_value and version_value not in observed[artifact]:
                observed[artifact].append(version_value)
            if not langchain_version_allowed(version_value, artifact, pin, embeddings_prefix):
                violations.append({
                    "code": "langchain4j_pin", "path": relative,
                    "detail": f"{group}:{artifact}:{version_value or 'unversioned'} is outside {pin}",
                })
    if not observed:
        violations.append({"code": "langchain4j_pin", "detail": "no dev.langchain4j coordinates observed"})
    return {"status": "pass" if not violations else "fail", "pin": pin,
            "observed": {key: sorted(value) for key, value in sorted(observed.items())},
            "violations": violations}


def scan_property_name_invariant(root: Path) -> tuple[dict[str, Any], set[str]]:
    names: set[str] = set()
    per_file: dict[str, int] = {}
    for relative in ("main/resources/application.yml", "main/resources/application-meta-display.yml"):
        content = read_text_if_exists(root / relative)
        file_names = yaml_property_paths(content)
        per_file[relative] = len(file_names)
        names.update(file_names)
    required = {"server.shutdown", "spring.lifecycle.timeout-per-shutdown-phase"}
    missing = sorted(required - names)
    violations = [{"code": "property_name", "detail": f"required property {name} missing"}
                  for name in missing]
    report = {
        "status": "pass" if not violations else "fail",
        "propertyCount": len(names),
        "perFile": per_file,
        "requiredMissing": missing,
        "violations": violations,
    }
    return report, names


def assess_project_invariants(root: Path, config_invariants: dict[str, Any]) -> tuple[dict[str, Any], set[str]]:
    java = scan_java17_invariant(root)
    langchain = scan_langchain_invariant(root, config_invariants.get("langchain4j", {}))
    properties, property_names = scan_property_name_invariant(root)
    violations = java["violations"] + langchain["violations"] + properties["violations"]
    return {
        "status": "pass" if not violations else "fail",
        "java17": java,
        "langchain4j": langchain,
        "existingPropertyNames": properties,
    }, property_names


def property_patch_violations(patch: str, property_names: set[str]) -> list[dict[str, str]]:
    """Conservatively reject experiment text that mutates existing config property names."""
    if not patch:
        return []
    protected = set(property_names)
    leaves = {name.rsplit(".", 1)[-1] for name in protected if name.startswith(("spring.", "server."))}
    violations: dict[str, dict[str, str]] = {}
    for line_number, line in enumerate(patch.splitlines(), start=1):
        if not line.startswith(("+", "-")) or line.startswith(("+++", "---")):
            continue
        body = line[1:]
        for name in protected:
            if re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w.-])", body):
                key = f"full:{line_number}:{name}"
                violations[key] = {
                    "code": "property_name_mutation", "line": str(line_number),
                    "detail": f"experiment diff mentions existing property {name}",
                }
        leaf_match = re.search(r"^\s*([A-Za-z0-9_-]+)\s*[:=]", body)
        if leaf_match and leaf_match.group(1) in leaves:
            key = f"leaf:{line_number}:{leaf_match.group(1)}"
            violations[key] = {
                "code": "property_name_mutation", "line": str(line_number),
                "detail": f"experiment diff mutates protected property leaf {leaf_match.group(1)}",
            }
    return list(violations.values())


def build_proposed_patch(entry: dict[str, Any], candidate: str) -> str:
    template = entry.get("replacementTemplate")
    target = entry.get("experimentTarget")
    current = entry.get("currentVersion")
    if not template or not target or not current:
        return ""
    try:
        old_line = template.format(version=current)
        new_line = template.format(version=candidate)
    except (KeyError, ValueError):
        return ""
    if old_line == new_line:
        return ""
    return "\n".join([
        f"--- a/{target}",
        f"+++ b/{target}",
        "@@ -1,1 +1,1 @@",
        f"-{old_line}",
        f"+{new_line}",
        "",
    ])


def candidate_admission(entry_result: dict[str, Any], entry: dict[str, Any], patch: str,
                        property_names: set[str], invariant_config: dict[str, Any]) -> dict[str, Any]:
    violations: list[dict[str, str]] = []
    candidate = entry_result.get("candidateVersion")
    if not candidate:
        return {"eligible": False, "violations": [], "reason": "no upstream candidate"}
    if not patch:
        violations.append({"code": "missing_experiment_template",
                           "detail": "entry lacks replacementTemplate/experimentTarget"})
    if entry["ecosystem"] == "maven":
        guard = entry_result.get("javaGuard") or {}
        if guard.get("status") == "blocked":
            violations.append({"code": "java17_class_version",
                               "detail": guard.get("reason", "candidate exceeds Java 17")})
        elif guard.get("status") != "pass":
            violations.append({"code": "java17_unverified",
                               "detail": guard.get("reason", "candidate Java level was not proven")})
        if entry.get("group") == LANGCHAIN_GROUP:
            langchain = invariant_config.get("langchain4j", {})
            pin = langchain.get("pin", LANGCHAIN_PIN)
            prefix = langchain.get("embeddingsArtifactPrefix", "langchain4j-embeddings")
            if not langchain_version_allowed(candidate, entry["artifact"], pin, prefix):
                violations.append({"code": "langchain4j_pin",
                                   "detail": f"candidate {candidate} violates pinned {pin} line"})
    violations.extend(property_patch_violations(patch, property_names))
    return {
        "eligible": not violations,
        "violations": violations,
        "reason": "eligible" if not violations else "blocked by invariant",
    }


def safe_filename(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip(".-")
    return cleaned[:120] or "item"


def write_experiment_candidates(results: list[dict[str, Any]], entries_by_id: dict[str, dict[str, Any]],
                                out_dir: Path, scan_id: str) -> dict[str, Any]:
    eligible = [result for result in results
                if (result.get("experimentCandidate") or {}).get("eligible")]
    suppressed = [result["id"] for result in results
                  if result.get("candidateVersion") and not (result.get("experimentCandidate") or {}).get("eligible")]
    if not eligible:
        return {"directory": None, "files": [], "generated": 0, "suppressed": suppressed}
    directory = out_dir / "candidates" / scan_id
    directory.mkdir(parents=True, exist_ok=True)
    files: list[dict[str, Any]] = []
    for result in eligible:
        entry = entries_by_id[result["id"]]
        candidate = result["candidateVersion"]
        patch = build_proposed_patch(entry, candidate)
        payload = {
            "schemaVersion": CANDIDATE_SCHEMA,
            "generatedAt": result.get("generatedAt"),
            "isolated": True,
            "applyAutomatically": False,
            "entry": {
                "id": entry["id"], "ecosystem": entry["ecosystem"],
                "currentVersion": entry.get("currentVersion"), "candidateVersion": candidate,
            },
            "reasons": result.get("findings", []),
            "vulnerabilities": result.get("vulnerabilities", []),
            "invariants": {
                "java17": result.get("javaGuard", {"status": "not_applicable"}),
                "langchain4jPin": "pass",
                "existingPropertyNames": "pass",
            },
            "experimentTarget": entry.get("experimentTarget"),
            "proposedPatch": patch,
            "operatorInstructions": [
                "Review upstream release and CVE evidence manually.",
                "Copy this isolated experiment into a disposable worktree only.",
                "Do not rename existing application property keys.",
            ],
        }
        filename = f"{safe_filename(entry['id'])}__{safe_filename(candidate)}.json"
        path = directory / filename
        encoded = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        path.write_text(encoded, encoding="utf-8")
        files.append({"path": path.as_posix(), "sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
                      "entry": entry["id"], "candidateVersion": candidate})
    index_payload = {"schemaVersion": "awx.tech-radar-candidate-index.v1", "scanId": scan_id,
                     "files": files, "suppressed": suppressed}
    index_text = json.dumps(index_payload, indent=2, ensure_ascii=False) + "\n"
    index_path = directory / "index.json"
    index_path.write_text(index_text, encoding="utf-8")
    return {"directory": directory.as_posix(), "files": files, "generated": len(files),
            "suppressed": suppressed, "index": index_path.as_posix()}


def dry_run_result(entry: dict[str, Any]) -> dict[str, Any]:
    result = base_entry_result(entry)
    result["probeStatus"] = "not_probed"
    result["dryRun"] = True
    if entry["ecosystem"] in {"maven", "npm"}:
        result["package"] = (f"{entry['group']}:{entry['artifact']}" if entry["ecosystem"] == "maven"
                             else entry["package"])
    else:
        result["feature"] = entry.get("feature")
    return result


def scan_watchlist(config: dict[str, Any], client: Any | None = None, root: Path = ROOT,
                   dry_run: bool = False, write_candidates: bool = True,
                   out_dir: Path | None = None) -> dict[str, Any]:
    validate_watchlist(config)
    generated_at = utc_now()
    scan_id = scan_id_from_time(generated_at)
    invariant_config = config.get("invariants", {}) or {}
    invariant_report, property_names = assess_project_invariants(root, invariant_config)
    entries_by_id = {entry["id"]: entry for entry in config["entries"]}
    if dry_run:
        results = [dry_run_result(entry) for entry in config["entries"]]
    else:
        actual_client = client or UrllibHttpClient()
        results = [scan_entry(entry, actual_client, invariant_config) for entry in config["entries"]]

    for result in results:
        result["generatedAt"] = generated_at
        entry = entries_by_id[result["id"]]
        if result.get("candidateVersion"):
            patch = build_proposed_patch(entry, result["candidateVersion"])
            admission = candidate_admission(result, entry, patch, property_names, invariant_config)
            admission["patchAvailable"] = bool(patch)
            result["experimentCandidate"] = admission

    output: dict[str, Any] = {"generated": 0, "files": [], "suppressed": []}
    if write_candidates and not dry_run and invariant_report["status"] == "pass":
        output = write_experiment_candidates(results, entries_by_id, out_dir or DEFAULT_OUT_DIR, scan_id)
        for file_info in output.get("files", []):
            result = next(item for item in results if item["id"] == file_info["entry"])
            result["experimentCandidate"]["path"] = file_info["path"]
            result["experimentCandidate"]["sha256"] = file_info["sha256"]
    elif write_candidates and not dry_run:
        for result in results:
            if result.get("candidateVersion") and result.get("experimentCandidate", {}).get("eligible"):
                result["experimentCandidate"]["eligible"] = False
                result["experimentCandidate"]["violations"].append({
                    "code": "project_invariant", "detail": "project invariant gate failed; experiment suppressed",
                })

    releases = sum(1 for result in results if result.get("candidateVersion"))
    vulnerabilities = sum(len(result.get("vulnerabilities", [])) for result in results)
    deprecations = sum(len(result.get("deprecations", [])) for result in results)
    access_limited = sum(1 for result in results if result.get("probeStatus") == "access_limited")
    errored = sum(1 for result in results if result.get("probeStatus") == "error")
    report = {
        "schemaVersion": SCHEMA,
        "generatedAt": generated_at,
        "scanId": scan_id,
        "mode": "dry-run" if dry_run else "probe",
        "ok": invariant_report["status"] == "pass",
        "root": root.as_posix(),
        "invariants": invariant_report,
        "entries": results,
        "experiments": output,
        "summary": {
            "entries": len(results),
            "upstreamReleases": releases,
            "vulnerabilities": vulnerabilities,
            "deprecations": deprecations,
            "candidatesGenerated": output.get("generated", 0),
            "candidatesSuppressed": len([
                result for result in results
                if result.get("candidateVersion") and not (result.get("experimentCandidate") or {}).get("eligible")
            ]),
            "accessLimitedEntries": access_limited,
            "errorEntries": errored,
            "dryRun": dry_run,
        },
    }
    return report


def concise_lines(report: dict[str, Any]) -> list[str]:
    lines = [
        f"tech-radar {report['mode']}: ok={report['ok']} entries={report['summary']['entries']} "
        f"releases={report['summary']['upstreamReleases']} cves={report['summary']['vulnerabilities']} "
        f"deprecations={report['summary']['deprecations']} candidates={report['summary']['candidatesGenerated']}"
    ]
    for result in report["entries"]:
        detail = result.get("candidateVersion") or result.get("latestUpstreamVersion") or "-"
        lines.append(f"{result['id']}: {result['probeStatus']} ({detail})")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="watchlist JSON path")
    parser.add_argument("--dry-run", action="store_true", help="validate locally without HTTP or experiment writes")
    parser.add_argument("--json", action="store_true", help="emit the full report as JSON")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="isolated experiment output root")
    parser.add_argument("--no-write-candidates", action="store_true", help="probe without writing experiment candidates")
    args = parser.parse_args(argv)
    try:
        config = load_watchlist(args.config)
    except ConfigError as exc:
        print(f"tech-radar config error: {exc}", file=sys.stderr)
        return 2
    report = scan_watchlist(
        config, root=ROOT, dry_run=args.dry_run,
        write_candidates=not args.no_write_candidates, out_dir=args.out_dir,
    )
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print("\n".join(concise_lines(report)))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
