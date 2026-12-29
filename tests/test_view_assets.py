"""The compiled screen is committed: it must match its sources and load nothing from elsewhere."""

import hashlib
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WEB = REPO / "web"
STATIC = REPO / "src" / "ddocgraph" / "view" / "static"
SINGLE = ("index.html", "package.json", "package-lock.json", "tsconfig.json", "vite.config.ts")


def source_hash() -> str:
    """The same sum as web/scripts/stamp.mjs."""
    files = [WEB / name for name in SINGLE]
    files += [p for p in (WEB / "public").rglob("*") if p.is_file()]
    files += [p for p in (WEB / "src").rglob("*") if p.is_file() and ".test." not in p.name]
    named = {p.relative_to(WEB).as_posix(): p for p in files if p.name != ".DS_Store"}
    total = hashlib.sha256()
    for name in sorted(named, key=lambda n: n.encode("utf-8")):
        content = named[name].read_bytes()
        if not name.endswith(".png"):
            content = content.replace(b"\r\n", b"\n")
        total.update(name.encode("utf-8") + b"\0" + content + b"\0")
    return total.hexdigest()


def test_the_compiled_screen_matches_its_sources():
    stamp = STATIC / "source.sha256"
    built = stamp.read_text(encoding="utf-8").strip() if stamp.is_file() else None
    assert built == source_hash(), "the compiled screen is out of date: run npm --prefix web run build"


def test_the_page_loads_nothing_from_another_origin():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    styles = [p.read_text(encoding="utf-8") for p in STATIC.rglob("*.css")]
    assert styles
    for text in (page, *styles):
        assert not re.search(r"https?://|(?:src|href)=\"//|url\([\"']?//", text)


def test_nothing_in_the_page_is_refused_by_the_content_security_policy():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"<style|<script(?![^>]*\bsrc=)|\sstyle=|\son\w+=", page)
    assert not any("data:" in p.read_text(encoding="utf-8") for p in STATIC.rglob("*.css"))


def test_the_licences_of_what_is_bundled_are_included():
    text = "\n".join(p.read_text(encoding="utf-8") for p in STATIC.rglob("*") if "licen" in p.name.lower())
    assert "react" in text and "MIT" in text
    for font in ("DM Sans", "Inter", "JetBrains Mono"):
        assert font in text
    assert "SIL OPEN FONT LICENSE" in text.upper()
