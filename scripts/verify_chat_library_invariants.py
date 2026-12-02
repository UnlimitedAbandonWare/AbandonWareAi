"""Check the live /chat dependency, configuration, and static asset baselines."""

import argparse
import hashlib
import json
import re
from collections import defaultdict
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = "build.gradle.kts"
LOCK = "gradle.lockfile"
RELIABILITY = "gradle/spring-reliability.gradle.kts"
RESOURCES = Path("main/resources")
STATIC = RESOURCES / "static"
TEMPLATE = RESOURCES / "templates/chat-ui.html"
VENDOR = STATIC / "js/vendor/chat"
LAB = STATIC / "assets/chat-lab"
BOOT = "3.3.4"
LANGCHAIN = "1.0.1"
H2 = "2.2.224"
H2_PATH = "./var/meta-display-db/lmsdb"

EMBEDDINGS = {
    "langchain4j-embeddings": "1.0.1-beta6",
    "langchain4j-embeddings-all-minilm-l6-v2-q": "1.0.1-beta6",
}
DIRECT_LANGCHAIN = {"langchain4j", "langchain4j-open-ai", "langchain4j-embeddings-all-minilm-l6-v2-q"}
TIER_A = {
    "lucene": ("org.apache.lucene", "lucene-core", "9.10.0", "9.12.x"),
    "pdfbox": ("org.apache.pdfbox", "pdfbox", "3.0.3", "3.0.8"),
    "resilience4j": ("io.github.resilience4j", "resilience4j-spring-boot3", "2.2.0", "2.4.0"),
    "neo4j-java-driver": ("org.neo4j.driver", "neo4j-java-driver", "5.23.0", None),
    "jsoup": ("org.jsoup", "jsoup", "1.17.2", None),
}
VENDOR_SHA256 = {
    "marked-18.0.14.min.js": "21568877a938d2c4e7d74e27f18e60da96bb73a68809610ca39216e1efebae62",
    "dompurify-3.4.15.min.js": "f263b05369e050fa175d4ecb9c9358eb4253602d510297adfb31df48b2f1c4d5",
    "katex-0.18.7.min.js": "10a91b479cd927446ceb60409fb0d72b5d0d05eaf446c9e52fafd64058c84540",
}
ASSET_SUFFIXES = {".htm", ".html", ".xhtml", ".css", ".js", ".mjs", ".cjs", ".svg", ".xml",
                  ".ts", ".jsx", ".tsx", ".json"}
GRADLE_LEXEME = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.DOTALL)
BUILD_COORDINATE = re.compile(r'"([\w.-]+):([\w.-]+)(?::([^"\s]+))?"')
LOCK_COORDINATE = re.compile(r"^([\w.-]+):([\w.-]+):([^=\s]+)=", re.MULTILINE)
ASSET_TAG = re.compile(r"""<(?:script|link)\b(?:[^>"']|"[^"]*"|'[^']*')*>""", re.IGNORECASE)
CSS_REFERENCE = re.compile(
    r"""(?P<kind>@import\s+(?:url\(\s*)?|(?<![\w.-])url\(\s*)"""
    r"""(?:"([^"]*)"|'([^']*)'|([^\s);]+))""",
    re.IGNORECASE,
)
REMOTE_URL = re.compile(r"^(?:https?:)?//", re.IGNORECASE)


class Audit:
    def __init__(self, root: Path):
        self.root = root
        self.violations = []

    def fail(self, code: str, path: str | Path, detail: str) -> None:
        self.violations.append({"code": code, "path": Path(path).as_posix(), "detail": detail})

    def read(self, path: str | Path) -> bytes | None:
        try:
            return (self.root / path).read_bytes()
        except FileNotFoundError:
            self.fail("missing_file", path, "Required file is missing")
        except OSError as exc:
            self.fail("unreadable_file", path, type(exc).__name__)
        return None

    def text(self, path: str | Path) -> str:
        return self.decode(path, self.read(path))

    def decode(self, path: str | Path, data: bytes | None) -> str:
        try:
            return data.decode("utf-8-sig") if data is not None else ""
        except UnicodeDecodeError:
            self.fail("unreadable_file", path, "Expected UTF-8 text")
            return ""


