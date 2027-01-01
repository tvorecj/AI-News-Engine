#!/usr/bin/env python3
"""Offline source metadata checker for AI-News-Engine."""

import argparse
import concurrent.futures
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import news_fetcher


DEFAULT_REPORT = Path(__file__).resolve().with_name("check_news_sources_report.json")
MAX_WORKERS = 6
DEFAULT_TIMEOUT = 15
DEFAULT_MAX_BYTES = 2_000_000
MAX_REQUESTS_PER_SOURCE = 8


CHINESE_CANDIDATES = {
    "DeepSeek": "https://www.deepseek.com/",
    "Alibaba Qwen": "https://qwen.ai/",
    "ByteDance / Doubao / Seed": "https://www.bytedance.com/en/",
    "Moonshot AI / Kimi": "https://www.moonshot.ai/",
    "Zhipu AI / Z.ai / GLM": "https://www.z.ai/",
    "MiniMax": "https://www.minimax.io/",
    "Tencent / Hunyuan": "https://www.tencent.com/en-us/",
    "Baidu / ERNIE": "https://ai.baidu.com/",
    "Huawei / Pangu": "https://www.huawei.com/en/",
    "Xiaomi / MiMo": "https://www.mi.com/global/",
    "01.AI": "https://www.01.ai/",
    "Baichuan AI": "https://www.baichuan-ai.com/",
    "StepFun": "https://www.stepfun.com/",
    "iFlytek": "https://www.iflytek.com/en/",
    "SenseTime": "https://www.sensetime.com/en",
    "ModelBest / MiniCPM": "https://modelbest.cn/en/",
    "InternLM": "https://internlm.org/",
    "OpenBMB": "https://www.openbmb.cn/",
    "Ant Group": "https://www.antgroup.com/en/",
    "Meituan / LongCat": "https://about.meituan.com/en",
    "Unitree Robotics": "https://www.unitree.com/",
    "UBTECH Robotics": "https://www.ubtrobot.com/",
    "AgiBot": "https://www.agibot.com/",
    "Fourier Intelligence": "https://fftai.com/",
    "EngineAI": "https://www.engineai.com/",
    "Galbot": "https://www.galbot.com/",
    "Booster Robotics": "https://boosterrobotics.com/",
    "Robot Era": "https://www.robotera.cn/",
    "LimX Dynamics": "https://www.limxdynamics.com/",
}


def _local_name(tag):
    return tag.rsplit("}", 1)[-1].lower()


def _element_text(element, *names):
    wanted = {name.casefold() for name in names}
    for child in element:
        if _local_name(child.tag).casefold() in wanted:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return None


def _rss_or_atom(body):
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None

    root_name = _local_name(root.tag)
    if root_name == "rss":
        channel = next(
            (element for element in root if _local_name(element.tag) == "channel"),
            None,
        )
        if channel is None:
            return None
        items = [
            element
            for element in channel
            if _local_name(element.tag) == "item"
        ]
        return "RSS", items
    if root_name == "feed":
        items = [
            element
            for element in root
            if _local_name(element.tag) == "entry"
        ]
        return "Atom", items
    return None


def _item_fields(format_name, item):
    if format_name == "Atom":
        title = _element_text(item, "title")
        date = _element_text(item, "published", "updated", "date")
        link = _element_text(item, "link")
        if link is None:
            for child in item:
                if _local_name(child.tag) == "link":
                    link = child.attrib.get("href")
                    if link:
                        break
        return title, date, link

    title = _element_text(item, "title")
    date = _element_text(item, "pubDate", "published", "updated", "date")
    link = _element_text(item, "link")
    return title, date, link


def parse_feed(body):
    """Return format, item count, and complete-field count."""
    if body.lstrip().startswith(b"{"):
        try:
            document = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None
        if not isinstance(document, dict):
            return None
        version = document.get("version")
        if version not in {
            "https://jsonfeed.org/version/1",
            "https://jsonfeed.org/version/1.1",
        }:
            return None
        items = document.get("items")
        if not isinstance(items, list):
            return None
        complete = sum(
            isinstance(item, dict)
            and isinstance(item.get("title"), str)
            and bool(item.get("title").strip())
            and isinstance(item.get("url") or item.get("external_url"), str)
            and isinstance(
                item.get("date_published") or item.get("date_modified"),
                str,
            )
            for item in items
        )
        return "JSON", len(items), complete

    parsed = _rss_or_atom(body)
    if parsed is None:
        return None
    format_name, items = parsed
    complete = sum(
        all(
            isinstance(value, str) and bool(value.strip())
            for value in _item_fields(format_name, item)
        )
        for item in items
    )
    return format_name, len(items), complete


