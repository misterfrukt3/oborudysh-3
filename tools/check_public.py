"""Check the staged tree, including file names, without printing matched data."""

import argparse
import hashlib
import json
import re
import struct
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


def index_files():
    paths = git("ls-files", "-s", "-z").decode().split("\0")
    for line in filter(None, paths):
        info, path = line.split("\t", 1)
        mode, digest, stage = info.split()
        yield path, mode if stage == "0" else "conflict", digest


def histories(images):
    for commit in git("rev-list", "--all").splitlines():
        # Inspect the exact full tree of every revision, including deleted paths.
        entries = git("ls-tree", "-r", "-z", commit.decode()).decode().split("\0")
        tree = {}
        for record in filter(None, entries):
            meta, path = record.split("\t", 1)
            mode, _, digest = meta.split()
            tree[path] = (mode, digest)
        manifest = tree.get("tools/approved-images.json", ("", None))[1]
        for path, (mode, digest) in tree.items():
            if path.lower().endswith(".png"):
                images.setdefault((path, mode, digest), set()).add(manifest)
            yield path, mode, digest
        yield "commit/" + commit.decode()[:12], "100644", commit.decode()


def content(keys):
    ids = sorted(set(keys))
    batch = subprocess.run(
        ["git", "cat-file", "--batch"],
        input="".join(k + "\n" for k in ids).encode(),
        capture_output=True,
        check=True,
    )
    pos = 0
    for oid in ids:
        end = batch.stdout.index(b"\n", pos)
        key, kind, length = batch.stdout[pos:end].split()
        if key.decode() != oid or kind not in {b"blob", b"commit"}:
            raise SystemExit("Некорректный объект Git")
        pos = end + int(length) + 2
        yield oid, batch.stdout[end + 1 : pos - 1]


def allowed_capture(path, data, approved):
    # Every public screenshot must come from the clean, unbranded demo.
    # No wildcards for hashes, unreviewed output or local /guide/ captures.
    match = re.fullmatch(r"docs/guide/public/(pilot-)?(desktop|phone)-(0[1-9]|1[0-4])\.png", path)
    if not match or (not match[1] and int(match[3]) > 12):
        return False
    if len(data) < 24 or len(data) > 1500000 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    expected = (390, 844) if match[2] == "phone" else (1366, 840 if match[1] else 800)
    return struct.unpack(">II", data[16:24]) == expected and hashlib.sha256(
        data
    ).hexdigest() == approved.get(path)


def problems(path, mode, data, approved):
    if mode not in {"100644", "100755"} or ".." in PurePosixPath(path).parts:
        return ["тип файла"]
    if allowed_capture(path, data, approved):
        return []
    if DENY.search(path):
        return ["файл исключён из открытой поставки"]
    if b"\x00" in data or len(data) > 2000000:
        return ["проверь формат"]
    return [label for label, pat in PATTERNS.items() if re.search(pat, data, re.I)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--history", action="store_true", help="Дополнительно проверить все локальные ревизии"
    )
    args = parser.parse_args()
    staged = set(index_files())
    images = {}
    files = staged | set(histories(images)) if args.history else staged
    data = dict(content(k for _, _, k in files))
    manifest = next((k for p, _, k in staged if p == "tools/approved-images.json"), None)
    manifests = {k: json.loads(data[k]) for p, _, k in files if p == "tools/approved-images.json"}
    failed = False
    for path, mode, oid in sorted(files):
        # A refreshed gallery may replace a PNG. Every old version still needs the
        # exact digest approved in its own tree. The index must match today's list.
        entry = (path, mode, oid)
        required = images.get(entry, set()).copy()
        if entry in staged or not required:
            required.add(manifest)
        findings = sorted(
            {
                issue
                for ref in required
                for issue in problems(path, mode, data[oid], manifests.get(ref, {}))
            }
        )
        if findings:
            print(path, "—", ", ".join(findings))
            failed = True
    print(f"Проверено файлов в индексе — {len(staged)}")
    if args.history:
        print(f"Проверено версий файлов и коммитов — {len(files)}")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