def gradle_text(content: str) -> str:
    return GRADLE_LEXEME.sub(lambda match: match[0] if match[0].startswith('"') else " ", content)


def java_settings(build: str, audit: Audit) -> dict:
    settings = {
        key: re.findall(rf'\b{key}\s*=\s*(?:JavaVersion\.VERSION_)?([\w]+)', build)
        for key in ("sourceCompatibility", "targetCompatibility")
    }
    settings["toolchain"] = [
        value.strip(' \t"') for value in re.findall(r"\bJavaLanguageVersion\.of\(([^)]*)\)", build)
    ] + re.findall(r"\bjvmToolchain\s*\(\s*([^)\s]+)\s*\)", build)
    for key, values in settings.items():
        if any(value != "17" for value in values):
            audit.fail("java_version", BUILD, f"{key} must use Java 17")
    if not (settings["sourceCompatibility"] or settings["toolchain"]):
        audit.fail("java_version", BUILD, "Expected an explicit Java 17 sourceCompatibility or toolchain")
    if re.search(r"\blanguageVersion\s*(?:\.set\s*\(|=)", build) and not settings["toolchain"]:
        audit.fail("java_version", BUILD, "Could not verify the toolchain languageVersion as Java 17")
    return settings


def versions_by_group(coordinates: re.Pattern, content: str) -> dict:
    groups = defaultdict(lambda: defaultdict(set))
    for group, module, version in coordinates.findall(content):
        groups[group][module].add(version)
    return groups


def require_versions(audit: Audit, path: str, code: str, modules: dict, required: set,
                     expected: str, exceptions: dict | None = None) -> None:
    for module in sorted(required | modules.keys()):
        pin = (exceptions or {}).get(module, expected)
        versions = modules.get(module, set())
        if versions != {pin}:
            observed = ", ".join(sorted(versions)) or "missing or unversioned"
            audit.fail(code, path, f"{module} expected {pin}; observed {observed}")