def _language(body, content_type):
    sample = body[:100_000]
    text = sample.decode("utf-8", errors="replace")
    match = re.search(
        r"<html[^>]+(?:lang|xml:lang)\s*=\s*[\"']([^\"']+)",
        text,
        re.IGNORECASE,
    )
    if match:
        return match.group(1).strip()[:20]
    charset = re.search(r"charset=([A-Za-z0-9_.-]+)", content_type)
    if charset:
        return "charset:" + charset.group(1)
    return "unknown"


def _error_category(error):
    if isinstance(error, urllib.error.HTTPError):
        if error.code in {404, 410}:
            return "invalid_address"
        return "temporary_error"
    if isinstance(error, urllib.error.URLError):
        reason = getattr(error, "reason", error)
        text = str(reason).casefold()
        if "ssl" in text or "tls" in text or "certificate" in text:
            return "temporary_error"
        if isinstance(reason, OSError) or "name" in text or "resolve" in text:
            return "dns_error"
        return "temporary_error"
    if isinstance(error, (TimeoutError, ConnectionError)):
        return "temporary_error"
    return "temporary_error"


def discover_feed_links(base_url, body):
    text = body.decode("utf-8", errors="replace")
    candidates = []
    for raw in re.findall(r"<(?:link|a)\b[^>]*(?:href|data-url)\s*=\s*[\"']([^\"']+)", text, re.I):
        href = html.unescape(raw).strip()
        absolute = urllib.parse.urljoin(base_url, href)
        lower = absolute.casefold()
        if re.search(r"(rss|atom|jsonfeed|feed)(\.xml|\.json)?", lower):
            candidates.append(absolute)

    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme and parsed.netloc:
        candidates.extend(
            [
                urllib.parse.urljoin(base_url, "/rss.xml"),
                urllib.parse.urljoin(base_url, "/feed"),
                urllib.parse.urljoin(base_url, "/atom.xml"),
                urllib.parse.urljoin(base_url, "/feed.json"),
                urllib.parse.urljoin(base_url, "/sitemap.xml"),
            ]
        )
    return list(dict.fromkeys(candidates))


def discover_sitemap_links(base_url, body):
    text = body.decode("utf-8", errors="replace")
    links = []
    for loc in re.findall(r"<loc(?:\b[^>]*)>([^<]+)</loc>", text, re.I):
        absolute = urllib.parse.urljoin(base_url, html.unescape(loc).strip())
        if urllib.parse.urlsplit(absolute).scheme in {"http", "https"}:
            links.append(absolute)
    return list(dict.fromkeys(links))


def fetch_url(url, timeout, max_bytes):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "AI-News-Engine-Source-Audit/1.0",
            "Accept": "application/feed+json, application/json, application/rss+xml, application/atom+xml, application/xml, text/xml, text/html",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        status = response.status
        final_url = response.geturl()
        content_type = response.headers.get("Content-Type", "")
        body = response.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise ValueError("response exceeded size limit")
        return status, final_url, content_type, body


