"""Rebuild on Windows or cross-compile on Linux with Python >=3.10 and Go >=1.20.
No external Python/Go modules. Build-time internet only: verified official Python runtime.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "3.14.10"
RUNTIME_HASH = "b553e7dac884469b40e0740bb527271c3378f700b427e0485835f1bb6424361c"
RUNTIME_URL = f"https://www.python.org/ftp/python/{VERSION}/python-{VERSION}-embeddable-amd64.zip"


def prepare_runtime():
    cache = ROOT / "build"
    cache.mkdir(exist_ok=True)
    archive = cache / "python-runtime.zip"
    if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest() != RUNTIME_HASH:
        print("Downloading official embedded Python runtime...")
        with urllib.request.urlopen(RUNTIME_URL, timeout=120) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != RUNTIME_HASH:
            raise RuntimeError("Runtime SHA256 mismatch; refusing to build")
        archive.write_bytes(data)
    runtime = ROOT / "runtime"
    runtime.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        if z.testzip(): raise RuntimeError("Invalid runtime ZIP")
        for entry in z.infolist():
            if "/" in entry.filename or "\\" in entry.filename or ":" in entry.filename:
                raise RuntimeError("Unexpected nested runtime file")
        z.extractall(runtime)
    (runtime / "python314._pth").write_text("python314.zip\n.\n../app\n", encoding="utf-8")


def payload():
    dest = ROOT / "launcher" / "payload.zip"
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for directory in ("app", "runtime", "scripts", "tests", "licenses"):
            for path in sorted((ROOT / directory).rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts and path.suffix not in (".pyc", ".go"):
                    relative = path.relative_to(ROOT).as_posix()
                    info = zipfile.ZipInfo(relative, (2026, 11, 18, 0, 0, 0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    z.writestr(info, path.read_bytes())
        for filename in ("LICENSE.txt", "THIRD_PARTY_NOTICES.txt"):
            path = ROOT / filename
            if path.is_file():
                info = zipfile.ZipInfo(filename, (2026, 11, 18, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, path.read_bytes())
    return dest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--go", default="go")
    parser.add_argument("--runtime-ready", action="store_true", help="developer-only: use already verified runtime")
    parser.add_argument("--payload-only", action="store_true")
    args = parser.parse_args()
    if not args.runtime_ready:
        prepare_runtime()
    payload()
    if args.payload_only: return
    env = dict(os.environ, GOOS="windows", GOARCH="amd64", CGO_ENABLED="0", GO111MODULE="off")
    subprocess.run([args.go, "build", "-trimpath", "-ldflags=-s -w -buildid=", "-o", str(ROOT / "SnipGallery.exe"), "main.go"],
                   cwd=ROOT / "launcher", env=env, check=True)
    print("Built:", ROOT / "SnipGallery.exe")


if __name__ == "__main__": main()
