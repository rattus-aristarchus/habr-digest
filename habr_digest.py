#!/usr/bin/env python3

import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import requests
import trafilatura
from openai import OpenAI
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parent
HUBS_FILE = ROOT / "hubs.txt"
DIGEST_DIR = ROOT / "digests"
HABR_BASE_URL = "https://habr.com"
REQUEST_TIMEOUT = (10, 45)
REQUEST_DELAY = 1.0
MAX_ARTICLE_CHARS = 40_000
MOSCOW_TZ = timezone(timedelta(hours=3))

PROMPT = """Ты — редактор технического дайджеста. Сделай выжимку статьи на русском языке объёмом 180–220 слов.

Сохрани главную идею, наиболее важные факты, шаги, цифры и ограничения. Пиши самодостаточно: читателю не должна быть нужна исходная статья для понимания основного содержания. Не добавляй факты и оценки, которых нет в тексте. Верни только выжимку, без заголовка и предисловий."""


@dataclass(frozen=True)
class Hub:
    slug: str
    name: str


@dataclass(frozen=True)
class Article:
    title: str
    author: str
    published: str
    url: str


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def parse_hubs(text: str, source: str) -> list[Hub]:
    hubs = []
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        slug, separator, name = line.partition("|")
        slug = slug.strip()
        name = name.strip()
        if not separator or not slug or not name:
            raise ValueError(f"{source}:{line_number}: ожидается формат 'slug | Название хаба'")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", slug):
            raise ValueError(f"{source}:{line_number}: некорректный slug хаба: {slug!r}")
        hubs.append(Hub(slug=slug, name=name))
    if not hubs:
        raise ValueError(f"В {source} не указано ни одного хаба")
    return hubs


def load_hubs() -> list[Hub]:
    env_value = os.environ.get("HABR_HUBS", "")
    if env_value.strip():
        return parse_hubs(env_value, "HABR_HUBS")
    return parse_hubs(HUBS_FILE.read_text(encoding="utf-8"), str(HUBS_FILE))


def create_http_session() -> requests.Session:
    retries = Retry(
        total=2,
        backoff_factor=1,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
    )
    session = requests.Session()
    session.headers.update({"User-Agent": "habr-weekly-digest/1.0"})
    session.mount("https://", HTTPAdapter(max_retries=retries))
    session.mount("http://", HTTPAdapter(max_retries=retries))
    return session


