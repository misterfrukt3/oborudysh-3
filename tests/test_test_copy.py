from pathlib import Path

import pytest

from tools.test_copy import FILES, SOURCES, snapshot


@pytest.fixture
def tree(tmp_path):
    root = tmp_path.resolve()
    for folder in (*SOURCES, "tmp", "var", ".venv", "node_modules", ".cache/browsers", "dist-pilot"):
        (root / folder).mkdir(parents=True)
    for name in FILES:
        (root / name).write_text(name)
    (root / "test.sh").chmod(0o700)
    (root / "web/public").mkdir()
    return root


def test_stand_inputs_are_independent_and_only_dependencies_are_shared(tree):
    files = (
        "web/public/item.webp",
        "web/main.tsx",
        "tests/flow.mjs",
        "app/store.py",
        "docs/guide/index.html",
    )
    excluded = (
        "dist-pilot/index.html",
        "var/telegram-test.sqlite",
        "var/connected.json",
        "app/old.sqlite",
        "docs/guide/phone-01.png",
        "web/.local.json",
    )
    for name in files + excluded:
        (tree / name).write_text(name)
    target = snapshot(tree)
    assert target.parent == tree / "tmp" and not (target / "var").exists()
    for name in (*FILES, *files):
        assert (target / name).read_text() == name
        assert not (target / name).samefile(tree / name)
    assert (target / "test.sh").stat().st_mode & 0o100
    for name in excluded:
        assert not (target / name).exists()
    for name in (".venv", "node_modules", ".cache/browsers"):
        assert (target / name).resolve() == tree / name
    assert snapshot(tree) != target


@pytest.mark.parametrize("name", ["web/public/a.ts", "test.sh", "tmp"])
def test_test_copy_wont_follow_source_or_output_links(tree, name):
    path: Path = tree / name
    if path.is_dir():
        path.rmdir()
    else:
        path.unlink(missing_ok=True)
    path.symlink_to(tree / "var" if name == "tmp" else tree / "package.json")
    with pytest.raises(ValueError):
        snapshot(tree)
    assert not list((tree / "var").iterdir())
