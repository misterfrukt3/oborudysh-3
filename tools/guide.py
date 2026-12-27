"""Select real captures made by passing local browser runs of the current build."""

import argparse
import json
import re
import shutil
import struct
from pathlib import Path

from app.common import ROOT


def collect(source: Path, guide: Path, pilot=False):
    info = json.loads((source / "results.json").read_text())
    html = (ROOT / "dist-pilot/index.html").read_text()
    bundle = re.search(r"assets/index-[\w-]+\.js", html)[0]
    if (
        info["build"] != bundle
        or len(info["cases"]) != (12 if pilot else 24)
        or any(t["status"] != "passed" for t in info["cases"])
    ):
        raise SystemExit("Нужен успешный полный прогон на этой сборке.")
    guide.mkdir(parents=True, exist_ok=True)
    for mode, engine, theme, size in (
        ("phone", "chromium", "light", (390, 844)),
        ("desktop", "webkit", "dark", (1366, 840 if pilot else 800)),
    ):
        tag = f"{engine}-{size[0]}-{theme}"
        if not pilot:
            tag = "application-" + tag
        checks = next(
            t["checks"]
            for t in info["cases"]
            if t.get("tag", f"{t['engine']}-{t['width']}-{t['theme']}") == tag
        )
        steps = checks[:14] if pilot else [s for s in checks if not s.startswith("12-")]
        if len(steps) != (14 if pilot else 12):
            raise SystemExit("В сценарии изменился набор шагов.")
        for n, step in enumerate(steps, 1):
            file = source / f"{tag}-{step}.png"
            if file.is_symlink() or file.resolve().parent != source.resolve():
                raise SystemExit("Снимок вне папки проверки.")
            with file.open("rb") as f:
                header = f.read(24)
            if header[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack(">II", header[16:]) != size:
                raise SystemExit(f"Снимок не соответствует размеру браузера — {file.name}")
            target = guide / (("pilot-" if pilot else "") + f"{mode}-{n:02}.png")
            if target.is_symlink():
                raise SystemExit("Ссылка вместо целевого снимка.")
            shutil.copyfile(file, target)
    print("Маршрут обновлён по", bundle, "·", "бронирование" if pilot else "регистрация")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--public", action="store_true", help="Только в чистом клоне без оформления")
    parser.add_argument("--pilot", action="store_true", help="Только маршрут бронирования")
    parser.add_argument("--entry", action="store_true", help="Только регистрация")
    args = parser.parse_args()
    folder = ROOT / "docs" / "guide"
    if args.public:
        if (
            "brand.png" in (ROOT / "dist-pilot/index.html").read_text()
            or (ROOT / "web/local-fonts.css").exists()
            or any(p.suffix != ".svg" for p in (ROOT / "dist-pilot/art").iterdir())
        ):
            raise SystemExit("Снимки для публикации разрешены только из чистого клона.")
        folder = folder / "public"
    if not args.pilot:
        collect(ROOT / "tmp" / "browser", folder)
    if not args.entry:
        collect(ROOT / "tmp" / "rental-ui", folder, True)