def fetch(session: requests.Session, url: str) -> requests.Response:
    try:
        response = session.get(url, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        return response
    finally:
        time.sleep(REQUEST_DELAY)


def canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ValueError(f"Некорректная ссылка на статью: {url!r}")
    query = urlencode(
        [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
         if not key.lower().startswith("utm_")]
    )
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def entry_date(entry: feedparser.FeedParserDict) -> str:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return "дата не указана"
    return f"{parsed.tm_year:04d}-{parsed.tm_mon:02d}-{parsed.tm_mday:02d}"


def one_line(value: object, fallback: str) -> str:
    text = " ".join(str(value or "").split())
    return text or fallback


def parse_entry(entry: feedparser.FeedParserDict) -> Article:
    url = entry.get("guid") or entry.get("link")
    if not url:
        raise ValueError("В записи RSS отсутствует ссылка на статью")
    return Article(
        title=one_line(entry.get("title"), "Без названия"),
        author=one_line(entry.get("author"), "автор не указан"),
        published=entry_date(entry),
        url=canonical_url(url),
    )


def limit_article_text(text: str) -> str:
    if len(text) <= MAX_ARTICLE_CHARS:
        return text
    boundary = text.rfind("\n\n", 0, MAX_ARTICLE_CHARS)
    if boundary < MAX_ARTICLE_CHARS // 2:
        boundary = text.rfind(" ", 0, MAX_ARTICLE_CHARS)
    if boundary <= 0:
        boundary = MAX_ARTICLE_CHARS
    return (
        text[:boundary].rstrip()
        + "\n\n[Остальной текст статьи опущен из-за ограничения объёма входных данных.]"
    )


def summarize(client: OpenAI, model: str, article: Article, text: str, disable_thinking: bool = False) -> str:
    extra_body = {"thinking": {"type": "disabled"}} if disable_thinking else None
    response = client.chat.completions.create(
        model=model,
        temperature=0.2,
        messages=[
            {"role": "system", "content": PROMPT},
            {
                "role": "user",
                "content": f"Название статьи: {article.title}\n\n{limit_article_text(text)}",
            },
        ],
        extra_body=extra_body,
    )
    content = response.choices[0].message.content
    if not content or not content.strip():
        raise ValueError("LLM вернула пустую выжимку")
    return content.strip()


def error_message(error: Exception) -> str:
    details = one_line(str(error), "без подробностей")
    return f"{type(error).__name__}: {details[:500]}"


def build_digest(
    client: OpenAI, model: str, hubs: list[Hub], disable_thinking: bool = False
) -> str:
    session = create_http_session()
    article_results: dict[str, str] = {}
    lines = ["# Лучшие статьи Хабра за неделю", ""]

    for hub in hubs:
        print(f"Обработка хаба {hub.slug}", flush=True)
        lines.extend([f"## {hub.name}", ""])
        feed_url = f"{HABR_BASE_URL}/ru/rss/hubs/{hub.slug}/articles/top/weekly/?fl=ru"
        try:
            response = fetch(session, feed_url)
            feed = feedparser.parse(response.content)
            if feed.bozo and not feed.entries:
                raise ValueError(f"Не удалось разобрать RSS: {feed.bozo_exception}")
            entries = feed.entries[:5]
        except Exception as error:
            print(f"Ошибка хаба {hub.slug}: {error_message(error)}", flush=True)
            lines.extend([f"**Ошибка загрузки хаба:** {error_message(error)}", ""])
            continue

        if not entries:
            lines.extend(["В недельной ленте нет статей.", ""])

        for position, entry in enumerate(entries, start=1):
            try:
                article = parse_entry(entry)
            except Exception as error:
                lines.extend([
                    f"### Статья {position}",
                    "",
                    f"**Ошибка обработки записи RSS:** {error_message(error)}",
                    "",
                ])
                continue

            print(f"  {position}. {article.title}", flush=True)
            if article.url not in article_results:
                try:
                    response = fetch(session, article.url)
                    text = trafilatura.extract(
                        response.text,
                        url=article.url,
                        include_comments=False,
                        include_tables=True,
                    )
                    if not text or not text.strip():
                        raise ValueError("Trafilatura не смогла извлечь текст статьи")
                    article_results[article.url] = summarize(
                        client, model, article, text, disable_thinking=disable_thinking
                    )
                except Exception as error:
                    print(f"    Ошибка: {error_message(error)}", flush=True)
                    article_results[article.url] = (
                        f"**Не удалось подготовить выжимку:** {error_message(error)}"
                    )

            lines.extend([
                f"### {article.title}",
                f"{article.author} · {article.published} · [Оригинал]({article.url})",
                "",
                article_results[article.url],
                "",
            ])

    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    model = os.environ.get("LLM_MODEL", "").strip()
    if not api_key:
        raise SystemExit("Не задана переменная окружения LLM_API_KEY")
    if not model:
        raise SystemExit("Не задана переменная окружения LLM_MODEL")

    client_options = {"api_key": api_key, "timeout": 90.0, "max_retries": 2}
    base_url = os.environ.get("LLM_BASE_URL", "").strip()
    if base_url:
        client_options["base_url"] = base_url
    client = OpenAI(**client_options)

    digest = build_digest(
        client, model, load_hubs(), disable_thinking=env_flag("LLM_DISABLE_THINKING")
    )
    date = datetime.now(MOSCOW_TZ).date().isoformat()
    DIGEST_DIR.mkdir(parents=True, exist_ok=True)
    output_path = DIGEST_DIR / f"habr-weekly-{date}.md"
    output_path.write_text(digest, encoding="utf-8")
    print(f"Дайджест сохранён: {output_path}", flush=True)


if __name__ == "__main__":
    main()
