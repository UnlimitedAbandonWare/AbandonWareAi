"""Task-local user install; official release assets only, no PATH mutation."""
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
RELEASES = {
    "jq": ("jqlang/jq", r"jq-windows-amd64\.exe$"),
    "hyperfine": ("sharkdp/hyperfine", r"x86_64-pc-windows-msvc\.zip$"),
    "k6": ("grafana/k6", r"windows-amd64\.zip$"),
    "gitleaks": ("gitleaks/gitleaks", r"windows_x64\.zip$"),
}


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "demo1-toolbelt", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as response:
        if response.geturl().split(":", 1)[0] != "https":
            raise ValueError("non-HTTPS download")
        return response.read(80 * 1024 * 1024)


def main():
    runtime = HERE / ".runtime"
    runtime.mkdir(exist_ok=True)
    inventory = []
    for name, (repo, pattern) in RELEASES.items():
        target = runtime / f"{name}.exe"
        release = json.loads(fetch(f"https://api.github.com/repos/{repo}/releases/latest"))
        candidates = [a for a in release["assets"] if re.search(pattern, a["name"])]
        if len(candidates) != 1:
            raise ValueError(f"ambiguous release asset: {name}")
        asset = candidates[0]
        url = asset["browser_download_url"]
        if not url.startswith(f"https://github.com/{repo}/releases/download/"):
            raise ValueError("unexpected asset origin")
        data = fetch(url)
        asset_hash = hashlib.sha256(data).hexdigest()
        digest = asset.get("digest")
        if digest and digest != "sha256:" + asset_hash:
            raise ValueError(f"asset digest mismatch: {name}")
        if asset["name"].endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                entries = [n for n in archive.namelist() if Path(n).name == f"{name}.exe"]
                if len(entries) != 1:
                    raise ValueError("ambiguous executable")
                data = archive.read(entries[0])
        target.write_bytes(data)
        inventory.append({"name": name, "version": release["tag_name"], "path": str(target),
                          "sha256": hashlib.sha256(data).hexdigest(), "assetSha256": asset_hash,
                          "releaseDigestVerified": bool(digest), "source": release["html_url"]})
        print(json.dumps({"installed": name, "version": release["tag_name"]}))
    (runtime / "inventory.json").write_text(json.dumps(inventory, indent=2), encoding="utf-8")
    subprocess.run(["uv", "venv", str(HERE / ".venv")], check=True)
    python = HERE / ".venv/Scripts/python.exe"
    subprocess.run(["uv", "pip", "install", "--python", str(python), "-r", str(HERE / "requirements.txt")], check=True)
    subprocess.run([str(python), "-m", "playwright", "install", "chromium"], check=True)


if __name__ == "__main__":
    main()
