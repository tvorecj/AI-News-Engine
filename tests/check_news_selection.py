#!/usr/bin/env python3
"""Diagnose why fetched news items are or are not selected."""

import argparse
import concurrent.futures
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import news_fetcher


DEFAULT_REPORT = Path(__file__).resolve().with_name(
    "news_selection_diagnostics.json"
)
MAX_WORKERS = 6

COUNT_FIELDS = (
    "received",
    "missing_title",
    "invalid_title",
    "missing_date",
    "missing_url",
    "invalid_date",
    "invalid_url",
    "older_than_72h",
    "future_date",
    "rejected_by_topic",
    "passed_all_filters",
    "duplicates",
    "excluded_by_limit",
    "selected",
)


def _new_counts():
    return {field: 0 for field in COUNT_FIELDS}


def _new_source_result(name, source_format):
    return {
        "source": name,
        "format": source_format,
        "error": None,
        "counts": _new_counts(),
        "final_status_counts": {},
        "records": [],
    }


def analyze_records(fetched_sources, now=None, news_limit=None, topics=None):
    """Apply the existing selection helpers and report a final status per item."""
    now = now or datetime.now(timezone.utc)
    now = now.astimezone(timezone.utc)
    cutoff = now - timedelta(hours=news_fetcher.MAX_AGE_HOURS)
    if news_limit is None or topics is None:
        configured_limit, configured_topics = news_fetcher._load_preferences()
        news_limit = configured_limit if news_limit is None else news_limit
        topics = configured_topics if topics is None else topics

    sources = {}
    candidates = []
    for source_name, items, error, source_format in fetched_sources:
        source = _new_source_result(source_name, source_format)
        sources[source_name] = source
        if error is not None:
            source["error"] = error
            continue

        for item in items or []:
            source["counts"]["received"] += 1
            record = {
                "source": source_name,
                "title": item.get("title") if isinstance(item, dict) else None,
                "link": item.get("link") if isinstance(item, dict) else None,
                "published": item.get("published") if isinstance(item, dict) else None,
                "final_status": None,
                "reason": None,
                "score": None,
            }
            title = record["title"]
            link = record["link"]
            published = record["published"]

            title_missing = title is None or (
                isinstance(title, str) and not title.strip()
            )
            link_missing = link is None or (
                isinstance(link, str) and not link.strip()
            )
            date_missing = published is None or (
                isinstance(published, str) and not published.strip()
            )
            invalid_html_url = (
                isinstance(item, dict)
                and item.get("_diagnostic_invalid_url") is True
            )
            if title_missing:
                source["counts"]["missing_title"] += 1
            elif not isinstance(title, str):
                source["counts"]["invalid_title"] += 1
            if link_missing:
                source["counts"]["missing_url"] += 1
            elif invalid_html_url:
                source["counts"]["invalid_url"] += 1
            if date_missing:
                source["counts"]["missing_date"] += 1

            if title_missing:
                record["final_status"] = "missing_title"
                record["reason"] = "Record has no non-empty title"
            elif not isinstance(title, str):
                record["final_status"] = "invalid_title"
                record["reason"] = "Title is not text"
            elif link_missing:
                record["final_status"] = "missing_url"
                record["reason"] = "Record has no non-empty URL"
            elif invalid_html_url:
                record["final_status"] = "invalid_url"
                record["reason"] = "HTML article URL is outside the official domain"
            elif not isinstance(link, str):
                source["counts"]["invalid_url"] += 1
                record["final_status"] = "invalid_url"
                record["reason"] = "URL is not text"
            elif date_missing:
                record["final_status"] = "missing_date"
                record["reason"] = "Record has no publication date"
            else:
                published_date = news_fetcher._published_date(published)
                if published_date is None:
                    source["counts"]["invalid_date"] += 1
                    record["final_status"] = "invalid_date"
                    record["reason"] = "Publication date could not be parsed"
                elif published_date < cutoff:
                    source["counts"]["older_than_72h"] += 1
                    record["final_status"] = "older_than_72h"
                    record["reason"] = "Publication date is outside the 72-hour window"
                elif published_date > now:
                    source["counts"]["future_date"] += 1
                    record["final_status"] = "future_date"
                    record["reason"] = "Publication date is in the future"
                else:
                    score = news_fetcher._news_score(
                        title.strip(),
                        item.get("description", ""),
                        published_date,
                        now,
                        topics,
                    )
                    if score is None:
                        source["counts"]["rejected_by_topic"] += 1
                        record["final_status"] = "rejected_by_topic"
                        record["reason"] = (
                            "Item did not meet the existing relevance/novelty rules"
                        )
                    else:
                        source["counts"]["passed_all_filters"] += 1
                        record["score"] = score
                        candidates.append(
                            (
                                score,
                                published_date,
                                source_name,
                                record,
                            )
                        )

            source["records"].append(record)

    candidates.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    selected = []
    seen_links = set()
    seen_titles = set()
    for _, _, source_name, record in candidates:
        source = sources[source_name]
        if len(selected) >= news_limit:
            source["counts"]["excluded_by_limit"] += 1
            record["final_status"] = "excluded_by_limit"
            record["reason"] = "Item passed filters but the configured limit was reached"
            continue

        link_key = news_fetcher._news_key(record["link"])
        title_key = " ".join(
            re.findall(r"\w+", record["title"].casefold())
        )
        if not link_key or not title_key:
            source["counts"]["invalid_url"] += 1
            record["final_status"] = "invalid_url"
            record["reason"] = "URL or title cannot form a deduplication key"
            continue
        if link_key in seen_links or title_key in seen_titles:
            source["counts"]["duplicates"] += 1
            record["final_status"] = "duplicate"
            record["reason"] = "Duplicate URL or normalized title"
            continue

        seen_links.add(link_key)
        seen_titles.add(title_key)
        record["final_status"] = "selected"
        record["reason"] = "Selected within the configured item limit"
        source["counts"]["selected"] += 1
        selected.append(
            {
                "source": source_name,
                "title": record["title"].strip(),
                "link": record["link"].strip(),
                "published": record["published"],
            }
        )

    for source in sources.values():
        for record in source["records"]:
            status = record["final_status"]
            source["final_status_counts"][status] = (
                source["final_status_counts"].get(status, 0) + 1
            )

    formats = {}
    for source in sources.values():
        format_name = source["format"]
        counts = formats.setdefault(format_name, _new_counts())
        for field in COUNT_FIELDS:
            counts[field] += source["counts"][field]

    return {
        "generated_at": now.isoformat(),
        "max_age_hours": news_fetcher.MAX_AGE_HOURS,
        "news_limit": news_limit,
        "source_count": len(sources),
        "counting_model": {
            "final_status_counts_are_mutually_exclusive": True,
            "field_issue_counts_may_overlap": True,
            "passed_all_filters_includes_duplicates_and_limit_exclusions": True,
        },
        "format_totals": formats,
        "selected_news": selected,
        "sources": list(sources.values()),
    }


def build_report(sources=None, now=None, workers=MAX_WORKERS):
    if sources is None:
        sources = {**news_fetcher.SOURCES, **news_fetcher.HTML_SOURCES}
    source_list = list(sources.items())
    worker_count = min(MAX_WORKERS, workers, len(source_list) or 1)
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=worker_count
    ) as executor:
        fetched = list(
            executor.map(news_fetcher._fetch_source_diagnostic, source_list)
        )
    report = analyze_records(fetched, now=now)
    report["workers"] = worker_count
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Explain news selection and rejection reasons."
    )
    parser.add_argument("--output", default=str(DEFAULT_REPORT))
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    args = parser.parse_args(argv)
    if args.workers < 1:
        parser.error("--workers must be positive")

    report = build_report(workers=min(args.workers, MAX_WORKERS))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"Джерел: {report['source_count']}; "
        f"обрано новин: {len(report['selected_news'])}; "
        f"потоків: {report['workers']}"
    )
    print(f"Діагностичний звіт: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
