"""A terminal-only client. Never pass a bot token in argv, the environment or a web form."""

import argparse
import fcntl
import getpass
import json
import os
import socket
import subprocess
import sys
import time
import warnings
from pathlib import Path

from app import BUILD

ROOT = Path(__file__).resolve().parents[1]


def rpc(action, **fields):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(45)
        s.connect("var/control.sock")
        s.sendall((json.dumps({"action": action, **fields}) + "\n").encode())
        return json.loads(s.makefile("rb").readline())


def status():
    try:
        return rpc("status")
    except (OSError, ValueError):
        return None


def running():
    try:
        with Path("var/stand.lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True


def stopped():
    if not running():
        return
    if not status():
        raise SystemExit("Стенд ещё работает, но управление недоступно. Повтори ./telegram.sh status.")
    if not rpc("stop").get("stopped"):
        raise SystemExit("Команда остановки не подтверждена.")
    for _ in range(160):
        if not running():
            return
        time.sleep(0.1)
    raise SystemExit("Остановка не завершена. Проверь ./telegram.sh status.")


def ensure():
    info = status()
    if not info and not running():
        if not (ROOT / ".cache/tunnel/cloudflared").is_file():
            raise SystemExit("Сначала выполни ./setup.sh")
        print("Открываю временный HTTPS-туннель для отдельного теста…", flush=True)
        with open("var/tunnel.log", "w") as log:
            proc = subprocess.Popen(
                [sys.executable, "-m", "app.stand"],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
                close_fds=True,
            )
    else:
        proc = None
    for _ in range(90):
        info = status()
        if info and info["ready"]:
            return info
        if proc and proc.poll() is not None:
            if proc.returncode == 73:
                raise SystemExit(
                    "Обновление тестовой базы остановлено. Проверь свободное место и версию приложения. Сохрани исходную базу и предыдущие копии."
                )
            break
        time.sleep(1)
    if proc and proc.poll() is None:
        proc.terminate()
        proc.wait(timeout=15)
    raise SystemExit("Туннель не открылся. Смотри var/tunnel.log. Повтори запуск при доступной сети.")


def main():
    os.chdir(ROOT)
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument(
        "action", choices=["start", "status", "stop", "open", "invite"], default="open", nargs="?"
    )
    args = p.parse_args()
    if args.action == "stop":
        stopped()
        print("Тестовый туннель остановлен.")
        return
    info = status() if args.action == "status" else ensure()
    if not info:
        if running():
            raise SystemExit("Стенд запускается или завершается. Управление пока недоступно.")
        print("Тестовый туннель не запущен.")
        return
    if info.get("build") != BUILD:
        print("Запущена прежняя версия тестового стенда. Локальная сборка —", BUILD)
        print(
            "Для обновления подготовь токен того же бота, выполни ./telegram.sh stop и ./telegram.sh open."
        )
    else:
        print("Версия тестового стенда", BUILD)
    print("Тестовый адрес", info["origin"] or "ещё открывается")
    print("Бот", ("@" + info["name"]) if info["live"] else "пока не подключён")
    if info.get("until"):
        print(
            "Стенд закроется",
            time.strftime("%d.%m %H:%M", time.localtime(info["until"])),
            "по времени Mac",
        )
    if info.get("retrying"):
        print("Нет ответа Bot API, получатель повторит подключение.")
    pending = info.get("pending", {})
    if any(pending.values()):
        print(
            "Ожидают отправки · приветствия",
            pending.get("greetings", 0),
            "· обновления меню",
            pending.get("menus", 0),
            "· уведомления",
            pending.get("notifications", 0),
        )
    if info.get("fault"):
        raise SystemExit(info["fault"] + " Останови стенд и запусти снова.")
    if args.action in ("status", "start"):
        return
    if not sys.stdin.isatty():
        raise SystemExit("Для ввода открой Telegram.command в Терминале.")
    if info["live"]:
        print(
            "Создаю новые одноразовые ссылки. Неиспользованные ссылки перестанут действовать. Ранее вошедшие участники сохранят доступ."
        )
        data = rpc("invite")
    else:
        print(
            "Используй только отдельного НОВОГО бота из @BotFather. Нужна личная ссылка, каналы не требуются."
        )
        name = input("Имя тестового бота (@username) → ").strip().lstrip("@")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                token = getpass.getpass("Токен BotFather (ввод скрыт) → ").strip()
            except getpass.GetPassWarning:
                raise SystemExit(
                    "В этом окне нельзя скрыть ввод. Открой Telegram.command в Терминале Mac."
                ) from None
        print("Проверяю имя и получение сообщений…", flush=True)
        data = rpc("activate", name=name, token=token)
        del token
    if data.get("error"):
        raise SystemExit(data["error"])
    print(
        "\nСценарий привязывается к Telegram ID при первом входе. Для разных сценариев нужны разные участники."
    )
    for key, label in (
        ("match", "Профиль найден"),
        ("manual", "Пустая анкета"),
        ("nick", "Совпал только ник"),
    ):
        print(label, "→", data["links"][key])
    print("\n1. Открой первую ссылку в Telegram, нажми «Запустить» и «Открыть Оборудыш».")
    print("2. Для спора выбери «В данных есть ошибка», измени отдел и отправь анкету.")
    print("3. Рассмотри анкету на этом Mac →", data["review"])
    print(
        "Ссылки одноразовые. Не публикуй их. Ранее вошедшие сохранят доступ при новом запуске того же бота."
    )
    print("Туннель временный, Mac должен оставаться включённым.")
    print("Остановить тест можно через Стоп Telegram.command.")


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        print("\nВвод отменён.")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise SystemExit("Соединение со стендом потеряно. Запусти Telegram.command ещё раз.") from None
