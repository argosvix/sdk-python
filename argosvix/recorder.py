"""Buffered record submission to ingest.argosvix.com/v1/ingest.

Design principles:
- Periodic flush via threading.Timer (equivalent to the JS SDK's setInterval).
- The buffer is protected by a threading.Lock (safe in multi-threaded environments).
- HTTP POST via urllib.request using only the stdlib (no requests / httpx dependency).
- 5xx / network errors are retried; 4xx is not retried.
- In short-lived processes (Lambda / CLI), registering flush_blocking() with atexit
  is recommended.
"""

from __future__ import annotations

import atexit
import json
import logging
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

from argosvix._version import get_version
from argosvix.budget_gate import BudgetGate
from argosvix.types import ArgosvixConfig, LlmCallRecord, ObservationRecord

logger = logging.getLogger("argosvix")


def now_iso() -> str:
    """UTC timestamp in ISO 8601 with millisecond precision (compatible with JS Date toISOString)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{datetime.now(timezone.utc).microsecond // 1000:03d}Z"


def generate_id() -> str:
    """Generate a unique call ID. Uses full uuid4 hex (128-bit, ~122-bit random).

    This used to be hex[:16] (64-bit), but the backend silently skips collisions via
    ON CONFLICT(account_id, id) DO NOTHING, so on high-volume accounts a colliding
    real call would disappear from billing/quota/observability (the same reason the
    TS SDK moved to 128-bit). `call_` + 32 hex = 37 characters, which also fits the
    backend's id length rules (only a missing-id check; no upper bound).
    """
    return f"call_{uuid.uuid4().hex}"


class Recorder:
    """In-memory record buffer + periodic flush to ingest endpoint.

    Thread-safe. One Recorder instance per wrapped client.
    """

    def __init__(self, config: ArgosvixConfig | None = None) -> None:
        self.config = config or ArgosvixConfig()
        self._buffer: list[LlmCallRecord] = []
        # Parallel buffer for observations (non-LLM nodes emitted by with_span).
        self._obs_buffer: list[ObservationRecord] = []
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._closed = False
        # Runtime budget gate (only active when config.budget_gate is opted in).
        # Wrappers call check() / check_async() before each LLM call.
        self.budget_gate = BudgetGate(self.config)

        if not self.config.disabled and self.config.api_key:
            self._schedule_flush()
            # Prevents dropped records in short-lived processes (scripts / CLI / Lambda).
            atexit.register(self.flush_blocking)

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    @property
    def observations_enabled(self) -> bool:
        """ObservationSink: whether this recorder can emit observations."""
        return not self.config.disabled and bool(self.config.api_key)

    @property
    def observations_routing_key(self) -> str | None:
        """Routing key (the api_key) used to prevent cross-account emission."""
        return self.config.api_key

    def record(self, rec: LlmCallRecord) -> None:
        """Add a record to the buffer. Triggers immediate flush if buffer is full.

        Observation is best-effort: synchronous exceptions on the recording path must
        not leak into the host app. If this threw when called from a stream's
        finalize/close or from the success path, the provider call would have
        succeeded yet the host would never get its response — violating the public
        promise that recording never breaks the customer's app. BaseException
        (KeyboardInterrupt/SystemExit) is not caught.
        """
        if self.config.disabled or not self.config.api_key:
            return
        try:
            # Local spend correction within the TTL cache window (only accumulates
            # when budget_gate is opted in).
            self.budget_gate.note_spend(rec.cost_usd)
            with self._lock:
                self._buffer.append(rec)
                should_flush_now = len(self._buffer) >= self.config.buffer_max_size
            if should_flush_now:
                self._flush_async()
        except Exception:  # noqa: BLE001 - observability must not break host app
            logger.debug("argosvix record() failed", exc_info=True)

    def record_observation(self, obs: ObservationRecord) -> None:
        """Queue an observation into the buffer (sent through the same flush path as record)."""
        if self.config.disabled or not self.config.api_key:
            return
        try:
            with self._lock:
                self._obs_buffer.append(obs)
                should_flush_now = len(self._obs_buffer) >= self.config.buffer_max_size
            if should_flush_now:
                self._flush_async()
        except Exception:  # noqa: BLE001 - observability must not break host app
            logger.debug("argosvix record_observation() failed", exc_info=True)

    def flush_blocking(self) -> None:
        """Synchronously flush all buffered records. Safe to call at process exit."""
        if self._closed:
            return
        with self._lock:
            batch = self._buffer
            self._buffer = []
            obs_batch = self._obs_buffer
            self._obs_buffer = []
        if batch or obs_batch:
            self._post_with_retry(batch, obs_batch)

    def close(self) -> None:
        """Cancel the periodic timer and flush remaining records.

        Important: flush_blocking() must be called first (before setting _closed=True).
        Reversing the order makes flush_blocking return early and drop the remaining
        buffers (records / observations).
        """
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self.flush_blocking()
        self._closed = True

    # ------------------------------------------------------------------
    # internal
    # ------------------------------------------------------------------

    def _schedule_flush(self) -> None:
        if self._closed:
            return
        interval_sec = max(self.config.flush_interval_ms / 1000.0, 0.1)
        timer = threading.Timer(interval_sec, self._on_timer)
        timer.daemon = True
        timer.start()
        self._timer = timer

    def _on_timer(self) -> None:
        try:
            self._flush_async()
        finally:
            self._schedule_flush()

    def _flush_async(self) -> None:
        """Pop the buffers and POST in a background thread (non-blocking)."""
        with self._lock:
            batch = self._buffer
            self._buffer = []
            obs_batch = self._obs_buffer
            self._obs_buffer = []
        if not batch and not obs_batch:
            return
        thread = threading.Thread(
            target=self._post_with_retry, args=(batch, obs_batch), daemon=True
        )
        thread.start()

    def _post_with_retry(
        self,
        batch: list[LlmCallRecord],
        obs_batch: list[ObservationRecord] | None = None,
    ) -> None:
        attempts = max(self.config.flush_retry_attempts, 1)
        payload: dict[str, object] = {"records": [r.to_dict() for r in batch]}
        if obs_batch:
            payload["observations"] = [o.to_dict() for o in obs_batch]
        body = json.dumps(payload).encode("utf-8")
        last_err: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.config.api_key}",
                    "User-Agent": f"argosvix-python-sdk/{get_version()}",
                }
                # Project scope (parity with the TS SDK). Only sent when configured.
                if self.config.project_id:
                    headers["X-Project-Id"] = self.config.project_id
                req = urllib.request.Request(
                    self.config.endpoint,
                    data=body,
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    if 200 <= resp.status < 300:
                        return
                    # 4xx = no retry, 5xx = retry
                    if 400 <= resp.status < 500:
                        logger.warning(
                            "argosvix ingest rejected (%s): %s", resp.status, resp.read()[:200]
                        )
                        return
                    last_err = RuntimeError(f"ingest returned {resp.status}")
            except urllib.error.HTTPError as e:
                if 400 <= e.code < 500:
                    logger.warning("argosvix ingest 4xx (%s): %s", e.code, e.reason)
                    return
                last_err = e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last_err = e
            if attempt < attempts:
                # exponential backoff = 0.2s * attempt
                time.sleep(0.2 * attempt)
        if last_err is not None:
            logger.warning(
                "argosvix ingest failed after %d attempts: %s", attempts, last_err
            )
