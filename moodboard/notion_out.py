"""Phase 6: write the ranked, annotated board to Notion.

Direct Notion REST, header Notion-Version: 2022-06-28. Creates a database under
NOTION_PARENT_PAGE_ID (if NOTION_DATABASE_ID is unset), one page per kept
reference, idempotent by Link-equals-url. Instagram pages get no cover (IG CDN
URLs expire and render broken); every page body carries an embed of the URL,
the score_reason, and steal_this. --dry-run validates every payload against the
local schema map and POSTs nothing.
"""

from __future__ import annotations

import logging

import httpx

from moodboard import config
from moodboard.schema import Reference

log = logging.getLogger("moodboard.notion")

NOTION_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

# Database property name -> Notion type. The dry-run validator checks that every
# payload references only these names with a value of the matching type.
SCHEMA_MAP: dict[str, str] = {
    "Name": "title",
    "Platform": "select",
    "Link": "url",
    "Creator": "rich_text",
    "Score": "number",
    "Percentile": "number",
    "Hook": "select",
    "Format": "select",
    "Emotional Lever": "select",
    "Why It Works": "rich_text",
    "Steal This": "rich_text",
    "Campaign": "select",
}


class NotionError(RuntimeError):
    pass


# --- property builders ------------------------------------------------------
def _text(value: str | None) -> str:
    return (value or "").strip()


def _select_name(value: str | None) -> str | None:
    # Notion reserves commas in select option names; keep names short + safe.
    cleaned = (value or "").replace(",", " ").strip()
    return cleaned[:100] or None


def title_prop(value: str | None) -> dict:
    return {"title": [{"text": {"content": _text(value)[:2000] or "untitled"}}]}


def select_prop(value: str | None) -> dict:
    name = _select_name(value)
    return {"select": {"name": name} if name else None}


def url_prop(value: str | None) -> dict:
    return {"url": _text(value) or None}


def rich_text_prop(value: str | None) -> dict:
    text = _text(value)
    return {"rich_text": [{"text": {"content": text[:2000]}}] if text else []}


def number_prop(value) -> dict:
    return {"number": value if isinstance(value, (int, float)) else None}


def build_properties(ref: Reference, campaign: str) -> dict:
    return {
        "Name": title_prop(ref.title or ref.url),
        "Platform": select_prop(ref.platform),
        "Link": url_prop(ref.url),
        "Creator": rich_text_prop(ref.creator),
        "Score": number_prop(ref.relevance_score),
        "Percentile": number_prop(ref.platform_percentile),
        "Hook": select_prop(ref.hook_type),
        "Format": select_prop(ref.format),
        "Emotional Lever": select_prop(ref.emotional_lever),
        "Why It Works": rich_text_prop(ref.why_it_performed),
        "Steal This": rich_text_prop(ref.steal_this),
        "Campaign": select_prop(campaign),
    }


def _paragraph(text: str) -> dict:
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {"rich_text": [{"text": {"content": text[:2000]}}]},
    }


def build_children(ref: Reference) -> list[dict]:
    blocks = [{"object": "block", "type": "embed", "embed": {"url": ref.url}}]
    if ref.score_reason:
        blocks.append(_paragraph(f"Why it's here: {ref.score_reason}"))
    if ref.steal_this:
        blocks.append(_paragraph(f"Steal this: {ref.steal_this}"))
    return blocks


def build_page_payload(ref: Reference, database_id: str, campaign: str) -> dict:
    payload = {
        "parent": {"database_id": database_id},
        "properties": build_properties(ref, campaign),
        "children": build_children(ref),
    }
    # IG CDN cover URLs expire within days -> broken images; skip cover for IG.
    if ref.platform != "instagram" and ref.thumbnail_url:
        payload["cover"] = {"type": "external", "external": {"url": ref.thumbnail_url}}
    return payload


# --- dry-run validation -----------------------------------------------------
def validate_properties(properties: dict) -> list[str]:
    """Return a list of human-readable problems; empty means valid."""
    problems = []
    for name, value in properties.items():
        expected = SCHEMA_MAP.get(name)
        if expected is None:
            problems.append(f"unknown property {name!r} (not in schema)")
            continue
        if expected not in value:
            problems.append(
                f"{name!r}: expected a {expected!r} value, got keys {list(value)}"
            )
    for required in SCHEMA_MAP:
        if required not in properties:
            problems.append(f"missing property {required!r}")
    return problems


