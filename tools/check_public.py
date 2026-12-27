"""Check the staged tree, including file names, without printing matched data."""

import re
import subprocess
from pathlib import PurePosixPath

DENY = re.compile(
    r"(?i)(^|/)(\.env[^/]*|\.cache|\.venv|var|tmp|node_modules|dist(-pilot)?|__pycache__)(/|$)"
    r"|\.(sqlite[^/]*|db(-\w+)?|env|zip|tgz|pem|key|log|xls[xm]?|csv|woff2?|webp|jpe?g|png)$"
)
PATTERNS = {
    "Telegram": rb"(?<!\d)[0-9]{6,12}:[a-zA-Z0-9_-]{31,}",
    "GitHub": rb"(?:gh[pousr]_|github_pat_)[a-zA-Z0-9_]{24,}",
    "Key": rb"-----BEGIN (?:[A-Z ]* )?PRIVATE KEY-----|sk-[A-Za-z0-9_-]{30,}",
    "Private URL": rb"https?://[^/\s@:]+:[^/\s@]+@|https?://[a-z0-9-]+\.trycloudflare\.com",
    "System path": rb"/Users/[a-zA-Z0-9_.-]+/|/(?:home|private/var)/[a-zA-Z0-9_.-]+/",
    "Mailbox": rb"[\w.+-]+@(?:gmail\.com|yandex\.ru|mail\.ru|bmstu\.ru|icloud\.com)",
}


def git(*args):
    return subprocess.check_output(["git", *args])


def main():
    paths = git("ls-files", "-s", "-z").decode().split("\0")
    count = 0
    failed = False
    for line in filter(None, paths):
        info, path = line.split("\t", 1)
        mode, digest, stage = info.split()
        if (
            mode not in {"100644", "100755"}
            or stage != "0"
            or DENY.search(path)
            or ".." in PurePosixPath(path).parts
        ):
            print(path, "— файл исключён из открытой поставки")
            failed = True
            continue
        data = git("cat-file", "blob", digest)
        count += 1
        if b"\x00" in data or len(data) > 2_000_000:
            print(path, "— проверь формат")
            failed = True
        for label, pattern in PATTERNS.items():
            if re.search(pattern, data, re.I):
                print(path, "—", label)
                failed = True
    print(f"Проверено файлов в индексе — {count}")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
