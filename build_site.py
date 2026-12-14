#!/usr/bin/env python3

import argparse
import html
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parent
DIGEST_FILENAME_RE = re.compile(r"^habr-weekly-(\d{4}-\d{2}-\d{2})\.md$")
MONTHS_RU = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)

STYLES = """\
:root {
  color-scheme: light;
  --bg: #ffffff;
  --surface: #f6f8fa;
  --text: #1f2328;
  --muted: #59636e;
  --border: #d1d9e0;
  --accent: #0969da;
  --code-bg: #eff1f3;
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --bg: #0d1117;
  --surface: #161b22;
  --text: #e6edf3;
  --muted: #9198a1;
  --border: #30363d;
  --accent: #4493f8;
  --code-bg: #1c2128;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme]) {
    color-scheme: dark;
    --bg: #0d1117;
    --surface: #161b22;
    --text: #e6edf3;
    --muted: #9198a1;
    --border: #30363d;
    --accent: #4493f8;
    --code-bg: #1c2128;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font: 16px/1.7 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans", Arial, sans-serif;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
.topbar {
  position: sticky;
  top: 0;
  z-index: 10;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
}
.topbar-inner {
  max-width: 860px;
  margin: 0 auto;
  padding: 10px 20px;
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.brand { font-weight: 600; color: var(--text); margin-right: auto; }
.topbar select, .theme-toggle {
  background: var(--bg);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 4px 8px;
  font: inherit;
  font-size: 14px;
  cursor: pointer;
}
main { max-width: 760px; margin: 0 auto; padding: 32px 20px 64px; }
h1 { font-size: 1.9rem; line-height: 1.3; margin: 0 0 24px; }
h2 {
  font-size: 1.35rem;
  margin: 40px 0 16px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--border);
}
h3 { font-size: 1.15rem; line-height: 1.4; margin: 28px 0 8px; }
p { margin: 0 0 16px; }
code {
  background: var(--code-bg);
  padding: 2px 5px;
  border-radius: 4px;
  font-size: 0.92em;
}
pre {
  background: var(--code-bg);
  padding: 12px 16px;
  border-radius: 6px;
  overflow-x: auto;
}
pre code { background: none; padding: 0; }
.issue-nav {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  margin-top: 48px;
  padding-top: 20px;
  border-top: 1px solid var(--border);
  font-size: 15px;
}
.archive-list { list-style: none; padding: 0; margin: 0; }
.archive-list li {
  padding: 16px 0;
  border-bottom: 1px solid var(--border);
}
.archive-date { font-size: 1.15rem; font-weight: 600; }
.archive-meta { color: var(--muted); font-size: 14px; margin-top: 4px; }
.empty { color: var(--muted); }
"""

THEME_SCRIPT = """\
(function () {
  var saved = localStorage.getItem("theme");
  if (saved) document.documentElement.setAttribute("data-theme", saved);
  window.toggleTheme = function () {
    var root = document.documentElement;
    var dark = root.getAttribute("data-theme")
      ? root.getAttribute("data-theme") === "dark"
      : window.matchMedia("(prefers-color-scheme: dark)").matches;
    var next = dark ? "light" : "dark";
    root.setAttribute("data-theme", next);
    localStorage.setItem("theme", next);
  };
})();
"""


@dataclass(frozen=True)
class Digest:
    date: date
    title: str
    hubs: list[str]
    article_count: int
    markdown: str


def format_date(value: date) -> str:
    return f"{value.day} {MONTHS_RU[value.month - 1]} {value.year} г."


def slugify(value: str) -> str:
    slug = re.sub(r"[^\w\s-]", "", value.lower())
    slug = re.sub(r"[\s_]+", "-", slug).strip("-")
    return slug or "section"


def render_markdown(md: MarkdownIt, text: str) -> str:
    tokens = md.parse(text)
    seen: dict[str, int] = {}
    for index, token in enumerate(tokens):
        if token.type != "heading_open" or index + 1 >= len(tokens):
            continue
        inline = tokens[index + 1]
        if inline.type != "inline":
            continue
        base = slugify(inline.content)
        count = seen.get(base, 0)
        seen[base] = count + 1
        token.attrSet("id", base if count == 0 else f"{base}-{count}")
    return md.renderer.render(tokens, md.options, {})


def load_digests(digest_dir: Path) -> list[Digest]:
    if not digest_dir.is_dir():
        return []
    digests = []
    for path in digest_dir.iterdir():
        match = DIGEST_FILENAME_RE.match(path.name)
        if not match:
            continue
        try:
            parsed_date = date.fromisoformat(match.group(1))
        except ValueError as error:
            raise ValueError(f"Некорректная дата в имени файла {path.name}") from error
        text = path.read_text(encoding="utf-8")
        title = next(
            (line[2:].strip() for line in text.splitlines() if line.startswith("# ")),
            "Лучшие статьи Хабра за неделю",
        )
        hubs = [line[3:].strip() for line in text.splitlines() if line.startswith("## ")]
        article_count = sum(1 for line in text.splitlines() if line.startswith("### "))
        digests.append(Digest(parsed_date, title, hubs, article_count, text))
    return sorted(digests, key=lambda item: item.date, reverse=True)