# --- live client ------------------------------------------------------------
class NotionClient:
    def __init__(self):
        token = config.env("NOTION_TOKEN")
        if not token:
            raise NotionError("NOTION_TOKEN not set")
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        }

    def _post(self, path: str, body: dict) -> dict:
        response = httpx.post(
            f"{NOTION_BASE}{path}", json=body, headers=self.headers,
            timeout=config.HTTP_TIMEOUT_SECONDS,
        )
        if response.status_code >= 400:
            self._raise(response, body)
        return response.json()

    def _raise(self, response: httpx.Response, body: dict) -> None:
        try:
            err = response.json()
        except Exception:
            err = {"message": response.text}
        message = err.get("message", "")
        # Surface the offending property/value, not just the status code.
        offending = ""
        for name, value in (body.get("properties") or {}).items():
            if name.lower() in message.lower():
                offending = f" | offending property: {name!r} = {value!r}"
                break
        raise NotionError(
            f"Notion {response.status_code} {err.get('code', '')}: {message}{offending}"
        )

    def create_database(self, parent_page_id: str, campaign: str) -> str:
        properties = {
            "Name": {"title": {}},
            "Platform": {"select": {}},
            "Link": {"url": {}},
            "Creator": {"rich_text": {}},
            "Score": {"number": {}},
            "Percentile": {"number": {}},
            "Hook": {"select": {}},
            "Format": {"select": {}},
            "Emotional Lever": {"select": {}},
            "Why It Works": {"rich_text": {}},
            "Steal This": {"rich_text": {}},
            "Campaign": {"select": {}},
        }
        result = self._post(
            "/databases",
            {
                "parent": {"type": "page_id", "page_id": parent_page_id},
                "title": [{"text": {"content": f"{campaign} — mood board"}}],
                "properties": properties,
            },
        )
        return result["id"]

    def find_page_by_link(self, database_id: str, url: str) -> str | None:
        result = self._post(
            f"/databases/{database_id}/query",
            {"filter": {"property": "Link", "url": {"equals": url}}, "page_size": 1},
        )
        results = result.get("results") or []
        return results[0]["id"] if results else None

    def create_page(self, payload: dict) -> str:
        return self._post("/pages", payload)["id"]


# --- orchestration ----------------------------------------------------------
def write_board(
    references: list[Reference], campaign: str, *, dry_run: bool
) -> dict:
    """Create/skip a page per kept reference. Returns a summary dict."""
    kept = [ref for ref in references if ref.keep]
    summary = {"kept": len(kept), "created": 0, "skipped_existing": 0, "database_id": None, "problems": []}

    if dry_run:
        for ref in kept:
            payload = build_page_payload(ref, "DRY_RUN_DB", campaign)
            problems = validate_properties(payload["properties"])
            if problems:
                summary["problems"].append({"url": ref.url, "problems": problems})
        log.info("dry-run: validated %d page payloads, %d with problems",
                 len(kept), len(summary["problems"]))
        return summary

    client = NotionClient()
    database_id = config.env("NOTION_DATABASE_ID")
    if not database_id:
        parent = config.env("NOTION_PARENT_PAGE_ID")
        if not parent:
            raise NotionError("NOTION_PARENT_PAGE_ID not set and no NOTION_DATABASE_ID")
        database_id = client.create_database(parent, campaign)
        print(f"\nCreated Notion database: {database_id}")
        print("Add this to your .env as NOTION_DATABASE_ID to reuse it next run.\n")
    summary["database_id"] = database_id

    for ref in kept:
        if client.find_page_by_link(database_id, ref.url):
            summary["skipped_existing"] += 1
            continue
        payload = build_page_payload(ref, database_id, campaign)
        client.create_page(payload)
        summary["created"] += 1
    log.info("notion: created %d, skipped %d existing", summary["created"], summary["skipped_existing"])
    return summary
