"""Read-only environment and GitHub push-access checks for demo-1 Git shipping."""

import base64
import http.client
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener


_REPO = "UnlimitedAbandonWare/AbandonWareAi"
_REMOTE_URL = re.compile(
    r"(?:https://github\.com/|ssh://(?-i:git)@github\.com(?::22)?/|(?-i:git)@github\.com:)"
    rf"{re.escape(_REPO)}(?:\.git)?/?",
    re.IGNORECASE | re.ASCII,
)
_HTTPS_ADVERTISEMENT = b"001f# service=git-receive-pack\n0000"
_PROTECTED = {"main", "master"}
_OPERATION_PATHS = {
    "MERGE_HEAD": "MERGE_IN_PROGRESS",
    "REBASE_HEAD": "REBASE_IN_PROGRESS",
    "rebase-merge": "REBASE_IN_PROGRESS",
    "rebase-apply": "REBASE_IN_PROGRESS",
    "CHERRY_PICK_HEAD": "CHERRY_PICK_IN_PROGRESS",
}
_ENV_OVERRIDES = {
    "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_NAMESPACE",
    "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CURL_VERBOSE",
    "GIT_ASKPASS", "SSH_ASKPASS", "GCM_DEBUG", "GCM_LOG_PATH", "GIT_SSL_NO_VERIFY",
}
_AUTH_GUIDE = (
    "HTTPS는 Git Credential Manager에 로그인하거나 gh auth login 후 gh auth setup-git을 실행하세요. "
    "SSH는 등록된 키와 에이전트를 확인하세요. 저장소 쓰기 권한과 조직 SSO 승인도 확인하세요."
)
_NETWORK_GUIDE = "DNS, 프록시, VPN과 GitHub 연결 상태를 확인한 뒤 다시 실행하세요."
_REMOTE_GUIDE = f"선택한 원격의 fetch와 push 주소를 GitHub의 {_REPO} 저장소로 맞추세요."
_AUTH_ERROR = re.compile(
    r"\b(?:401|403)\b|authentication (?:failed|required)|not authorized|access denied|"
    r"permission (?:to [^\r\n]{1,200} )?denied|read[- ]only|write access|repository not found|"
    r"invalid (?:username|password|token)|"
    r"terminal prompts disabled|could not read (?:username|password)|forbidden",
    re.IGNORECASE,
)
_NETWORK_ERROR = re.compile(
    r"could not resolve|connection (?:timed out|timeout|reset|refused|closed)|"
    r"failed to connect|network is unreachable|temporary failure|operation timed out",
    re.IGNORECASE,
)


def resolve_git_exe(explicit=None):
    """Honor an explicit executable, then prefer the project's Git for Windows."""
    explicit = explicit if explicit is not None else os.environ.get("AWX_GIT_EXE")
    if explicit:
        executable = os.fspath(explicit)
        if Path(executable).is_file():
            return str(Path(executable).absolute())
        if not os.path.dirname(executable):
            found = shutil.which(executable)
            if found:
                return os.path.abspath(found)
        return executable
    for executable in (r"F:\git\mingw64\bin\git.exe", r"F:\git\cmd\git.exe"):
        if Path(executable).is_file():
            return executable
    return shutil.which("git") or "git"


def safe_git_env(base_env=None):
    """Preserve Git's credential helper and Windows environment in non-interactive mode."""
    source = os.environ if base_env is None else base_env
    env = {
        (name.upper() if os.name == "nt" else name): value
        for name, value in source.items()
        if name.upper() not in _ENV_OVERRIDES and not name.upper().startswith(
            ("GIT_TRACE", "GCM_TRACE", "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
        )
    }
    if os.name == "nt":
        for name in ("SYSTEMROOT", "COMSPEC"):
            if name in os.environ:
                env.setdefault(name, os.environ[name])
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GCM_INTERACTIVE="Never")
    return env


