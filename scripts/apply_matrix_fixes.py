#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Apply build-fix actions to this repository. Idempotent and offline.
"""
import argparse, fnmatch, os, re, sys, pathlib

# [WHY 2026-11-09] cp949 콘솔에서 한글/em-dash 도움말 출력이 UnicodeEncodeError로
# 죽지 않게 stdout/stderr을 UTF-8 replace로 고정한다.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Tunables
JAVA_RELEASE = os.environ.get("JAVA_RELEASE", "17")
LOMBOK_VERSION = os.environ.get("LOMBOK_VERSION", "1.18.30")
SPRING_BOOT_VERSION = os.environ.get("SPRING_BOOT_VERSION", "3.1.5")

# [WHY 2026-11-09] build/.gradle/.git/bin (+node_modules/data/var, 빌드 스크립트가
# 존재할 수 없는 대량 디렉터리)을 프루닝한다 — rglob 전체 순회는 dry-run 1초
# 예산을 넘기고 산출물 속 .gradle.kts 까지 오인한다.
SKIP_DIRS = {"build", ".gradle", ".git", "bin", "node_modules", "data", "var",
             "scratch", "caches"}

def find_files(glob_patterns, root=None):
    root = pathlib.Path(root) if root else ROOT
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if any(fnmatch.fnmatch(name, pat) for pat in glob_patterns):
                p = pathlib.Path(dirpath) / name
                if p.is_file():
                    yield p

def read(p): 
    return p.read_text(encoding="utf-8", errors="ignore")

def write(p, s): 
    p.write_text(s, encoding="utf-8")

def ensure_line_in_block(text, block_name, line, open_tok="{", close_tok="}"):
    # naive insert into last occurrence of 'block_name { ... }'
    pattern = re.compile(rf'({block_name}\s*{re.escape(open_tok)})(.*?)(\s*{re.escape(close_tok)})', re.DOTALL)
    mlist = list(pattern.finditer(text))
    if not mlist:
        # create block at end
        add = f"\n{block_name} {open_tok}\n    {line}\n{close_tok}\n"
        return text + add, True
    m = mlist[-1]
    block = m.group(2)
    if line in block:
        return text, False
    new_block = block.rstrip() + f"\n    {line}\n"
    return text[:m.start(2)] + new_block + text[m.end(2):], True

def ensure_repo_maven_central_kts(text):
    return ensure_line_in_block(text, "repositories", "mavenCentral()")[0]

def ensure_java17_kts(text, release):
    if "sourceCompatibility" in text and f"VERSION_{release}" in text:
        return text
    java_block = f"""java {{
    sourceCompatibility = JavaVersion.VERSION_{release}
    targetCompatibility = JavaVersion.VERSION_{release}
}}"""
    if "java {" in text:
        # only append values if release not present
        if f"VERSION_{release}" in text:
            return text
        return text + "\n" + java_block + "\n"
    return text + "\n" + java_block + "\n"

def ensure_lombok_kts(text, version):
    needed = [
        f'compileOnly("org.projectlombok:lombok:{version}")',
        f'annotationProcessor("org.projectlombok:lombok:{version}")',
        f'testCompileOnly("org.projectlombok:lombok:{version}")',
        f'testAnnotationProcessor("org.projectlombok:lombok:{version}")',
    ]
    if all(n in text for n in needed):
        return text
    for n in needed:
        text, _ = ensure_line_in_block(text, "dependencies", n)
    return text

def ensure_spring_boot_plugin_kts(text, version):
    if 'id("org.springframework.boot")' in text:
        return text
    text, _ = ensure_line_in_block(text, "plugins", f'id("org.springframework.boot") version "{version}"')
    if 'id("io.spring.dependency-management")' not in text:
        text, _ = ensure_line_in_block(text, "plugins", 'id("io.spring.dependency-management") version "1.1.4"')
    return text

def ensure_encoding_kts(text):
    if "tasks.withType(JavaCompile::class.java)" in text and 'options.encoding = "UTF-8"' in text:
        return text
    snippet = """
tasks.withType(JavaCompile::class.java) {
    options.encoding = "UTF-8"
}
"""
    return text + "\n" + snippet + "\n"

def patch_gradle_kts_files(root, apply):
    modified = []
    for path in find_files(["*.gradle.kts"], root):
        txt = read(path)
        orig = txt
        txt = ensure_repo_maven_central_kts(txt)
        txt = ensure_java17_kts(txt, JAVA_RELEASE)
        txt = ensure_lombok_kts(txt, LOMBOK_VERSION)
        if path.name == "build.gradle.kts" or "app" in str(path.parent):
            txt = ensure_spring_boot_plugin_kts(txt, SPRING_BOOT_VERSION)
        txt = ensure_encoding_kts(txt)
        if txt != orig:
            if apply:
                write(path, txt)
            modified.append(str(path.relative_to(root)))
    return modified

def ensure_gradlew_script(root, apply):
    gradlew = pathlib.Path(root) / "gradlew"
    created = []
    if gradlew.exists():
        content = read(gradlew)
        if "exec ./gradlew-real" in content:
            real = pathlib.Path(root) / "gradlew-real"
            script = """#!/usr/bin/env sh
DIR="$(CDPATH= cd -- "$(dirname "$0")" && pwd)"
JAVA="${JAVA_HOME:+$JAVA_HOME/bin/java}"
JAVA="${JAVA:-java}"
exec "$JAVA" -classpath "$DIR/gradle/wrapper/gradle-wrapper.jar" org.gradle.wrapper.GradleWrapperMain "$@"
"""
            if apply:
                real.write_text(script, encoding="utf-8")
                os.chmod(real, 0o755)
            created.append(str(real.relative_to(root)))
    return created

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Apply Gradle build-fix actions to this repository. "
                    "Idempotent and offline. 기본은 dry-run — 실제 쓰기는 --apply 필요.")
    ap.add_argument("--apply", action="store_true",
                    help="변경을 실제 파일에 적용")
    ap.add_argument("--dry-run", action="store_true",
                    help="미리보기만 (기본 동작; --apply와 동시 지정 시 우선)")
    ap.add_argument("--root", default=str(ROOT),
                    help="대상 리포지토리 루트 (기본: 스크립트 상위)")
    args = ap.parse_args(argv)
    root = pathlib.Path(args.root).resolve()
    apply = args.apply and not args.dry_run

    modified = patch_gradle_kts_files(root, apply)
    created = ensure_gradlew_script(root, apply)
    if modified:
        print("[apply_matrix_fixes] %s files:" % (
            "Modified" if apply else "DRY-RUN would modify"))
        for m in modified: print(" -", m)
    if created:
        print("[apply_matrix_fixes] %s:" % (
            "Created" if apply else "DRY-RUN would create"))
        for c in created: print(" -", c)
    print("[apply_matrix_fixes] Done (%s)" % ("APPLY" if apply else "DRY-RUN"))
    return 0

if __name__ == "__main__":
    sys.exit(main())
