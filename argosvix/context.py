"""Automatic trace context propagation (Python).

The current trace / span is kept in ``contextvars``, so wrapped LLM calls
automatically belong to (nest inside) the surrounding trace without explicitly
passing a trace_id. Without this, the trace UI and database would stay empty in
real-world use even though they are implemented, since IDs would have to be
threaded through by hand.

``contextvars`` is in the standard library and propagates automatically across
``await`` / ``asyncio.Task``, so there is no runtime constraint like
AsyncLocalStorage on the TS side. ``with_trace`` groups multiple LLM calls into
one trace; ``with_span`` represents intermediate spans and emits observations.
"""

from __future__ import annotations

import contextvars
import functools
import inspect
import logging
import time
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Protocol, TypeVar

from argosvix.recorder import generate_id, now_iso
from argosvix.types import ObservationRecord


class _ObservationSink(Protocol):
    def record_observation(self, obs: ObservationRecord) -> None: ...

    @property
    def observations_enabled(self) -> bool: ...

    @property
    def observations_routing_key(self) -> str | None: ...


_observation_sinks: list[_ObservationSink] = []
_warned_multi_account = False


def _register_observation_sink(sink: _ObservationSink) -> None:
    """Register a destination for observations emitted by with_span (wrap() registers its own recorder)."""
    if sink not in _observation_sinks:
        _observation_sinks.append(sink)


def _reset_observation_sinks() -> None:
    """Test-only: clear the registry (production assumes one wrap per process)."""
    global _warned_multi_account
    _observation_sinks.clear()
    _warned_multi_account = False


def _pick_observation_sink() -> _ObservationSink | None:
    """Pick a single destination. If the enabled sinks all belong to one account
    (same routing key), send to it. When different accounts (different api_keys) are
    mixed, do not send at all — to avoid cross-account emission — and warn once."""
    global _warned_multi_account
    enabled = [s for s in _observation_sinks if s.observations_enabled]
    if not enabled:
        return None
    keys = {s.observations_routing_key for s in enabled}
    if len(keys) > 1:
        if not _warned_multi_account:
            _warned_multi_account = True
            logging.getLogger("argosvix").warning(
                "with_span: multiple wrapped clients with different API keys detected — "
                "observations are not emitted to avoid sending them to the wrong account. "
                "Use one wrapped client per process for span observations."
            )
        return None
    return enabled[0]


@dataclass
class TraceContext:
    trace_id: str
    span_id: str | None = None
    """Current parent span. Generations directly below it use this as parent_span_id. None when directly under the trace."""


_current: contextvars.ContextVar[TraceContext | None] = contextvars.ContextVar(
    "argosvix_trace_context", default=None
)


def get_ambient_trace_context() -> TraceContext | None:
    """The current ambient trace context (non-None inside with_trace)."""
    return _current.get()


# Propagation of the prompt version ID into calls. Wrapped LLM calls made inside
# with_prompt automatically get a ``prompt`` tag (e.g. "support-bot@v3"). This enables
# per-version quality/cost comparison and a direct correlation between quality drift
# and deploys (previously only time-based correlation was possible).
# Independent of the trace ContextVar (with_prompt works on its own).
_current_prompt: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "argosvix_prompt_context", default=None
)


def get_ambient_prompt_tag() -> str | None:
    """The current ambient prompt tag (non-None inside with_prompt)."""
    return _current_prompt.get()


@contextmanager
def with_prompt(prompt: Any) -> Iterator[str]:
    """Open a prompt boundary. Wrapped LLM calls inside the block automatically get
    ``{name}@v{version}`` in tags["prompt"] (an explicit tags["prompt"] from the
    caller takes precedence). The return value of ``resolve_prompt()`` can be passed
    directly.

    Args:
        prompt: A ResolvedPrompt, a dict or object with ``{"name", "version"}``, or
            a tag string (a direct "support-bot@v3").

    Yields:
        The resolved tag string.
    """
    if isinstance(prompt, str):
        tag = prompt
    else:
        if isinstance(prompt, Mapping):
            name, version = prompt.get("name"), prompt.get("version")
        else:
            name = getattr(prompt, "name", None)
            version = getattr(prompt, "version", None)
        if name is None or version is None:
            raise TypeError(
                "with_prompt: prompt must be a tag string, a ResolvedPrompt, "
                "or an object with name/version"
            )
        tag = f"{name}@v{version}"
    token = _current_prompt.set(tag)
    try:
        yield tag
    finally:
        _current_prompt.reset(token)


