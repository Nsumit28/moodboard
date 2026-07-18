"""Adapter contract + Apify run helpers.

Contract (SPEC.md phase 2): every adapter implements `fetch(plan, limit) ->
list[dict]`, never raises to the caller, writes raw responses to
`runs/{id}/raw/{source}.json` BEFORE parsing, and on any failure writes
`runs/{id}/errors/{source}.json` with `{status, message, hint}` and returns [].
Retries via tenacity: 3 attempts, exponential backoff, only on 429/5xx/timeouts.
30-second timeout on every HTTP call.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

import httpx
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from moodboard import config
from moodboard.schema import QueryPlan

log = logging.getLogger("moodboard.adapters")

APIFY_BASE = "https://api.apify.com/v2"


def _redact(text: str) -> str:
    for name, _, _ in config.ENV_KEYS:
        value = os.environ.get(name)
        if value and value in text:
            text = text.replace(value, f"<{name} redacted>")
    return text


def _retryable(exc: BaseException) -> bool:
    # TransportError covers timeouts AND connection resets/drops — all transient.
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status == 429 or status >= 500
    return False


retrying = retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, max=20),
    retry=retry_if_exception(_retryable),
    reraise=True,
)


@retrying
def http_get_json(url: str, *, params: dict | None = None, headers: dict | None = None):
    response = httpx.get(
        url, params=params, headers=headers, timeout=config.HTTP_TIMEOUT_SECONDS
    )
    response.raise_for_status()
    return response.json()


@retrying
def http_post_json(url: str, *, json_body: dict, headers: dict | None = None):
    response = httpx.post(
        url, json=json_body, headers=headers, timeout=config.HTTP_TIMEOUT_SECONDS
    )
    response.raise_for_status()
    return response.json()


class AdapterError(RuntimeError):
    """Degradation signal — caught by BaseAdapter.fetch, never leaks upward."""

    def __init__(self, message: str, status: str = "error", hint: str = ""):
        super().__init__(message)
        self.status = status
        self.hint = hint


class BaseAdapter:
    name = "base"

    def __init__(self, run_dir: Path | str, force: bool = False):
        self.run_dir = Path(run_dir)
        self.force = force
        self._raw_entries: list[dict] = []

    # --- public entry point -------------------------------------------------
    def fetch(self, plan: QueryPlan, limit: int | None = None) -> list[dict]:
        cap = config.SOURCE_CAPS.get(self.name, 25)
        limit = min(limit, cap) if limit else cap
        try:
            items = self._fetch(plan, limit)
        except AdapterError as exc:
            self.write_error(exc.status, str(exc), exc.hint)
            return []
        except Exception as exc:  # working rule 8: degrade, log, continue
            self.write_error(
                "error",
                f"{type(exc).__name__}: {exc}",
                "unexpected failure — raw responses (if any) are in raw/ for debugging",
            )
            return []
        log.info("%s: fetched %d items", self.name, len(items))
        return items[:limit]

    def _fetch(self, plan: QueryPlan, limit: int) -> list[dict]:
        raise NotImplementedError

    # --- evidence on disk ---------------------------------------------------
    def record_raw(self, label: str, payload) -> None:
        """Cache a raw response to disk BEFORE any parsing (working rule 7)."""
        self._raw_entries.append({"label": _redact(str(label)), "payload": payload})
        path = self.run_dir / "raw" / f"{self.name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self._raw_entries, indent=2, default=str))

    def write_error(self, status: str, message: str, hint: str) -> None:
        path = self.run_dir / "errors" / f"{self.name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {"status": str(status), "message": _redact(message), "hint": hint},
                indent=2,
            )
        )
        log.warning("%s degraded (%s): %s", self.name, status, _redact(message))


class ApifyAdapter(BaseAdapter):
    """Shared run/poll/dataset pattern for Apify-backed sources."""

    actor_key = ""  # key into config.APIFY_ACTORS / APIFY_PRICES_USD

    def token(self) -> str:
        token = config.env("APIFY_TOKEN")
        if not token:
            raise AdapterError(
                "APIFY_TOKEN not set",
                status="missing_credential",
                hint="apify.com console -> Settings -> API & Integrations",
            )
        return token

    def projected_cost_usd(self, n_items: int) -> float:
        return config.APIFY_START_FEES_USD.get(
            self.actor_key, 0.0
        ) + n_items * config.APIFY_PRICES_USD.get(self.actor_key, 0.0)

    def guard_cost(self, n_items: int) -> None:
        projected = self.projected_cost_usd(n_items)
        if projected > config.APIFY_COST_CEILING_USD and not self.force:
            raise AdapterError(
                f"projected Apify cost ${projected:.2f} exceeds the "
                f"${config.APIFY_COST_CEILING_USD:.2f} ceiling",
                status="cost_guard",
                hint="lower --limit or rerun with --force",
            )

    def run_actor(self, run_input: dict) -> list[dict]:
        """POST run -> poll every 10s (5 min ceiling) -> GET dataset items."""
        actor = config.APIFY_ACTORS[self.actor_key]
        headers = {"Authorization": f"Bearer {self.token()}"}
        try:
            started = http_post_json(
                f"{APIFY_BASE}/acts/{actor.replace('/', '~')}/runs",
                json_body=run_input,
                headers=headers,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 402:
                raise AdapterError(
                    "Apify returned 402 payment required",
                    status="payment_required",
                    hint="Apify credit exhausted, check console",
                ) from exc
            raise
        run = started["data"]
        run_id, dataset_id, status = run["id"], run["defaultDatasetId"], run["status"]
        self.record_raw("run_started", {"actor": actor, "runId": run_id, "input": run_input})

        deadline = time.time() + config.APIFY_POLL_CEILING_SECONDS
        while status in ("READY", "RUNNING") and time.time() < deadline:
            time.sleep(config.APIFY_POLL_INTERVAL_SECONDS)
            status = http_get_json(f"{APIFY_BASE}/actor-runs/{run_id}", headers=headers)[
                "data"
            ]["status"]
        if status in ("READY", "RUNNING"):
            raise AdapterError(
                f"run {run_id} still {status} after {config.APIFY_POLL_CEILING_SECONDS}s",
                status="poll_timeout",
                hint="actor is slow — try a lower limit, or check the run in the Apify console",
            )
        if status != "SUCCEEDED":
            raise AdapterError(
                f"run {run_id} finished with status {status}",
                status=status,
                hint="open the run log in the Apify console",
            )
        items = http_get_json(
            f"{APIFY_BASE}/datasets/{dataset_id}/items",
            params={"clean": "true", "format": "json"},
            headers=headers,
        )
        self.record_raw("dataset_items", items)
        return items
