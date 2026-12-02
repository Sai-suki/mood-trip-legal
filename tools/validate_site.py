#!/usr/bin/env python3
"""Static validation for the mood-trip legal site.

Pure standard library only (html.parser, urllib.parse). No third-party deps.

Checks:
  * each page (index / privacy / support) is readable and parses without error
  * every page has a non-empty <title>, a non-empty <html lang="...">,
    and a viewport <meta> whose content contains "width=device-width"
  * every page contains its key content markers
  * footer string "mood-trip · Last updated 2026-12-02" present on every page
  * no "moodtrip.app" string appears anywhere in any page
  * no empty href ("" / "#" / whitespace-only)
  * every internal relative link target file exists
  * every #anchor resolves to an id in the target page
  * every local static resource (stylesheet / script / img) exists on disk
  * no external script/link/font dependencies (http(s) or //)

Exit code 0 = all pass (prints PASS), non-0 = failures (prints clear reasons).
"""
import os
import sys
from html.parser import HTMLParser
from urllib.parse import urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = ["index.html", "privacy.html", "support.html"]
FOOTER = "mood-trip · Last updated 2026-12-02"
FORBIDDEN = "moodtrip.app"

# Key content that must be present on each page (substring match on page text).
KEY_CONTENT = {
    "index.html": [
        "把旅程留在本机",
        "隐私政策 · Privacy Policy",
        "支持中心 · Support",
    ],
    "privacy.html": [
        "隐私政策 · Privacy Policy",
        "默认只存本机",
        "iCloud 同步",
        "健康数据",
    ],
    "support.html": [
        "支持中心 · Support",
        "需要注册账号吗",
        "iCloud 同步",
    ],
}

# Void / self-closing elements that HTMLParser reports via handle_startendtag.
ASSET_ATTRS = (("link", "href"), ("script", "src"), ("img", "src"), ("source", "src"))

errors = []
checks = 0


def fail(msg):
    errors.append(msg)


def norm(s):
    return " ".join((s or "").split())