def issue_url(digest: Digest, prefix: str) -> str:
    return f"{prefix}digests/{digest.date.isoformat()}.html"


def page_shell(title: str, prefix: str, digests: list[Digest], current: Digest | None, content: str) -> str:
    options = ['<option value="">Перейти к выпуску…</option>']
    for item in digests:
        selected = " selected" if current and item.date == current.date else ""
        options.append(
            f'<option value="{html.escape(issue_url(item, prefix))}"{selected}>'
            f"{html.escape(format_date(item.date))}</option>"
        )
    picker = (
        f'<select aria-label="Выбрать выпуск" onchange="if(this.value) location.href=this.value">'
        f"{''.join(options)}</select>"
        if digests
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<link rel="stylesheet" href="{prefix}style.css">
<script>{THEME_SCRIPT}</script>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <a class="brand" href="{prefix}index.html">Дайджест Хабра</a>
    <a href="{prefix}index.html">Последний выпуск</a>
    <a href="{prefix}archive.html">Архив</a>
    {picker}
    <button class="theme-toggle" type="button" onclick="toggleTheme()" aria-label="Переключить тему">◐</button>
  </div>
</header>
<main>
{content}
</main>
</body>
</html>
"""


def issue_nav(previous: Digest | None, following: Digest | None, prefix: str) -> str:
    prev_link = (
        f'<a href="{html.escape(issue_url(previous, prefix))}">← {html.escape(format_date(previous.date))}</a>'
        if previous
        else "<span></span>"
    )
    next_link = (
        f'<a href="{html.escape(issue_url(following, prefix))}">{html.escape(format_date(following.date))} →</a>'
        if following
        else "<span></span>"
    )
    return f'<nav class="issue-nav">{prev_link}{next_link}</nav>'


def render_issue_page(
    md: MarkdownIt, digests: list[Digest], index: int, prefix: str
) -> tuple[str, str]:
    current = digests[index]
    previous = digests[index + 1] if index + 1 < len(digests) else None
    following = digests[index - 1] if index > 0 else None
    body = render_markdown(md, current.markdown)
    content = f"{body}\n{issue_nav(previous, following, prefix)}"
    return current.title, page_shell(current.title, prefix, digests, current, content)


def render_archive(digests: list[Digest]) -> str:
    if not digests:
        return '<h1>Архив выпусков</h1><p class="empty">Дайджестов пока нет.</p>'
    items = []
    for item in digests:
        url = issue_url(item, "")
        hubs = ", ".join(html.escape(hub) for hub in item.hubs)
        articles = f"{item.article_count} статей" if item.article_count else "нет статей"
        items.append(
            f'<li><a class="archive-date" href="{html.escape(url)}">{html.escape(format_date(item.date))}</a>'
            f'<div class="archive-meta">{articles} · {hubs}</div></li>'
        )
    return f'<h1>Архив выпусков</h1>\n<ul class="archive-list">{"".join(items)}</ul>'


def build_site(digest_dir: Path, output_dir: Path) -> int:
    md = MarkdownIt("commonmark").enable("table")
    digests = load_digests(digest_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "style.css").write_text(STYLES, encoding="utf-8")

    if digests:
        _, index_html = render_issue_page(md, digests, 0, "")
    else:
        empty = '<h1>Дайджест Хабра</h1><p class="empty">Дайджестов пока нет.</p>'
        index_html = page_shell("Дайджест Хабра", "", [], None, empty)
    (output_dir / "index.html").write_text(index_html, encoding="utf-8")
    (output_dir / "archive.html").write_text(
        page_shell("Архив выпусков", "", digests, None, render_archive(digests)),
        encoding="utf-8",
    )

    issues_dir = output_dir / "digests"
    if issues_dir.exists():
        for stale in issues_dir.glob("*.html"):
            stale.unlink()
    if digests:
        issues_dir.mkdir(parents=True, exist_ok=True)
        for index in range(len(digests)):
            _, issue_html = render_issue_page(md, digests, index, "../")
            (issues_dir / f"{digests[index].date.isoformat()}.html").write_text(issue_html, encoding="utf-8")
    return len(digests)


def main() -> None:
    parser = argparse.ArgumentParser(description="Собирает статический сайт из Markdown-дайджестов.")
    parser.add_argument("--digests", type=Path, default=ROOT / "digests", help="Папка с Markdown-дайджестами")
    parser.add_argument("--output", type=Path, default=ROOT / "site", help="Папка для готового сайта")
    args = parser.parse_args()

    count = build_site(args.digests, args.output)
    print(f"Сайт собран в {args.output} (выпусков: {count})", flush=True)


if __name__ == "__main__":
    main()
