"""Shared configuration for the launcher and app."""

import os
from pathlib import Path

DATA = (
    Path(os.environ.get("CUTNOTE_ROOT") or Path(os.environ["LOCALAPPDATA"]) / "CutnotePrivate" / "Workspace")
    .expanduser()
    .resolve()
)
MODEL = DATA / "speech" / "ggml-base.en-q5_1.bin"