def dependency_baselines(audit: Audit) -> dict:
    build = gradle_text(audit.text(BUILD))
    java = java_settings(build, audit)
    declared = versions_by_group(BUILD_COORDINATE, build)
    locked = versions_by_group(LOCK_COORDINATE, audit.text(LOCK))
    reliability = gradle_text(audit.text(RELIABILITY))
    if (not re.search(r'\bapply\s*\([^)]*"gradle/spring-reliability\.gradle\.kts"', build)
            or not re.search(r"\blockMode\.set\s*\(\s*LockMode\.STRICT\s*\)", reliability)):
        audit.fail("strict_lock", RELIABILITY, "Expected the applied strict dependency-lock script")

    for group, pin, code in (
        ("org.springframework.boot", BOOT, "spring_boot_pin"),
        ("dev.langchain4j", LANGCHAIN, "langchain4j_pin"),
    ):
        pattern = rf'id\.group\s*==\s*"{re.escape(group)}"\s*&&\s*id\.version\s*!=\s*"([^"]+)"'
        if re.findall(pattern, reliability) != [pin]:
            audit.fail(code, RELIABILITY, f"Expected the {group} resolved-version guard at {pin}")

    plugins = re.findall(r'\bid\("org\.springframework\.boot"\)\s+version\s+"([^"]+)"', build)
    if plugins != [BOOT]:
        audit.fail("spring_boot_pin", BUILD, f"Spring Boot plugin must be {BOOT}")
    boot_declarations = {
        module: versions - {""} for module, versions in declared["org.springframework.boot"].items()
        if versions - {""}
    }
    require_versions(audit, BUILD, "spring_boot_pin", boot_declarations, {"spring-boot-dependencies"}, BOOT)
    require_versions(audit, LOCK, "spring_boot_pin", locked["org.springframework.boot"], {"spring-boot"}, BOOT)
    require_versions(audit, BUILD, "langchain4j_pin", declared["dev.langchain4j"], DIRECT_LANGCHAIN,
                     LANGCHAIN, EMBEDDINGS)
    require_versions(audit, LOCK, "langchain4j_pin", locked["dev.langchain4j"],
                     DIRECT_LANGCHAIN | EMBEDDINGS.keys() | {"langchain4j-core"}, LANGCHAIN, EMBEDDINGS)

    h2_declared = declared["com.h2database"].get("h2", set()) - {""}
    if h2_declared and h2_declared != {H2}:
        audit.fail("h2_pin", BUILD, f"H2 declaration must be {H2}")
    require_versions(audit, LOCK, "h2_pin", locked["com.h2database"], {"h2"}, H2)
    readiness = [
        {"name": "java", "baseline": "17", "readiness": "preserve"},
        {"name": "langchain4j", "baseline": LANGCHAIN, "exceptions": EMBEDDINGS, "readiness": "preserve"},
        {"name": "spring-boot", "baseline": BOOT, "readiness": "preserve"},
        {"name": "h2", "baseline": H2, "readiness": "preserve"},
    ]
    for name, (group, representative, pin, candidate) in TIER_A.items():
        require_versions(audit, BUILD, "tier_a_baseline", declared[group], {representative}, pin)
        require_versions(audit, LOCK, "tier_a_baseline", locked[group], {representative}, pin)
        readiness.append({
            "name": name, "baseline": pin, "candidate": candidate, "readiness": "tier_a_candidate",
            "lockedVersions": sorted({version for versions in locked[group].values() for version in versions}),
        })
    readiness.extend([
        {"name": "spring-boot", "candidates": ["3.4.x", "3.5.x"], "readiness": "tier_b_sandbox_only"},
        {"name": "java-21-or-newer-dependencies", "minimumJava": 21, "readiness": "tier_c_blocked_java21"},
    ])
    return {"java": java, "upgradeReadiness": readiness}


def yaml_defaults(content: str) -> dict:
    """Collect block-map scalars using the repository's literal and Spring-default forms."""
    paths = []
    values = defaultdict(list)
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
        if scalar[0] == scalar[-1] and scalar[0] in "\"'":
            scalar = scalar[1:-1]
        prop = ".".join([part for _, part in paths] + [key])
        default = re.fullmatch(r"\$\{[\w.-]+:(.*)\}", scalar)
        values[prop].append(default[1] if default else scalar)
    return values


def check_properties(audit: Audit) -> None:
    for name in ("application.yml", "application-meta-display.yml"):
        path = RESOURCES / name
        values = yaml_defaults(audit.text(path))
        for key, expected, code in (
            ("server.shutdown", "graceful", "shutdown_mode"),
            ("spring.lifecycle.timeout-per-shutdown-phase", "20s", "shutdown_timeout"),
        ):
            if set(values[key]) != {expected}:
                audit.fail(code, path, f"Expected {key} default {expected}")
        if name == "application-meta-display.yml":
            locations = {value.split(";", 1)[0] for value in values["spring.datasource.url"]}
            if locations != {f"jdbc:h2:file:{H2_PATH}"}:
                audit.fail("h2_path", path, f"Expected spring.datasource.url default jdbc:h2:file:{H2_PATH}")


