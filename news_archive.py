import copy
import json
import os
import tempfile
import urllib.parse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path


ARCHIVE_VERSION = 1


class ArchiveCorruptionError(ValueError):
    pass


def _utc_text(value):
    value = value.astimezone(timezone.utc)
    return value.isoformat().replace("+00:00", "Z")


def _published_date(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (ValueError, TypeError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (ValueError, TypeError, OverflowError, AttributeError):
            return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def _is_http_url(value):
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = urllib.parse.urlsplit(value.strip())
        return parsed.scheme.casefold() in {"http", "https"} and bool(parsed.hostname)
    except ValueError:
        return False


def canonical_link(value):
    if not _is_http_url(value):
        return ""
    try:
        parts = urllib.parse.urlsplit(value.strip())
        query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        query = [
            (key, item)
            for key, item in query
            if not key.casefold().startswith("utm_")
            and key.casefold() not in {"fbclid", "gclid"}
        ]
        return urllib.parse.urlunsplit(
            (
                parts.scheme.casefold(),
                parts.netloc.casefold(),
                parts.path.rstrip("/"),
                urllib.parse.urlencode(sorted(query)),
                "",
            )
        )
    except (AttributeError, ValueError):
        return ""


def title_key(value):
    if not isinstance(value, str):
        return ""
    import re

    normalized = " ".join(re.findall(r"\w+", value.casefold()))
    return normalized


def _validate_document(document):
    if not isinstance(document, dict):
        raise ArchiveCorruptionError("Archive root must be a JSON object")
    if set(("version", "news")).intersection(document) != {"version", "news"}:
        raise ArchiveCorruptionError("Archive must contain version and news")
    if document["version"] != ARCHIVE_VERSION:
        raise ArchiveCorruptionError("Unsupported archive version")
    if not isinstance(document["news"], list):
        raise ArchiveCorruptionError("Archive news must be a JSON array")
    for record in document["news"]:
        if not isinstance(record, dict):
            raise ArchiveCorruptionError("Archive news entries must be objects")
        for field in (
            "source", "title", "link", "published",
            "importance_score", "status", "archived_at",
        ):
            if field not in record:
                raise ArchiveCorruptionError(
                    f"Archive record is missing required field: {field}"
                )
    return document


def load_archive(path):
    archive_path = Path(path)
    backup_path = Path(str(archive_path) + ".bak")
    if archive_path.exists():
        try:
            with archive_path.open("r", encoding="utf-8") as file:
                document = json.load(file)
            return _validate_document(document)
        except (json.JSONDecodeError, OSError, ArchiveCorruptionError) as error:
            if backup_path.exists():
                try:
                    with backup_path.open("r", encoding="utf-8") as file:
                        document = json.load(file)
                    return _validate_document(document)
                except (json.JSONDecodeError, OSError, ArchiveCorruptionError):
                    pass
            raise ArchiveCorruptionError(
                f"Cannot read archive safely: {error}"
            )
    if backup_path.exists():
        try:
            with backup_path.open("r", encoding="utf-8") as file:
                document = json.load(file)
            return _validate_document(document)
        except (json.JSONDecodeError, OSError) as error:
            raise ArchiveCorruptionError(
                f"Cannot read archive backup safely: {error}"
            )
    return {"version": ARCHIVE_VERSION, "updated_at": None, "news": []}


def _record_keys(record):
    link_key = canonical_link(record.get("link"))
    title_key_value = title_key(record.get("title"))
    if not link_key or not title_key_value:
        return None
    return link_key, title_key_value


def merge_archive(records, archive_path="news_archive.json", now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    archive_path = Path(archive_path)

    document = load_archive(archive_path)
    document = copy.deepcopy(document)
    document.setdefault("updated_at", _utc_text(now))
    document["updated_at"] = _utc_text(now)

    existing_keys = set()
    existing_records = []
    for record in document["news"]:
        keys = _record_keys(record)
        if keys is None:
            raise ArchiveCorruptionError(
                "Existing archive record has no valid canonical URL and title"
            )
        if keys in existing_keys:
            raise ArchiveCorruptionError(
                "Existing archive contains duplicate canonical URL/title"
            )
        existing_keys.add(keys)
        existing_records.append(record)

    selected_keys = set()
    for record in records:
        if not isinstance(record, dict):
            continue
        source = record.get("source")
        title = record.get("title")
        link = record.get("link")
        published = record.get("published")
        score = record.get("importance_score")
        status = record.get("status", "archived")
        if not isinstance(source, str) or not source.strip():
            continue
        if not isinstance(title, str) or not title.strip():
            continue
        if not _is_http_url(link):
            continue
        if _published_date(published) is None:
            continue
        if status not in {"archived", "daily_selected"}:
            continue
        if score is not None and (
            isinstance(score, bool) or not isinstance(score, (int, float))
        ):
            continue

        keys = (canonical_link(link), title_key(title))
        if not keys[0] or not keys[1]:
            continue
        if status == "daily_selected":
            selected_keys.add(keys)
        if keys in existing_keys:
            continue

        new_record = {
            "source": source.strip(),
            "title": title.strip(),
            "link": link.strip(),
            "published": published,
            "description": (
                record.get("description")
                if isinstance(record.get("description"), str)
                else ""
            ),
            "importance_score": score,
            "status": "archived",
            "archived_at": _utc_text(now),
        }
        existing_records.append(new_record)
        existing_keys.add(keys)

    for record in existing_records:
        keys = _record_keys(record)
        if keys in selected_keys:
            record["status"] = "daily_selected"

    document["news"] = existing_records

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    if archive_path.exists():
        backup_path = Path(str(archive_path) + ".bak")
        with archive_path.open("rb") as source:
            with backup_path.open("wb") as destination:
                while True:
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    destination.write(chunk)
                destination.flush()
                os.fsync(destination.fileno())

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{archive_path.name}.",
        suffix=".tmp",
        dir=str(archive_path.parent),
        text=True,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(document, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_name, archive_path)
        backup_path = Path(str(archive_path) + ".bak")
        if not backup_path.exists():
            with archive_path.open("rb") as source:
                with backup_path.open("wb") as destination:
                    while True:
                        chunk = source.read(1024 * 1024)
                        if not chunk:
                            break
                        destination.write(chunk)
                    destination.flush()
                    os.fsync(destination.fileno())
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise
    return document
