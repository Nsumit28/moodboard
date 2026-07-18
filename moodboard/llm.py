"""Shared helper for structured (JSON) LLM calls.

Contract for every structured call (SPEC.md, locked decisions): instruct
JSON-only, strip markdown fences before parsing, validate with pydantic, retry
exactly once with a stricter instruction on parse failure, and save the raw
failing output to the run directory before giving up.

Provider: Anthropic is the spec default. Deviation (user-approved 2026-07-18,
see PROGRESS.md): when ANTHROPIC_API_KEY is absent but GEMINI_API_KEY is set,
the same calls run against the Gemini REST API (generateContent via httpx — no
new dependency). Web-search-backed calls use Anthropic's web_search tool or
Gemini's google_search grounding respectively.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import TypeVar

import anthropic
import httpx
from pydantic import BaseModel, ValidationError
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from moodboard import config

log = logging.getLogger("moodboard.llm")

M = TypeVar("M", bound=BaseModel)

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"

JSON_ONLY = (
    "Respond with a single JSON object only — no prose, no markdown fences, "
    "no commentary before or after."
)
STRICTER = (
    "Your previous response could not be parsed as the required JSON. Respond "
    "again with ONLY the JSON object: no markdown fences, no text before or "
    "after it, no trailing commas, no empty arrays for required fields. It must "
    "match the shape described above exactly."
)


class LLMJsonError(RuntimeError):
    """Raised when no provider is configured or output fails validation after one retry."""


_client: anthropic.Anthropic | None = None


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the env
    return _client


def extract_json(text: str) -> str:
    """Strip markdown fences (and any surrounding prose) from a model reply."""
    fenced = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.DOTALL)
    if fenced:
        return fenced.group(1).strip()
    text = text.strip()
    if not text.startswith("{") and "{" in text and "}" in text:
        return text[text.index("{") : text.rindex("}") + 1]
    return text


# --- Anthropic backend ------------------------------------------------------
def _anthropic_text(
    *, model: str, prompt: str, web_search: bool, max_tokens: int, system: str | None
) -> str:
    kwargs: dict = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system:
        kwargs["system"] = system
    if web_search:
        kwargs["tools"] = [config.WEB_SEARCH_TOOL]
    response = client().messages.create(**kwargs)
    return "".join(block.text for block in response.content if block.type == "text")


# --- Gemini backend ---------------------------------------------------------
def _gemini_payload(
    *, prompt: str, web_search: bool, max_tokens: int, system: str | None
) -> dict:
    payload: dict = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"maxOutputTokens": max_tokens},
    }
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    if web_search:
        # google_search grounding cannot be combined with JSON response mode;
        # the fence-strip in extract_json covers parsing instead.
        payload["tools"] = [{"google_search": {}}]
    else:
        payload["generationConfig"]["responseMimeType"] = "application/json"
    return payload


def _gemini_retryable(exc: BaseException) -> bool:
    # TransportError covers timeouts AND connection resets/drops — all transient.
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status == 429 or status >= 500
    return False


@retry(
    # Free-tier Gemini rate limits are per-minute windows, so back off in
    # tens of seconds, not seconds: waits ~20s, 40s, 70s across 4 attempts.
    stop=stop_after_attempt(4),
    wait=wait_exponential(multiplier=10, max=70),
    retry=retry_if_exception(_gemini_retryable),
    reraise=True,
)
def _gemini_request(gemini_model: str, payload: dict) -> dict:
    # Key goes in a header, never in the URL.
    response = httpx.post(
        f"{GEMINI_BASE}/models/{gemini_model}:generateContent",
        headers={"x-goog-api-key": config.env("GEMINI_API_KEY") or ""},
        json=payload,
        timeout=120.0,
    )
    response.raise_for_status()
    return response.json()


def _gemini_text(
    *, model: str, prompt: str, web_search: bool, max_tokens: int, system: str | None
) -> str:
    gemini_model = config.GEMINI_EQUIVALENTS.get(model, config.GEMINI_STRONG_MODEL)
    data = _gemini_request(
        gemini_model,
        _gemini_payload(
            prompt=prompt, web_search=web_search, max_tokens=max_tokens, system=system
        ),
    )
    candidates = data.get("candidates") or []
    if not candidates:
        log.warning("gemini returned no candidates (blocked or empty response)")
        return ""
    parts = (candidates[0].get("content") or {}).get("parts") or []
    return "".join(part.get("text", "") for part in parts)


# --- dispatch ---------------------------------------------------------------
def _message_text(
    *,
    model: str,
    prompt: str,
    web_search: bool = False,
    max_tokens: int = 8000,
    system: str | None = None,
) -> str:
    """One sync LLM call via whichever provider is configured."""
    provider = config.llm_provider()
    if provider == "anthropic":
        return _anthropic_text(
            model=model, prompt=prompt, web_search=web_search,
            max_tokens=max_tokens, system=system,
        )
    if provider == "gemini":
        return _gemini_text(
            model=model, prompt=prompt, web_search=web_search,
            max_tokens=max_tokens, system=system,
        )
    raise LLMJsonError(
        "no LLM provider configured — set ANTHROPIC_API_KEY or GEMINI_API_KEY in .env"
    )


def call_json(
    model: str,
    prompt: str,
    schema: type[M],
    run_dir: Path | None,
    tag: str,
    *,
    web_search: bool = False,
    max_tokens: int = 8000,
    system: str | None = None,
) -> M:
    """JSON-only call validated against `schema`, with exactly one retry."""
    attempts = [f"{prompt}\n\n{JSON_ONLY}", f"{prompt}\n\n{JSON_ONLY}\n\n{STRICTER}"]
    last_raw = ""
    for attempt_number, attempt_prompt in enumerate(attempts, start=1):
        last_raw = _message_text(
            model=model,
            prompt=attempt_prompt,
            web_search=web_search,
            max_tokens=max_tokens,
            system=system,
        )
        try:
            data = json.loads(extract_json(last_raw))
            return schema.model_validate(data)
        except (json.JSONDecodeError, ValidationError) as exc:
            log.warning(
                "%s: attempt %d output failed validation (%s)",
                tag,
                attempt_number,
                type(exc).__name__,
            )
    if run_dir is not None:
        errors_dir = Path(run_dir) / "errors"
        errors_dir.mkdir(parents=True, exist_ok=True)
        raw_path = errors_dir / f"{tag}_raw.txt"
        raw_path.write_text(last_raw)
        log.error("%s: unparseable after one retry; raw output saved to %s", tag, raw_path)
    raise LLMJsonError(f"{tag}: model output failed JSON validation after one retry")