def sanitize_error(text, root=None):
    """Redact conventional credential formats and the supplied checkout path."""
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text or "")
    if root:
        path = os.fspath(root)
        for form in {path, path.replace("\\", "/"), path.replace("/", "\\")}:
            text = re.sub(re.escape(form), "<repo>", text, flags=re.IGNORECASE)
    text = re.sub(r"\b[a-z][a-z0-9+.-]*://[^\s<>\"']+", "<url>", text, flags=re.I)
    text = re.sub(r"\b(?:Basic|Bearer)\s+[\w+/=.~-]+", "<redacted>", text, flags=re.I)
    text = re.sub(
        r"(\b(?:authorization|password|passwd|(?:access[_-]?)?token|client[_-]?secret|"
        r"api[_-]?key|cookie)\b[\"']?\s*[:=]\s*)(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\r\n]+)",
        r"\1<redacted>", text, flags=re.I,
    )
    text = re.sub(r"\b(?:gh[pousr]_\w+|github_pat_\w+|[a-fA-F0-9]{40})\b", "<redacted>", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", text)
    return " | ".join(line.strip() for line in text.splitlines() if line.strip())[:320]


def _run(executable, root, args, *, timeout=10, input_text=None):
    io = {"stdin": subprocess.DEVNULL} if input_text is None else {"input": input_text}
    return subprocess.run(
        [executable, *args], cwd=root, env=safe_git_env(), capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False, **io,
    )


def _git(executable, root, *args, **kwargs):
    return _run(executable, root, ["-c", "core.askPass=", *args], **kwargs)


def _is_worktree(executable, root, *, timeout=10):
    result = _git(executable, root, "rev-parse", "--show-toplevel", timeout=timeout)
    top = result.stdout.strip()
    return result.returncode == 0 and bool(top) and Path(top).resolve() == root


def _remote_url(executable, root, remote, *, push, timeout=10):
    if not remote or remote.startswith("-") or any(char.isspace() for char in remote):
        return None
    flags = ["--push", "--all"] if push else ["--all"]
    result = _git(executable, root, "remote", "get-url", *flags, "--", remote, timeout=timeout)
    if result.returncode != 0:
        return None
    lines = result.stdout.splitlines()
    if len(lines) != 1:
        return None
    url = lines[0]
    return url if url == url.strip() and _REMOTE_URL.fullmatch(url) else None


def _environment_result(issues, branch=None):
    return {"ok": not issues, "status": "BLOCKED" if issues else "OK",
            "branch": sanitize_error(branch) if branch else None, "issues": issues}


def _issue(code, remediation):
    return {"code": code, "remediation": remediation}


def _operation_issues(executable, root):
    flags = [part for name in _OPERATION_PATHS for part in ("--git-path", name)]
    result = _git(executable, root, "rev-parse", "--path-format=absolute", *flags)
    paths = result.stdout.splitlines()
    if result.returncode or len(paths) != len(_OPERATION_PATHS):
        return [_issue("GIT_STATE_UNREADABLE", "Git 설치 및 작업 트리의 메타데이터 접근 권한을 확인하세요.")]
    found = {code for code, path in zip(_OPERATION_PATHS.values(), paths) if Path(path).exists()}
    return [_issue(code, "진행 중인 Git 작업의 충돌을 해결하고 해당 작업을 완료하거나 취소하세요.")
            for code in dict.fromkeys(_OPERATION_PATHS.values()) if code in found]


def _hooks_active(executable, root):
    result = _git(executable, root, "config", "--get-all", "core.hooksPath")
    lines = result.stdout.splitlines()
    expected = root / ".githooks"
    if (result.returncode != 0 or len(lines) != 1 or not lines[0]
            or lines[0] != lines[0].strip()
            or expected.is_symlink() or not expected.is_dir()
            or (root / lines[0]).resolve() != expected.resolve()):
        return False
    hook_paths = _git(
        executable, root, "rev-parse", "--path-format=absolute",
        "--git-path", "hooks/pre-commit", "--git-path", "hooks/pre-push",
    )
    resolved_lines = hook_paths.stdout.splitlines()
    if hook_paths.returncode != 0 or len(resolved_lines) != 2:
        return False
    for name, raw_path in zip(("pre-commit", "pre-push"), resolved_lines):
        if not raw_path or raw_path != raw_path.strip():
            return False
        expected_entry = expected / name
        if expected_entry.is_symlink() or not expected_entry.is_file():
            return False
        actual = Path(raw_path)
        if actual.is_symlink() or not actual.is_file():
            return False
        if actual.resolve() != expected_entry.resolve():
            return False
        if os.name != "nt" and not (os.access(expected_entry, os.X_OK) and os.access(actual, os.X_OK)):
            return False
    return True


def check_environment(root, git_exe=None, remote="origin"):
    """Return local shipping blockers with Korean remediation per issue."""
    try:
        root = Path(root).resolve(strict=True)
        executable = resolve_git_exe(git_exe)
        if not _is_worktree(executable, root):
            return _environment_result([_issue("NOT_REPO_ROOT", "Git 작업 트리의 최상위 폴더에서 실행하세요.")])
        issues = _operation_issues(executable, root)
        ref = _git(executable, root, "symbolic-ref", "--quiet", "HEAD")
        branch = ref.stdout.strip()[len("refs/heads/"):] if (
            ref.returncode == 0 and ref.stdout.startswith("refs/heads/")
        ) else None
        if not branch or branch.casefold() in _PROTECTED:
            code = "PROTECTED_BRANCH" if branch else "DETACHED_HEAD"
            issues.append(_issue(code, "작업 브랜치로 전환한 뒤 검사하고, 보호 브랜치는 PR로 반영하세요."))
        if not _hooks_active(executable, root):
            issues.append(_issue("HOOKS_INACTIVE", ".githooks/pre-commit 및 .githooks/pre-push를 복구하고 git config --local core.hooksPath .githooks를 실행하세요."))
        if not (_remote_url(executable, root, remote, push=False)
                and _remote_url(executable, root, remote, push=True)):
            issues.append(_issue("WRONG_REMOTE", _REMOTE_GUIDE))
        return _environment_result(issues, branch)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return _environment_result([_issue("GIT_UNAVAILABLE", "Git 실행 파일과 작업 폴더 접근 권한을 확인하세요.")])


def _auth_result(status, reason, remediation="", *, http_status=None):
    result = {"ok": status == "OK", "status": status, "reason": reason, "remediation": remediation}
    if http_status is not None:
        result["http_status"] = http_status
    return result


def _probe_failure(text, default_reason):
    if re.search(r"\b429\b|rate limit|too many requests", text, re.I):
        return _auth_result("RATE_LIMITED", "rate-limit", "GitHub 요청 제한이 해제된 뒤 다시 실행하세요.")
    if _AUTH_ERROR.search(text):
        return _auth_result("AUTH_REQUIRED", default_reason, _AUTH_GUIDE)
    if _NETWORK_ERROR.search(text):
        return _auth_result("NETWORK_TRANSIENT", "connection-failed", _NETWORK_GUIDE)
    return _auth_result("CHECK_FAILED", default_reason, "Git 인증 도구와 연결 설정을 확인하세요.")


def _http_failure(code):
    if code in (401, 403, 404):
        return _auth_result("AUTH_REQUIRED", "github-denied", _AUTH_GUIDE, http_status=code)
    if code == 429:
        return _auth_result("RATE_LIMITED", "rate-limit", "GitHub 요청 제한이 해제된 뒤 다시 실행하세요.", http_status=code)
    if code == 408 or 500 <= code <= 599:
        return _auth_result("NETWORK_TRANSIENT", "github-unavailable", _NETWORK_GUIDE, http_status=code)
    return _auth_result("CHECK_FAILED", "unexpected-http-status", "GitHub 주소와 프록시 설정을 확인하세요.", http_status=code)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _https_probe(executable, root, url, deadline):
    credentials = _git(
        executable, root, "-c", "credential.interactive=false", "credential", "fill",
        input_text=f"url={url}\n\n",
        timeout=_remaining(deadline),
    )
    if credentials.returncode:
        return _probe_failure(credentials.stderr, "credential-helper-failed")
    fields = dict(line.split("=", 1) for line in credentials.stdout.splitlines() if "=" in line)
    username, password = fields.get("username"), fields.get("password")
    if not username or not password:
        return _auth_result("AUTH_REQUIRED", "credential-missing", _AUTH_GUIDE)
    authorization = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    request = Request(
        url.rstrip("/") + "/info/refs?service=git-receive-pack",
        headers={"Authorization": f"Basic {authorization}"},
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    opener = build_opener(HTTPSHandler(context=context), _NoRedirect())
    try:
        with opener.open(request, timeout=_remaining(deadline)) as response:
            if response.status != 200:
                return _http_failure(response.status)
            if (response.headers.get_content_type() == "application/x-git-receive-pack-advertisement"
                    and response.read(len(_HTTPS_ADVERTISEMENT)) == _HTTPS_ADVERTISEMENT):
                return _auth_result("OK", "receive-pack-advertised", http_status=200)
            return _auth_result("CHECK_FAILED", "invalid-git-advertisement",
                                "GitHub 주소와 프록시 설정을 확인하세요.", http_status=200)
    except HTTPError as error:
        error.close()
        return _http_failure(error.code)


def _ssh_probe(root, deadline):
    result = _run(
        "ssh", root, ["-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oConnectionAttempts=1",
                      "-oHostName=github.com", "-T", "-p", "22", "git@github.com",
                      f"git-receive-pack '{_REPO}.git'"],
        # An empty command list finishes the protocol without proposing ref updates.
        input_text="0000", timeout=_remaining(deadline),
    )
    if result.returncode:
        return _probe_failure(result.stderr, "ssh-receive-pack-failed")
    if re.match(r"[0-9a-f]{4}(?:[0-9a-f]{40}|[0-9a-f]{64}) ", result.stdout):
        return _auth_result("OK", "receive-pack-advertised")
    return _auth_result("CHECK_FAILED", "invalid-git-advertisement", "GitHub SSH 설정을 확인하세요.")


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def check_github_auth(root, git_exe=None, remote="origin", timeout=20):
    """Check access to receive-pack once, without sending ref updates or retrying."""
    deadline = time.monotonic() + timeout
    try:
        root = Path(root).resolve(strict=True)
        executable = resolve_git_exe(git_exe)
        if not _is_worktree(executable, root, timeout=_remaining(deadline)):
            return _auth_result("CHECK_FAILED", "not-repo-root", "Git 작업 트리의 최상위 폴더에서 실행하세요.")
        url = _remote_url(executable, root, remote, push=True, timeout=_remaining(deadline))
        if not url:
            return _auth_result("CHECK_FAILED", "wrong-remote", _REMOTE_GUIDE)
        if url.lower().startswith("https:"):
            return _https_probe(executable, root, url, deadline)
        return _ssh_probe(root, deadline)
    except (TimeoutError, subprocess.TimeoutExpired):
        return _auth_result("NETWORK_TRANSIENT", "timeout", _NETWORK_GUIDE)
    except (ssl.SSLError, URLError) as error:
        if isinstance(error, ssl.SSLError) or isinstance(error.reason, ssl.SSLError):
            return _auth_result("CHECK_FAILED", "tls-verification-failed", "인증서 신뢰 체인과 프록시 설정을 확인하세요.")
        return _auth_result("NETWORK_TRANSIENT", "connection-failed", _NETWORK_GUIDE)
    except (ConnectionError, http.client.HTTPException):
        return _auth_result("NETWORK_TRANSIENT", "connection-failed", _NETWORK_GUIDE)
    except (OSError, RuntimeError):
        return _auth_result("CHECK_FAILED", "local-tool-unavailable", "Git 또는 SSH 실행 파일과 작업 폴더를 확인하세요.")
