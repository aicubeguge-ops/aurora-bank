from __future__ import annotations

import os
import zipfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
OUT_ZIP = BASE_DIR / "aurora-bank-delivery.zip"

EXCLUDE_DIRS = {
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".git",
    "node_modules",
    "data",
    ".mypy_cache",
}
EXCLUDE_FILES = {
    ".env",
    "aurora-bank-delivery.zip",
}
EXCLUDE_SUFFIXES = (".db", ".db-wal", ".db-shm", ".pyc", ".pyo", ".log")


def build_zip() -> Path:
    if OUT_ZIP.exists():
        OUT_ZIP.unlink()
    count = 0
    with zipfile.ZipFile(OUT_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(BASE_DIR):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for fname in files:
                if fname in EXCLUDE_FILES or fname.endswith(EXCLUDE_SUFFIXES):
                    continue
                full_path = Path(root) / fname
                rel = full_path.relative_to(BASE_DIR).as_posix()
                zf.write(full_path, arcname=f"aurora-bank/{rel}")
                count += 1
    print(f"Created {OUT_ZIP} ({count} files, {OUT_ZIP.stat().st_size:,} bytes)")
    return OUT_ZIP


if __name__ == "__main__":
    build_zip()
