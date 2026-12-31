"""A terminal-only client. Never pass a bot token in argv, the environment or a web form."""

import argparse
import asyncio
import fcntl
import getpass
import http.client
import json
import os
import re
import socket
import ssl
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


def stopped(expected=None):
    if not running():
        return
    current = status()
    if expected and any(
        current is None or current.get(k) != expected.get(k)
        for k in ("build", "origin", "name", "live", "until")
    ):
        raise SystemExit("За время проверки стенд изменился. Открой Telegram.command заново.")
    if not current:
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


def read_token():
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass("Токен BotFather (ввод скрыт) → ").strip()
        except getpass.GetPassWarning:
            raise SystemExit(
                "В этом окне нельзя скрыть ввод. Открой Telegram.command в Терминале Mac."
            ) from None


async def check_switch(token, name):
    """Check only the previously bound bot. Do not poll, send, or change its webhook."""
    from aiogram import Bot

    from tools.gateway_recovery import bound_bot

    try:
        owner = bound_bot(ROOT / "var" / "telegram-test.sqlite")
        bot = Bot(token=token)
        try:
            if bot.id != owner:
                raise SystemExit("Токен другого бота. Прежний стенд продолжает работу.")
            async with asyncio.timeout(15):
                me = await bot.get_me()
                if me.id != owner or (me.username or "").casefold() != name.casefold():
                    raise SystemExit("Имя или ID бота изменились. Прежний стенд продолжает работу.")
                if (await bot.get_webhook_info()).url:
                    raise SystemExit("У бота настроен webhook. Прежний стенд продолжает работу.")
        finally:
            await bot.session.close()
    except Exception:
        raise SystemExit("Проверка бота не удалась. Прежний стенд не остановлен.") from None


def show_status(info):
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


def switch_live(info):
    reconnect = info.get("build") == BUILD
    print("Для смены адреса введи действующий токен этого же бота.")
    print("После проверки прежний адрес и неиспользованные приглашения перестанут действовать.")
    print("Анкеты сохранятся. Пустой ввод отменит операцию.")
    token = read_token()
    if not token:
        print("Стенд и приглашения оставлены без изменений.")
        return None
    print("Проверяю подключение перед сменой адреса…", flush=True)
    asyncio.run(check_switch(token, info["name"]))
    stopped(expected=info)
    next_stand = ensure()
    if next_stand.get("build") != BUILD or next_stand.get("live") or next_stand.get("fault"):
        raise SystemExit("На Mac уже запущен другой стенд. Проверь ./telegram.sh status.")
    result = rpc("activate", name=info["name"], token=token)
    if not result.get("error"):
        print("Запущена версия", BUILD)
        if reconnect:
            print("Адрес изменился. Дождись готовности через ./telegram.sh check --wait.")
        else:
            show_status(result)
        print("Если уже входил, открой приложение из обновлённого меню или отправь /start боту.")
    return result


class GatewayPending(SystemExit):
    """Only transient gateway errors are eligible for another read."""


def check_gateway(info):
    from app.stand import URL

    if not info or not info.get("ready") or not info.get("live") or info.get("fault"):
        raise SystemExit("Тестовый бот или туннель не готов. Проверь ./telegram.sh status.")
    if info.get("build") != BUILD:
        raise SystemExit("На стенде другая версия. Проверь ./telegram.sh status.")
    origin = info.get("origin") or ""
    if not URL.fullmatch(origin):
        raise SystemExit("Не удалось определить адрес тестового туннеля.")
    if info.get("retrying") or info.get("pending", {}).get("menus"):
        raise GatewayPending(
            "Подключение бота или обновление меню ещё не завершено. Повтори проверку позже."
        )
    return origin


def probe_online(info):
    """Check the existing test address without starting a tunnel or issuing invitations."""
    origin = check_gateway(info)
    root = ROOT / "dist-pilot"
    try:
        index = (root / "index.html").read_bytes()
        src = re.search(rb'src="(/assets/index-[\w-]+\.js)"', index)
        if not src:
            raise ValueError
        path = src[1].decode("ascii")
        bundle = (root / path.lstrip("/")).read_bytes()
    except (OSError, ValueError):
        raise SystemExit("Не найдена сборка приложения. Проверь dist-pilot.") from None

    # Only public GETs to the registered HTTPS host. No cookies, bot credentials,
    # redirects or signed Telegram data. Never print the URL or exception text.
    conn = http.client.HTTPSConnection(origin.removeprefix("https://"), timeout=8)

    def get(route, limit=65536, expected=200):
        conn.request("GET", route)
        response = conn.getresponse()
        if response.status != expected:
            if response.status in (502, 503, 504, 530):
                raise GatewayPending(f"Туннель пока недоступен. Код HTTP {response.status}.")
            raise SystemExit(f"Стенд вернул HTTP {response.status}. Проверь ./telegram.sh status.")
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError
        return data

    try:
        if json.loads(get("/health", 1024)) != {"ready": True, "test": True}:
            raise ValueError
        html = get("/")
        if ('data-mode="telegram" data-bot="' + info["name"] + '"').encode() not in html:
            raise ValueError
        if src[0] not in html or get(path, len(bundle)) != bundle:
            raise ValueError
        get("/api/v3/bootstrap", expected=401)
    except socket.gaierror:
        raise GatewayPending(
            "DNS ещё не видит адрес. Проверь повторно через ./telegram.sh check --wait."
        ) from None
    except ssl.SSLError:
        raise SystemExit("Не удалось проверить защищённое соединение с тестовым адресом.") from None
    except (http.client.HTTPException, OSError):
        raise GatewayPending("Нет ответа по HTTPS. Проверь сеть и ./telegram.sh status.") from None
    except ValueError:
        raise SystemExit("Стенд ответил, но приложение не совпало с локальной сборкой.") from None
    finally:
        conn.close()


