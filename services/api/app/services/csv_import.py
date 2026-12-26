"""CSV import that reuses the same validation as the API."""

import csv
import hashlib
import io
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from app.schemas import FeedbackCreate, ProductEventCreate

EVENT_COLUMNS = set(ProductEventCreate.model_fields) - {"product_id", "properties"}
MAX_ROWS = 50_000


def _aware(value: str) -> str:
    """Read times without a zone as UTC."""
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return value
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).isoformat()


def _rows(content: str, required: set[str]) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
    names = {(name or "").strip().lower() for name in reader.fieldnames or []}
    if missing := sorted(required - names):
        raise ValueError(f"The file needs these columns: {', '.join(missing)}.")
    rows = []
    for row in reader:
        rows.append({(k or "").strip().lower(): (v or "").strip() for k, v in row.items() if isinstance(v, str) or v is None})
        if len(rows) > MAX_ROWS:
            raise ValueError(f"The file has more than {MAX_ROWS:,} rows. Split it into smaller files.")
    if not rows:
        raise ValueError("The file has a header but no rows.")
    return rows


def _explain(line: int, exc: ValidationError) -> str:
    first = exc.errors(include_input=False)[0]
    field = ".".join(str(part) for part in first["loc"])
    return f"Line {line}: {field + ': ' if field else ''}{first['msg'].removeprefix('Value error, ')}"


def parse(kind: str, content: str, product_id: str) -> tuple[list[Any], list[str], int]:
    """Return valid items, readable errors, and the row count."""
    rows = _rows(content, {"event_name", "event_timestamp", "session_id"} if kind == "events" else {"text", "submitted_at"})
    valid, errors, seen = [], [], {}
    for line, row in enumerate(rows, start=2):
        # Identical rows get a stable ID, so importing the same file twice adds nothing.
        text = repr(sorted(row.items()))
        seen[text] = seen.get(text, 0) + 1
        generated = "csv-" + hashlib.sha256(f"{product_id}:{text}:{seen[text]}".encode()).hexdigest()[:32]
        try:
            if kind == "events":
                fields: dict[str, Any] = {name: value for name, value in row.items() if value and name in EVENT_COLUMNS}
                fields["event_timestamp"] = _aware(row["event_timestamp"])
                fields.setdefault("event_id", generated)
                extra = {name: value for name, value in row.items() if value and name and name not in EVENT_COLUMNS and name != "product_id"}
                valid.append(ProductEventCreate(product_id=product_id, properties=extra, **fields))
            else:
                valid.append(FeedbackCreate(
                    feedback_id=row.get("feedback_id") or generated, source=row.get("source") or "csv_import",
                    text=row["text"], submitted_at=_aware(row["submitted_at"])))
        except ValidationError as exc:
            errors.append(_explain(line, exc))
    return valid, errors, len(rows)