@contextmanager
def pin_context(
    ctx: TraceContext | None, prompt_tag: str | None = None
) -> Iterator[None]:
    """Temporarily pin the given trace / prompt context as ambient (used for stream
    entry snapshots).

    A stream may be consumed later (outside with_trace / inside another trace), so the
    record written at finalize time must reproduce the context at the entry point.
    ctx=None means "no trace at entry" (standalone), so the record is not wrongly
    absorbed even when the stream is consumed inside another trace. prompt_tag likewise
    reproduces the with_prompt at entry (None means no prompt at entry; consumption
    inside a different with_prompt does not mistag).
    """
    token = _current.set(ctx)
    prompt_token = _current_prompt.set(prompt_tag)
    try:
        yield
    finally:
        _current_prompt.reset(prompt_token)
        _current.reset(token)


@contextmanager
def with_trace(trace_id: str | None = None) -> Iterator[str]:
    """Open a trace boundary. Wrapped LLM calls inside the block automatically belong
    to the same trace_id (grouping one agent run / one request into one trace). For
    nested boundaries, the inner one wins. Because this is contextvars-based, it
    follows across awaits, as in ``with with_trace(): await client...``.

    Args:
        trace_id: Explicit trace_id (auto-generated when omitted).

    Yields:
        The resolved trace_id.
    """
    tid = trace_id or generate_id()
    # A new trace boundary has no parent span (generations directly below become the trace root).
    token = _current.set(TraceContext(trace_id=tid))
    try:
        yield tid
    finally:
        _current.reset(token)


@contextmanager
def with_span(
    type: str,
    name: str,
    metadata: dict[str, Any] | None = None,
    tags: dict[str, str] | None = None,
) -> Iterator[str]:
    """Open an intermediate span (retrieval / tool / agent / chain / event / span) and
    emit an observation. Wrapped LLM calls inside the block nest as children of this
    span. Status / latency are finalized and recorded when the block ends
    (status=error on exception).

    When there is no trace context, a new trace is opened automatically (this span
    becomes the trace root).

    Args:
        type: Observation kind (span/event/retrieval/tool/agent/chain).
        name: Display name (e.g. "retrieve_docs").
        metadata: Non-sensitive structured attributes only (counts / sizes etc.; no
            raw content / PII).
        tags: Arbitrary tags.

    Yields:
        The resolved span_id.
    """
    ambient = _current.get()
    trace_id = ambient.trace_id if ambient else generate_id()
    span_id = generate_id()
    parent_span_id = ambient.span_id if ambient else None
    start_perf = time.perf_counter()
    start_time = now_iso()
    token = _current.set(TraceContext(trace_id=trace_id, span_id=span_id))
    status = "ok"
    error: str | None = None
    try:
        yield span_id
    except Exception as exc:  # noqa: BLE001 - record the status and re-raise
        status = "error"
        error = str(exc)[:500]
        raise
    finally:
        _current.reset(token)
        sink = _pick_observation_sink()
        if sink is not None:
            sink.record_observation(
                ObservationRecord(
                    id=span_id,
                    type=type,
                    trace_id=trace_id,
                    span_id=span_id,
                    parent_span_id=parent_span_id,
                    name=name,
                    status=status,
                    start_time=start_time,
                    end_time=now_iso(),
                    latency_ms=int((time.perf_counter() - start_perf) * 1000),
                    error=error,
                    metadata=metadata,
                    tags=tags,
                )
            )


_F = TypeVar("_F", bound=Callable[..., Any])


def observe(
    fn: _F | None = None,
    *,
    name: str | None = None,
    type: str = "span",
    metadata: dict[str, Any] | None = None,
    tags: dict[str, str] | None = None,
) -> _F | Callable[[_F], _F]:
    """Decorator that instruments any function as a span (the decorator form of
    ``with_span``).

    Each call of the decorated function runs inside ``with_span``, and wrapped LLM
    calls inside nest as children of this span. Both sync and async functions are
    supported (async latency includes time until completion). Both ``@observe``
    (bare) and ``@observe(name=..., type=...)`` forms are supported.

    Usage::

        @observe(type="retrieval")
        async def retrieve(q: str) -> list[str]:
            return await db.search(q)

        with with_trace():
            await retrieve("hello")

    Args:
        name: Display name (defaults to the function name).
        type: Observation kind (default "span").
        metadata: Non-sensitive structured attributes only (no raw content / PII).
        tags: Arbitrary tags.
    """

    def deco(func: _F) -> _F:
        span_name = name or getattr(func, "__name__", "anonymous")
        # client.py の _is_async_callable と同じ理由(functools.wraps 装飾の同期 proxy
        # 越しの async 関数は素の判定が False になり、span が await 前に閉じる)
        from argosvix.client import _is_async_callable

        if _is_async_callable(func):

            @functools.wraps(func)
            async def awrapper(*args: Any, **kwargs: Any) -> Any:
                with with_span(type, span_name, metadata=metadata, tags=tags):
                    return await func(*args, **kwargs)

            return awrapper  # type: ignore[return-value]

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with with_span(type, span_name, metadata=metadata, tags=tags):
                return func(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    # Bare @observe passes fn directly; @observe(...) has fn=None and returns deco.
    if fn is not None and callable(fn):
        return deco(fn)
    return deco
