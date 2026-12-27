import argparse
import logging
import os
import re
import time

from aiohttp import web

from . import safety
from .common import ROOT, timestamp
from .http import create_app
from .store import Store


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Оборудыш 3.0 · автономный стенд Основы")
    parser.add_argument("--port", default=8845, type=int)
    parser.add_argument("--instance", default="pilot", help="Имя изолированного экземпляра в var/")
    parser.add_argument("--maintenance", metavar="ПРИЧИНА")
    parser.add_argument("--until", metavar="ISO_8601")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.instance in ("telegram-test", "foundation") or not re.fullmatch(
        r"[a-z0-9_-]{1,48}", args.instance
    ):
        parser.error("Недопустимое имя экземпляра")
    path = ROOT / "var" / (args.instance + ".sqlite")
    if path.is_symlink() or not path.resolve().is_relative_to(ROOT / "var"):
        parser.error("Нужна новая локальная база внутри var/")
    if args.resume or args.maintenance:

        def maintain(c):
            c.sql("DELETE FROM maintenance")
            if not args.resume:
                end = timestamp(args.until)
                if end is not None and end <= time.time():
                    parser.error("Окончание должно быть в будущем")
                c.sql("INSERT INTO maintenance VALUES(1,?,?)", args.maintenance, end)
            c.audit(None, "Технический режим изменён")

        before = safety.before_start(path)
        store = Store(path, demo=True)
        safety.ready(path, before)
        store.run(maintain)
        store.close()
        return
    logging.basicConfig(level=logging.WARNING)
    print(f"Локальный тестовый стенд · http://127.0.0.1:{args.port}/", flush=True)
    web.run_app(
        create_app(path, demo=True), host="127.0.0.1", port=args.port, access_log=None, print=None
    )


if __name__ == "__main__":
    main()
