"""Cutnote launcher. No packages are installed into the system interpreter."""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import venv
from pathlib import Path

APP = Path(__file__).resolve().parent
ENV = APP / ".venv"
PY = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
VOICE_URL = (
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en-q5_1.bin"
)
DIGEST = "4baf70dd0d7c4247ba2b81fafd9c01005ac77c2f9ef064e00dcf195d0e2fdd2f"


def install(*packages):
    subprocess.run(
        [
            PY,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--only-binary=:all:",
            *packages,
        ],
        check=True,
    )


def available(package):
    return (
        subprocess.call([PY, "-c", f"import {package}"], stderr=subprocess.DEVNULL) == 0
    )


def voice():
    if not available("pywhispercpp.model"):
        install("pywhispercpp==1.5.1")
    from settings import MODEL

    MODEL.parent.mkdir(parents=True, exist_ok=True)
    if MODEL.exists() and hashlib.sha256(MODEL.read_bytes()).hexdigest() == DIGEST:
        return
    temp = MODEL.with_suffix(".partial")
    print("Downloading English dictation model (60 MB)…", flush=True)
    try:
        with (
            urllib.request.urlopen(VOICE_URL, timeout=90) as source,
            temp.open("wb") as output,
        ):
            shutil.copyfileobj(source, output)
        if hashlib.sha256(temp.read_bytes()).hexdigest() != DIGEST:
            raise ValueError("Speech model checksum mismatch")
        temp.replace(MODEL)
    finally:
        temp.unlink(missing_ok=True)


def main():
    if sys.version_info < (3, 10):
        sys.exit("Install Python 3.10 or later. Python 3.12 is recommended.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--voice", action="store_true", help="Install local English dictation"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Prepare the installation and verify dependencies without starting a server",
    )
    parser.add_argument(
        "--serve", action="store_true", help="Run without opening a browser"
    )
    parser.add_argument(
        "--test", action="store_true", help="Run the synthetic review and export tests"
    )
    args = parser.parse_args()
    if not PY.exists():
        print("Creating Cutnote's virtual environment…", flush=True)
        venv.EnvBuilder(with_pip=True).create(ENV)
    req = APP / "requirements.txt"
    marker = ENV / ".requirements"
    if (
        not marker.exists()
        or marker.read_bytes() != req.read_bytes()
        or not available("flask,numpy,PIL.Image")
    ):
        install("-r", str(req))
        marker.write_bytes(req.read_bytes())
    if (
        not (shutil.which("ffmpeg") and shutil.which("ffprobe"))
        or os.getenv("CUTNOTE_BUNDLED_FFMPEG") == "1"
    ):
        if not available("ffmpeg"):
            print(
                "Installing FFmpeg and FFprobe in the virtual environment…", flush=True
            )
            install("ffmpeg-binaries==1.1.0")
    if args.voice:
        voice()
    if args.test:
        return subprocess.call(
            [PY, "-m", "unittest", "discover", "-s", "tests", "-v"], cwd=APP
        )
    return subprocess.call(
        [PY, APP / "studio.py"]
        + (["--check"] if args.check else ["--serve"] if args.serve else [])
    )


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Setup failed. {exc}\nSee README.md for installation help.")