class DocParser(HTMLParser):
    """Collect structural info from a single HTML document."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lang = ""
        self.titles = []
        self.text_parts = []
        self.metas = []
        self.links = []          # list of {"href": str|None, "text": str}
        self.ids = set()
        self.assets = []         # list of (tag, url)
        self._in_title = False
        self._in_skip = 0        # inside <script>/<style> — skip their text
        self._a_open = []        # stack of indices into self.links

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs, self_closing=False)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, self_closing=True)

    def _start(self, tag, attrs, self_closing):
        d = {}
        for k, v in attrs:
            # keep the first occurrence; value may be None for bare attrs
            if k not in d:
                d[k] = v

        if tag == "html":
            self.lang = (d.get("lang") or "").strip()

        if tag == "title":
            self._in_title = True

        if tag in ("script", "style"):
            self._in_skip += 1

        if tag == "meta":
            self.metas.append(d)

        _id = d.get("id")
        if _id is not None and _id.strip():
            self.ids.add(_id.strip())

        if tag == "a":
            self.links.append({"href": d.get("href"), "text": ""})
            self._a_open.append(len(self.links) - 1)

        for atag, attr in ASSET_ATTRS:
            if tag == atag and d.get(attr) is not None:
                self.assets.append((tag, d.get(attr)))

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in ("script", "style") and self._in_skip > 0:
            self._in_skip -= 1
        if tag == "a" and self._a_open:
            self._a_open.pop()

    def handle_data(self, data):
        if self._in_title:
            self.titles.append(data)
        if self._in_skip == 0:
            self.text_parts.append(data)
        if self._a_open:
            self.links[self._a_open[-1]]["text"] += data

    # -- convenience accessors -------------------------------------------
    def title(self):
        return norm(" ".join(self.titles))

    def full_text(self):
        return norm(" ".join(self.text_parts))

    def viewport(self):
        for m in self.metas:
            if (m.get("name") or "").strip().lower() == "viewport":
                return (m.get("content") or "").strip()
        return None


def parse_file(path):
    with open(path, "r", encoding="utf-8") as fh:
        source = fh.read()
    parser = DocParser()
    parser.feed(source)
    parser.close()
    return parser, source


def main():
    global checks

    docs = {}       # page -> DocParser
    sources = {}    # page -> raw source text

    # ---- load & parse ---------------------------------------------------
    for page in PAGES:
        p = os.path.join(ROOT, page)
        if not os.path.exists(p):
            fail(f"{page}: file missing")
            continue
        try:
            parser, source = parse_file(p)
        except Exception as exc:
            fail(f"{page}: HTML parse error -> {exc}")
            continue
        if not source.strip():
            fail(f"{page}: file is empty")
            continue
        docs[page] = parser
        sources[page] = source

    # ---- per-page structural checks ------------------------------------
    for page in PAGES:
        doc = docs.get(page)
        if doc is None:
            continue

        # title non-empty
        checks += 1
        if not doc.title():
            fail(f"{page}: missing/empty <title>")

        # html lang non-empty
        checks += 1
        if not doc.lang:
            fail(f"{page}: <html> has no non-empty lang attribute")

        # viewport meta with width=device-width
        checks += 1
        vp = doc.viewport()
        if not vp or "width=device-width" not in vp:
            fail(f"{page}: missing/incomplete viewport meta")

        # footer string
        checks += 1
        if FOOTER not in doc.full_text():
            fail(f"{page}: footer string not found: {FOOTER!r}")

        # key content markers
        for marker in KEY_CONTENT.get(page, []):
            checks += 1
            if marker not in doc.full_text():
                fail(f"{page}: key content missing: {marker!r}")

        # forbidden string anywhere in raw source
        checks += 1
        if FORBIDDEN in sources.get(page, ""):
            fail(f"{page}: contains forbidden {FORBIDDEN!r}")

    # ---- link + anchor checks ------------------------------------------
    id_cache = {page: set(doc.ids) for page, doc in docs.items()}

    for page in PAGES:
        doc = docs.get(page)
        if doc is None:
            continue
        for link in doc.links:
            checks += 1
            href = link["href"]
            label = norm(link["text"])[:40]
            if href is None:
                fail(f"{page}: <a> without href: {label!r}")
                continue
            h = href.strip()
            if h == "" or h == "#":
                fail(f"{page}: empty href on <a>: {label!r}")
                continue
            parts = urlsplit(h)
            scheme = parts.scheme.lower()
            if scheme in ("mailto", "tel"):
                continue
            if scheme in ("http", "https"):
                fail(f"{page}: external http(s) link not allowed: {h}")
                continue
            if scheme:
                continue
            path, frag = parts.path, parts.fragment
            target = page
            if path:
                target = os.path.normpath(os.path.join(os.path.dirname(page), path))
                if not os.path.exists(os.path.join(ROOT, target)):
                    fail(f"{page}: broken link target file -> {h}")
                    continue
            if frag:
                if frag not in id_cache.get(target, set()):
                    fail(f"{page}: broken #anchor -> {h} (no id='{frag}' in {target})")

    # ---- static resources: existence + no external deps ----------------
    for page in PAGES:
        doc = docs.get(page)
        if doc is None:
            continue
        for tag, url in doc.assets:
            checks += 1
            val = (url or "").strip()
            if val.startswith("http://") or val.startswith("https://") or val.startswith("//"):
                fail(f"{page}: external {tag} dependency -> {val}")
                continue
            if not val or val.startswith("data:") or val.startswith("mailto:"):
                continue
            # local static asset: strip query/fragment, resolve, must exist
            local = urlsplit(val).path
            if not local:
                continue
            target = os.path.normpath(os.path.join(os.path.dirname(page), local))
            if not os.path.exists(os.path.join(ROOT, target)):
                fail(f"{page}: missing static resource -> {val}")

    # ---- report ---------------------------------------------------------
    print("=" * 60)
    print(f"HTML validation — {len(PAGES)} pages, {checks} checks")
    print("=" * 60)
    if errors:
        for e in errors:
            print("  FAIL:", e)
        print(f"\nRESULT fail={len(errors)} checks={checks}")
        return 1
    for page in PAGES:
        print(f"  OK  {page:14s} title/lang/viewport/key-content/footer OK, links+assets resolve")
    print(f"\nRESULT ok={checks} fail=0 checks={checks}")
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
