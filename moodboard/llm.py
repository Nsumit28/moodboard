"""Shared Anthropic helper for structured (JSON) LLM calls.

Contract for every structured call (SPEC.md, locked decisions): instruct
JSON-only, strip markdown fences before parsing, validate with pydantic, retry
exactly once with a stricter instruction on parse failure, and save the raw
failing output to the run directory before giving up.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

log = logging.getLogger("moodboard.llm")

M = TypeVar("M", bound=BaseModel)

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
    """Raised when the model output still fails validation after one retry."""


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


def _message_text(
    *,
    model: str,
    prompt: str,
    tools: list | None = None,
    max_tokens: int = 8000,
    system: str | None = None,
) -> str:
    """One sync Anthropic call; returns the concatenated text blocks."""
    kwargs: dict = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system:
        kwargs["system"] = system
    if tools:
        kwargs["tools"] = tools
    response = client().messages.create(**kwargs)
    return "".join(block.text for block in response.content if block.type == "text")


def call_json(
    model: str,
    prompt: str,
    schema: type[M],
    run_dir: Path | None,
    tag: str,
    *,
    tools: list | None = None,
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
            tools=tools,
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
