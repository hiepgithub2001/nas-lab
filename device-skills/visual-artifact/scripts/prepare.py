#!/usr/bin/env python3
"""Turn a rendered visual-explainer page into one that works as a claude.ai artifact.

  prepare.py PAGE.html [--env FILE]     writes PAGE.artifact.html beside it

Adds a bridge so the page follows the viewer's light/dark setting on claude.ai,
then checks the result. Exits 1 and writes nothing if anything is marked ✗.
Values of secrets found are never printed.
"""
import argparse
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

# What the artifact frame lets a page load. Everything else fails silently.
SCRIPT_HOSTS = {"cdnjs.cloudflare.com", "cdn.jsdelivr.net", "unpkg.com", "cdn.tailwindcss.com",
                "code.jquery.com", "cdn.plot.ly"}
STYLE_HOSTS = {"fonts.googleapis.com", "cdnjs.cloudflare.com", "cdn.jsdelivr.net", "unpkg.com"}
FONT_HOSTS = STYLE_HOSTS | {"fonts.gstatic.com"}

# The kit switches colours with prefers-color-scheme; claude.ai sets data-theme
# on the root instead. Rewriting the media conditions covers the kit's rules and
# the page's own alike.
BRIDGE = """<script data-artifact-theme>(() => {
  const root = document.documentElement, rules = [];
  const walk = (list) => { for (const r of list) {
    if (r.media && /prefers-color-scheme/.test(r.media.mediaText)) rules.push([r, r.media.mediaText]);
    if (r.cssRules) walk(r.cssRules);
  } };
  for (const s of document.styleSheets) { try { walk(s.cssRules); } catch { /* another site's stylesheet */ } }
  const apply = () => {
    const t = root.dataset.theme, forced = t === "dark" || t === "light";
    for (const [r, was] of rules) r.media.mediaText = !forced ? was : was.replace(
      /\\(prefers-color-scheme:\\s*(\\w+)\\)/g, (_, want) => want === t ? "(min-width: 0px)" : "(max-width: 0px)");
    root.style.colorScheme = forced ? t : "";
  };
  apply();
  new MutationObserver(apply).observe(root, { attributes: true, attributeFilter: ["data-theme"] });
})()</script>"""

PRIVATE = [
    ("a private network address", r"\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}(?:\.\d{1,3})?\b"),
    ("a Tailscale host name", r"\b[\w.-]+\.ts\.net\b"),
    ("an email address", r"\b[\w.+-]+@[\w-]+\.[a-z]{2,}\b"),
    ("a home folder path", r"/home/\w+"),
    ("a key or token", r"\b(?:sk-[\w-]{16,}|gh[pousr]_\w{20,}|AKIA\w{16}|eyJ[\w-]{20,}\.[\w-]+|[0-9a-f]{32,64})\b"),
]


def line(text, at):
    return text.count("\n", 0, at) + 1


def check(html, env):
    bad, warn = [], []
    if not re.match(r"\s*<!doctype html", html, re.I):
        bad.append("does not begin with <!doctype html>")
    if not re.search(r"<title>\s*\S", html):
        bad.append("no <title>")
    if not re.search(r'<meta name="claude:search" content="[^"]{40,600}"', html):
        bad.append('needs <meta name="claude:search" content="…"> after the title: 2-4 plain sentences, 40-600 characters')
    if len(html.encode()) > 16 * 1024 * 1024:
        bad.append("larger than 16 MiB")

    for tag in re.finditer(r"<(script|link|img|video|audio|source|iframe|object|embed)\b[^>]*>", html, re.I):
        name = tag[1].lower()
        url = re.search(r'\b(?:src|href|data)\s*=\s*["\']([^"\']+)', tag[0], re.I)
        if not url or url[1].startswith(("data:", "blob:", "#")):
            continue
        host = urlsplit(url[1]).netloc
        rel = (re.search(r'\brel\s*=\s*["\']([^"\']+)', tag[0], re.I) or [None, ""])[1]
        if name == "link" and rel != "stylesheet" and host:
            continue  # preconnect and the like load nothing
        allowed = {"script": SCRIPT_HOSTS, "link": STYLE_HOSTS}.get(name, set())
        if host not in allowed:
            bad.append(f"line {line(html, tag.start())}: <{name}> loads {url[1][:80]} — blocked; inline it")
    for m in re.finditer(r"(?:url\(|@import\s+)\s*[\"']?(https?://[^\"')\s]+)", html):
        if urlsplit(m[1]).netloc not in FONT_HOSTS:
            bad.append(f"line {line(html, m.start())}: CSS loads {m[1][:80]} — blocked; inline it")
    for pattern, why in ((r"\b(?:fetch|XMLHttpRequest|WebSocket|EventSource)\s*\(", "requests to other sites are blocked"),
                         (r"(?<![\w.])(?:alert|confirm|prompt)\s*\(", "dialogs do nothing"),
                         (r"\bwindow\.(?:print|open)\s*\(", "does not work in the frame"),
                         (r"<a\b[^>]*\sdownload\b", "downloads are blocked; offer a Copy button")):
        for m in re.finditer(pattern, html):
            warn.append(f"line {line(html, m.start())}: {m[0][:30]} — {why}")

    # Private details. Data URIs and SVG path data only produce false matches.
    text = re.sub(r'data:[^"\')]+', lambda m: "\n" * m[0].count("\n"), html)
    for what, pattern in PRIVATE:
        for m in re.finditer(pattern, text, re.I if "email" in what else 0):
            bad.append(f"line {line(text, m.start())}: contains {what}")
    if env.exists():
        for row in env.read_text().splitlines():
            key, eq, value = row.partition("=")
            value = value.strip().strip("\"'")
            if eq and re.search(r"KEY|TOKEN|PASS|SECRET", key, re.I) and len(value) >= 8 and value in html:
                bad.append(f"contains the value of {key.strip()} from {env.name}")
    return list(dict.fromkeys(bad)), list(dict.fromkeys(warn))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("page", type=Path)
    ap.add_argument("--env", type=Path, default=Path(".env"))
    a = ap.parse_args()
    if a.page.name.endswith((".src.html", ".artifact.html")):
        sys.exit("give the rendered PAGE.html, not its source or an earlier result")
    html = a.page.read_text()
    bad, warn = check(html, a.env)
    for w in warn:
        print("!", w)
    for b in bad:
        print("✗", b)
    if bad:
        sys.exit(f"{len(bad)} problem(s); nothing written. Fix the .src.html and render again.")
    if "data-artifact-theme" not in html:
        html = html.replace("</head>", BRIDGE + "\n</head>", 1)
    out = a.page.with_suffix(".artifact.html")
    out.write_text(html)
    print("✓", out, f"{len(html.encode()) // 1024} KB")


if __name__ == "__main__":
    main()
