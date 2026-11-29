"""Real data never enters the repository (NFR-02).

1. No file under ``data/`` is in git, and ``data/`` is git-ignored.
2. No file in the repository (tracked, or new and not ignored) contains a word from a deny-list of
   real names. The deny-list is private, so it is kept OUTSIDE the repository: the file named by
   ``FINEX_DENYLIST``, else ``~/.finance_explorer/denylist.txt``. One word or name per line,
   ``#`` starts a comment; matching ignores case and accents, whole words only. The test is
   skipped when the deny-list is absent.

   A line ``!<path or glob>`` accepts known hits in that file (e.g. one already in git history
   that is not to be edited): they are reported as warnings instead of failures.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import unicodedata
import warnings
import zipfile
from fnmatch import fnmatch
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def git(*args: str) -> list[str]:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    res = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False)
    if res.returncode != 0:
        pytest.skip(f"not a git repository ({res.stderr.strip()})")
    return [line for line in res.stdout.splitlines() if line]


def repo_files() -> list[str]:
    """Tracked files plus new files git would pick up (not ignored)."""
    return sorted(set(git("ls-files", "-z")[0].split("\0") if git("ls-files", "-z") else [])
                  | set(git("ls-files", "--others", "--exclude-standard")))  # fmt: skip


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def text_of(path: Path) -> str:
    if path.suffix.lower() in {".docx", ".xlsx", ".pptx"}:
        with zipfile.ZipFile(path) as z:
            parts = [z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.endswith(".xml")]
        return re.sub(r"<[^>]+>", " ", " ".join(parts))
    return path.read_bytes().decode("utf-8", "ignore")


def denylist_path() -> Path:
    return Path(os.environ.get("FINEX_DENYLIST") or Path.home() / ".finance_explorer" / "denylist.txt")


def test_no_data_files_in_git() -> None:
    tracked = [f for f in repo_files() if f.replace("\\", "/").startswith("data/")]
    assert tracked == [], f"files under data/ are in the repository: {tracked}"
    assert git("check-ignore", "data/anything.csv") == ["data/anything.csv"], "data/ must be git-ignored"


def test_no_real_names_in_the_repository() -> None:
    path = denylist_path()
    if not path.is_file():
        pytest.skip(f"no deny-list at {path} (set FINEX_DENYLIST to use one)")
    assert ROOT not in path.resolve().parents, "the deny-list must be kept outside the repository"
    entries = [w.split("#")[0].strip() for w in path.read_text(encoding="utf-8").splitlines()]
    accepted = [e[1:].strip() for e in entries if e.startswith("!")]
    words = {fold(e) for e in entries if e and not e.startswith("!")}
    if not words:
        pytest.skip("the deny-list is empty")
    alternatives = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    pattern = re.compile(rf"(?<!\w)({alternatives})(?!\w)")
    hits, known = [], []
    for name in repo_files():
        f = ROOT / name
        if not f.is_file():
            continue
        for n, line in enumerate(fold(text_of(f)).splitlines(), 1):
            for m in pattern.finditer(line):
                (known if any(fnmatch(name, a) for a in accepted) else hits).append(f"{name}:{n}: {m.group(1)}")
    if known:
        files = sorted({k.split(":")[0] for k in known})
        warnings.warn(f"{len(known)} deny-listed words in accepted files: {files}", stacklevel=1)
    assert hits == [], f"{len(hits)} deny-listed words in the repository:\n" + "\n".join(hits[:50])