def inspect_source(name, url, timeout, max_bytes, discover=False):
    result = {
        "name": name,
        "official_url": url,
        "feed_url": None,
        "final_url": None,
        "http_status": None,
        "format": "unknown",
        "item_count": None,
        "complete_fields_count": None,
        "language": "unknown",
        "category": "unknown",
        "error": None,
        "requests_made": 0,
        "recommendation": "manual_check",
    }

    if not isinstance(url, str):
        result.update(category="invalid_address", error="invalid URL")
        return result
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
        result.update(category="invalid_address", error="invalid URL")
        return result

    try:
        result["requests_made"] += 1
        status, final_url, content_type, body = fetch_url(url, timeout, max_bytes)
        result.update(http_status=status, final_url=final_url)
        result["language"] = _language(body, content_type)
        parsed_feed = parse_feed(body)
        if parsed_feed is not None:
            format_name, count, complete = parsed_feed
            result.update(
                format=format_name,
                feed_url=final_url,
                item_count=count,
                complete_fields_count=complete,
                category="working_feed",
                recommendation="connect",
            )
            return result

        if re.search(rb"<html|<!doctype html", body[:1000], re.IGNORECASE):
            result.update(format="HTML", item_count=0)
            if not discover:
                result.update(category="website_no_feed", recommendation="manual_check")
                return result

            links = discover_feed_links(final_url, body)
            expanded_links = list(links)
            for candidate in links:
                if "sitemap" not in candidate.casefold():
                    continue
                if result["requests_made"] >= MAX_REQUESTS_PER_SOURCE:
                    break
                try:
                    result["requests_made"] += 1
                    _, sitemap_final, _, sitemap_body = fetch_url(
                        candidate, timeout, max_bytes
                    )
                    expanded_links.extend(
                        discover_sitemap_links(sitemap_final, sitemap_body)
                    )
                except Exception:
                    continue
            links = expanded_links
            for candidate in links:
                if candidate.casefold() == final_url.casefold():
                    continue
                if result["requests_made"] >= MAX_REQUESTS_PER_SOURCE:
                    break
                try:
                    result["requests_made"] += 1
                    feed_status, feed_final, feed_type, feed_body = fetch_url(
                        candidate, timeout, max_bytes
                    )
                    parsed_feed = parse_feed(feed_body)
                    if parsed_feed is not None:
                        format_name, count, complete = parsed_feed
                        result.update(
                            feed_url=feed_final,
                            http_status=feed_status,
                            format=format_name,
                            item_count=count,
                            complete_fields_count=complete,
                            category="working_feed",
                            recommendation="connect",
                        )
                        return result
                except Exception:
                    continue

            result.update(category="website_no_feed", recommendation="manual_check")
            return result

        result.update(
            format="unknown",
            category="invalid_address",
            error="HTTP 200 returned non-feed, non-HTML content",
        )
        return result
    except Exception as error:
        category = _error_category(error)
        result.update(category=category, error=f"{type(error).__name__}: {error}")
        if isinstance(error, urllib.error.HTTPError):
            result["http_status"] = error.code
            result["final_url"] = error.geturl()
        return result


def summarize(results):
    categories = {
        "working_feeds": [],
        "websites_without_feeds": [],
        "temporary_errors": [],
        "invalid_addresses": [],
        "dns_errors": [],
        "manual_checks": [],
    }
    for result in results:
        category = result["category"]
        if category == "working_feed":
            categories["working_feeds"].append(result["name"])
        elif category == "website_no_feed":
            categories["websites_without_feeds"].append(result["name"])
        elif category == "dns_error":
            categories["dns_errors"].append(result["name"])
        elif category == "invalid_address":
            categories["invalid_addresses"].append(result["name"])
        elif category == "temporary_error":
            categories["temporary_errors"].append(result["name"])
        if result["recommendation"] == "manual_check":
            categories["manual_checks"].append(result["name"])
    return categories


def build_report(timeout, max_bytes, workers):
    sources = [
        (name, url, False)
        for name, url in news_fetcher.SOURCES.items()
    ]
    sources.extend(
        (name, url, True)
        for name, url in CHINESE_CANDIDATES.items()
    )

    worker_count = min(MAX_WORKERS, workers, len(sources) or 1)
    with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = [
            executor.submit(
                inspect_source,
                name,
                url,
                timeout,
                max_bytes,
                discover,
            )
            for name, url, discover in sources
        ]
        results = [future.result() for future in futures]

    results.sort(key=lambda item: item["name"].casefold())
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_count": len(results),
        "existing_source_count": len(news_fetcher.SOURCES),
        "candidate_source_count": len(CHINESE_CANDIDATES),
        "workers": worker_count,
        "timeout_seconds": timeout,
        "max_response_bytes": max_bytes,
        "summary": summarize(results),
        "results": results,
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Batch-check RSS, Atom, JSON Feed, and official website sources."
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_REPORT),
        help="Separate JSON report path",
    )
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    return parser, parser.parse_args(argv)


def main(argv=None):
    parser, args = parse_args(argv)
    if args.timeout < 1:
        parser.error("--timeout must be a positive integer")
    if args.max_bytes < 1:
        parser.error("--max-bytes must be a positive integer")
    if args.workers < 1:
        parser.error("--workers must be a positive integer")

    workers = min(args.workers, MAX_WORKERS)
    report = build_report(args.timeout, args.max_bytes, workers)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    summary = report["summary"]
    print(
        f"Проверено джерел: {report['source_count']} "
        f"(поточних: {report['existing_source_count']}, "
        f"кандидатів: {report['candidate_source_count']})"
    )
    print(f"Працюючих фідів: {len(summary['working_feeds'])}")
    print(f"Сайтів без підтвердженого фіда: {len(summary['websites_without_feeds'])}")
    print(f"DNS-помилок: {len(summary['dns_errors'])}")
    print(f"Тимчасових помилок: {len(summary['temporary_errors'])}")
    print(f"Недійсних адрес: {len(summary['invalid_addresses'])}")
    print(f"Для ручної перевірки: {len(summary['manual_checks'])}")
    print(f"Звіт: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