class AssetTag(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []

    def handle_starttag(self, tag, attrs):
        asset_attributes = {"src", "href", "xlink:href"} if tag == "script" else {"href"}
        for key, value in attrs:
            if key.removeprefix("th:") in asset_attributes and value:
                self.references.append((f"<{tag}> {key}", value))


def remote_asset_references(content: str):
    for match in ASSET_TAG.finditer(content):
        parser = AssetTag()
        parser.feed(match[0])
        for kind, value in parser.references:
            if REMOTE_URL.match(value.strip()):
                yield kind, match.start()
    for match in CSS_REFERENCE.finditer(content):
        value = next(value for value in match.groups()[1:] if value is not None)
        if REMOTE_URL.match(unescape(value).strip()):
            kind = "CSS @import" if match["kind"].lower().startswith("@import") else "CSS url()"
            yield kind, match.start()


def mask_comments(content: str) -> str:
    # Keep offsets and line numbers stable when removing CSS and HTML comments.
    return re.sub(r"/\*.*?\*/|<!--.*?-->", lambda match: re.sub(r"[^\r\n]", " ", match[0]),
                  content, flags=re.DOTALL)


def check_assets(audit: Audit) -> dict:
    paths = {TEMPLATE}
    for directory, pattern in ((STATIC / "css", "chat-*.css"), (STATIC / "js", "chat-*.js")):
        matches = {path.relative_to(audit.root) for path in (audit.root / directory).glob(pattern)
                   if path.is_file()}
        if not matches:
            audit.fail("missing_assets", directory, f"No files match {pattern}")
        paths.update(matches)
    for directory in (LAB, VENDOR):
        paths.update(path.relative_to(audit.root) for path in (audit.root / directory).rglob("*")
                     if path.is_file() and path.suffix.lower() in ASSET_SUFFIXES)

    vendors = {}
    vendor_data = {}
    for name, expected in VENDOR_SHA256.items():
        path = VENDOR / name
        data = audit.read(path)
        if data is None:
            continue
        vendor_data[path] = data
        vendors[name] = hashlib.sha256(data).hexdigest()
        if vendors[name] != expected:
            audit.fail("vendor_checksum", path, f"Expected SHA-256 {expected}; observed {vendors[name]}")

    coverage = {"oklch": [], "prefersReducedMotion": []}
    external_count = 0
    css_count = 0
    for path in sorted(paths):
        content = audit.decode(path, vendor_data[path]) if path in vendor_data else audit.text(path)
        content = mask_comments(content)
        # JS string literals can escape quotes and slashes around generated markup.
        if path.suffix.lower() in {".js", ".mjs", ".cjs", ".ts", ".jsx", ".tsx", ".json"}:
            content = re.sub(r"""\\(["'/])""", r"\1", content)
        for kind, position in remote_asset_references(content):
            line = content.count("\n", 0, position) + 1
            audit.fail("external_asset", path, f"Line {line}: external {kind} dependency")
            external_count += 1
        if path.suffix.lower() == ".css":
            css_count += 1
            if re.search(r"\boklch\(", content, re.IGNORECASE):
                coverage["oklch"].append(path.as_posix())
            if re.search(r"\(\s*prefers-reduced-motion\b", content, re.IGNORECASE):
                coverage["prefersReducedMotion"].append(path.as_posix())
    return {
        "filesAudited": len(paths),
        "chatLab": {"present": (audit.root / LAB).is_dir(),
                    "filesAudited": sum(LAB in path.parents for path in paths)},
        "vendorSha256": vendors,
        "externalAssetCount": external_count,
        "stylesheetCoverage": {"total": css_count, **{
            name: {"count": len(matches), "paths": matches} for name, matches in coverage.items()
        }},
    }


def audit(root: Path) -> dict:
    checks = Audit(root)
    conservative = dependency_baselines(checks)
    check_properties(checks)
    progressive = check_assets(checks)
    return {
        "schemaVersion": "awx.chat-library-invariants.v1",
        "ok": not checks.violations,
        "conservative": conservative,
        "progressive": progressive,
        "violations": checks.violations,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit the invariant report as JSON")
    args = parser.parse_args(argv)
    report = audit(ROOT)
    if args.json:
        print(json.dumps(report, indent=2))
    elif report["ok"]:
        print(f"PASS: /chat library invariants ({report['progressive']['filesAudited']} static files audited)")
    else:
        for item in report["violations"]:
            print(f"{item['path']} [{item['code']}]: {item['detail']}")
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