def check_online(info, *, wait=False):
    """Wait for DNS and the bot's menu without changing the address or issuing invitations."""
    deadline = time.monotonic() + 180
    fields = ("build", "origin", "name", "until")
    expected = tuple((info or {}).get(key) for key in fields)

    def same_stand():
        current = status()
        if not current or tuple(current.get(key) for key in fields) != expected:
            raise SystemExit("За время проверки стенд изменился. Повтори ./telegram.sh check.")
        return current

    announced = False
    while True:
        try:
            probe_online(info)
            if wait:
                # Don't report success for a menu or tunnel changed during an HTTPS request.
                check_gateway(same_stand())
            break
        except GatewayPending:
            if not wait:
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            if not announced:
                print(
                    "Жду обновления меню и доступности HTTPS. Повторяю проверку до трёх минут.",
                    flush=True,
                )
                announced = True
            time.sleep(min(5, remaining))
            if time.monotonic() >= deadline:
                raise
            info = same_stand()
    print(f"Тестовый адрес работает. Версия {BUILD}. Данные без входа закрыты.")
    print("Если в Telegram ошибка 1033, выйди из чата бота, зайди снова и нажми «Оборудыш».")


def main():
    os.chdir(ROOT)
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument(
        "action",
        choices=["start", "status", "check", "stop", "open", "invite", "roles", "reconnect"],
        default="open",
        nargs="?",
    )
    p.add_argument("target", nargs="?")
    p.add_argument("--wait", action="store_true", help="Дождаться готовности при проверке адреса")
    args = p.parse_args()
    if args.wait and args.action != "check":
        p.error("--wait работает только с check.")
    if args.action == "roles":
        target = args.target or "status"
        if target not in ("status", "off"):
            if not re.fullmatch(r"[1-9][0-9]{0,11}", target):
                raise SystemExit("Укажи номер подтверждённой анкеты или off.")
            target = int(target)
        current = status()
        if not current or not current.get("live") or current.get("build") != BUILD:
            raise SystemExit("Сначала запусти актуальную версию тестового бота.")
        answer = rpc("roles", target=target)
        if answer.get("error"):
            raise SystemExit(answer["error"])
        print(
            "Учебные роли включены. В Mini App нажми «Сменить роль»."
            if answer["enabled"]
            else "Учебные роли отключены."
        )
        return
    if args.target is not None:
        p.error("Лишний аргумент.")
    if args.action == "check":
        return check_online(status(), wait=args.wait)
    if args.action == "reconnect":
        current = status()
        if (
            not current
            or not current.get("live")
            or current.get("build") != BUILD
            or current.get("fault")
        ):
            raise SystemExit(
                "Нужен работающий тестовый бот текущей версии. Проверь ./telegram.sh status."
            )
        if not sys.stdin.isatty():
            raise SystemExit("Для скрытого ввода запусти ./telegram.sh reconnect в Терминале Mac.")
        # Reuse the checked switch, even for this build. Never issue another
        # invite command or display the temporary links returned on activation.
        answer = switch_live(current)
        if answer and answer.get("error"):
            raise SystemExit(answer["error"])
        return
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
    legacy = info.get("build") != BUILD
    if legacy:
        print("Запущена прежняя версия тестового стенда. Локальная сборка —", BUILD)
        if not info["live"]:
            print("Для смены версии выполни ./telegram.sh stop и ./telegram.sh open.")
        elif args.action != "open":
            print("Для перехода на новую версию открой Telegram.command с токеном того же бота.")
    else:
        print("Версия тестового стенда", BUILD)
    if legacy and info["live"] and args.action == "open":
        print("Обновление тестового бота @" + info["name"])
    else:
        show_status(info)
    if info.get("fault") and not (legacy and info["live"] and args.action == "open"):
        raise SystemExit(info["fault"] + " Останови стенд и запусти снова.")
    if args.action in ("status", "start"):
        return
    if legacy and (args.action == "invite" or not info["live"]):
        raise SystemExit("Предыдущая версия. Новые ссылки не созданы. Сначала обнови стенд.")
    if not sys.stdin.isatty():
        raise SystemExit("Для ввода открой Telegram.command в Терминале.")
    if legacy:
        data = switch_live(info)
        if data is None:
            return
    elif info["live"]:
        print(
            "Создаю новые одноразовые ссылки. Неиспользованные ссылки перестанут действовать. Ранее вошедшие участники сохранят доступ."
        )
        data = rpc("invite")
    else:
        print(
            "Используй только отдельного НОВОГО бота из @BotFather. Нужна личная ссылка, каналы не требуются."
        )
        name = input("Имя тестового бота (@username) → ").strip().lstrip("@")
        token = read_token()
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
    print(
        "\n1. Для первого входа открой первую ссылку в Telegram, нажми «Запустить» и «Открыть Оборудыш»."
    )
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
        raise SystemExit(130) from None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise SystemExit("Соединение со стендом потеряно. Запусти Telegram.command ещё раз.") from None
