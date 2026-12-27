"""Idempotent local launcher for the Mac demo. Only a private Unix socket can request stop."""

import argparse
import asyncio
import fcntl
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOCKET = Path("var/pilot.sock")
PORT = 8845
URL = f"http://127.0.0.1:{PORT}/"


async def serve():
    from app.http import create_app
    from app.stand import bind_app

    stop = asyncio.Event()

    async def control(reader, writer):
        try:
            request = await asyncio.wait_for(reader.readline(), 2)
            if request in (b"status\n", b"stop\n"):
                writer.write(b"oborudysh-pilot\n")
                await writer.drain()
                if request == b"stop\n":
                    stop.set()
        finally:
            writer.close()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    with Path("var/pilot.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        db = ROOT / "var" / "pilot.sqlite"
        if db.is_symlink() or db.resolve().parent != ROOT / "var":
            raise ValueError("Для стенда нужен собственный файл в var.")
        runner = await bind_app(create_app(db, demo=True), PORT)
        try:
            SOCKET.unlink(missing_ok=True)
            async with await asyncio.start_unix_server(control, path=str(SOCKET), limit=64):
                print(URL, flush=True)
                await stop.wait()
        finally:
            await runner.cleanup()
            SOCKET.unlink(missing_ok=True)


def control(action="status"):
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3)
            s.connect(str(SOCKET))
            s.sendall((action + "\n").encode())
            return s.makefile("rb").readline() == b"oborudysh-pilot\n"
    except (FileNotFoundError, ConnectionRefusedError):
        return False


def main():
    os.chdir(ROOT)
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("start", "status", "stop", "serve"))
    option = parser.parse_args().action
    if option == "serve":
        asyncio.run(serve())
        return
    if option == "stop":
        if control("stop"):
            for _ in range(100):
                if not SOCKET.exists():
                    break
                time.sleep(0.1)
            else:
                raise SystemExit("Завершение ещё не подтверждено.")
        print("Локальный стенд остановлен.")
    elif control():
        print("Стенд работает", URL)
    elif option == "status":
        print("Локальный стенд не запущен.")
    else:
        with open("var/pilot.log", "w") as log:
            proc = subprocess.Popen(
                [sys.executable, "-m", "tools.local", "serve"],
                start_new_session=True,
                close_fds=True,
                stdout=log,
                stderr=log,
                stdin=subprocess.DEVNULL,
            )
        for _ in range(240):
            if control():
                print("Стенд запущен", URL)
                return
            if proc.poll() is not None:
                break
            time.sleep(0.15)
        if proc.poll() is None:
            proc.terminate()
        raise SystemExit("Не удалось запустить стенд. Проверь порт 8845 и var/pilot.log.")


if __name__ == "__main__":
    main()
