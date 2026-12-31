"""Build repeatable test inputs away from any active Mac demo or Telegram service."""

import os
import shutil
import tempfile
from pathlib import Path

FILES = (
    "test.sh",
    "package.json",
    "package-lock.json",
    "pyproject.toml",
    "tsconfig.json",
    "vite.config.ts",
    "docs/openapi.json",
)
SOURCES = {
    "app": {".py", ".sql"},
    "tools": {".py", ".json", ".sh"},
    "fixtures": {".json", ".png"},
    "tests": {".py", ".mjs"},
    "web": {".ts", ".tsx", ".json", ".css", ".html", ".png", ".glb", ".webp", ".svg", ".woff2"},
    "docs/guide": {".js", ".css", ".html", ".svg", ".woff2"},
}


def snapshot(root):
    """Keep local test reports with their own source, without copying runtime data or caches."""
    if (root / "tmp").resolve() != root / "tmp":
        raise ValueError("Для прогона нужна локальная папка tmp без ссылок.")
    target = Path(tempfile.mkdtemp(prefix="test-run-", dir=root / "tmp"))

    def copy(path):
        if path.is_symlink() or not path.is_file() or path.resolve() != path:
            raise ValueError(f"Ожидался файл проекта без ссылок — {path.relative_to(root)}")
        dest = target / path.relative_to(root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, dest)

    for name in FILES:
        copy(root / name)
    for name, extensions in SOURCES.items():
        base = root / name
        if base.resolve() != base:
            raise ValueError(f"Нельзя копировать исходники по ссылке — {name}")
        for path in base.rglob("*"):
            if path.suffix in extensions and not any(
                item.startswith(".") for item in path.relative_to(base).parts
            ):
                copy(path)

    # Dependencies are already installed. The test copy starts with its own empty var/.
    (target / ".cache").mkdir()
    for name in (".venv", "node_modules", ".cache/browsers", ".cache/npm-cli"):
        if (root / name).is_dir():
            (target / name).symlink_to(root / name, target_is_directory=True)
    return target


if __name__ == "__main__":
    os.umask(0o077)
    home = Path(__file__).resolve().parents[1]
    print(snapshot(home).relative_to(home))
