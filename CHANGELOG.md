# Changelog

All notable changes to `argosvix` (Python SDK) are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project adheres to [PEP 440](https://peps.python.org/pep-0440/) versioning.

## 0.5.14 (2026-09-03)

### Added
- Meta Muse Spark support (9th provider). `wrap()` detects the Meta Model API
  host (`api.meta.ai`, OpenAI-compatible) and records with provider "meta";
  `muse-spark-1.3` / `1.2` / `1.1` pricing ($1.25 / $4.25 / $0.15 cached input
  per 1M) and the `-contributor` variants ($0.10 / $0.20 / $0.002) match the
  TypeScript SDK. The LiteLLM callback maps the `meta` identifier to "meta".

## 0.5.13 (2026-08-28)

- fix: async クライアントのラッパー選択を修正。openai 3.x / anthropic 1.x 世代の async メソッドは functools.wraps 装飾の同期関数越しに公開されるため、素の `inspect.iscoroutinefunction()` が False を返し、AsyncOpenAI / AsyncAnthropic などに同期ラッパーが当たって記録が壊れていた(usage が読めず latency もほぼ 0 で記録)。`__wrapped__` 連鎖を剥がして再判定する `_is_async_callable()` に全 7 箇所の判定を置換。`@observe` デコレーターの async 判定も同じ規則に統一
- anthropic Python SDK v1.0(httpx2 移行 / Text Completions 削除 / サンプリング引数削除)との互換を実物 1.1.0 で確認(パッチポイント + 全テスト)
- meta: PyPI の Development Status classifier を 3 - Alpha から 4 - Beta に引き上げ

## 0.5.12 (2026-08-23)

- pricing: GPT-5.6 Sol の値下げを反映(入力 $5→$4 / 出力 $30→$20 / キャッシュ入力 $0.5→$0.4、長文コンテキストは 2x/1.5x 規則のまま $8/$30/$0.8)。公式モデルページ・料金ページの実読で照合。プロモ価格(少なくとも 2026-11-21 まで)である旨は公式に明記


## [0.5.11] - 2026-08-05

### Added
- Alibaba Qwen support (8th provider). `wrap()` detects DashScope hosts and
  records with provider "alibaba"; `qwen3.8-max` pricing ($2 / $6 / $0.25
  implicit-cache read per 1M) matches the TypeScript SDK. The LiteLLM callback
  maps the `dashscope` (and `qwen`) identifiers to "alibaba".

## [0.5.10] - 2026-07-31

### Changed
- Pricing: OpenAI cut GPT-5.6 Luna by 80% and Terra by 20% on 2026-07-30; the
  built-in pricing table now matches the official page. Luna: $0.20 in / $0.02
  cached / $1.20 out per 1M (long context $0.40 / $0.04 / $1.80). Terra: $2.00 in /
  $0.20 cached / $12.00 out per 1M (long context $4.00 / $0.40 / $18.00). Sol and
  GPT-5.5 are unchanged. Verified against developers.openai.com/api/docs/pricing.

## [0.4.3a0] - 2026-06-27

### Added
- **`with_span` — typed nested observations from your code** (parity with the TS SDK).
  `with with_span(type, name): ...` records a typed observation (start, latency, status,
  error) and nests any LLM calls made inside under that span, so the trace shows the full
  agent tree. Auto-opens a trace if none is active; follows `await` via `contextvars`.
  - New exports: `with_span`, `ObservationRecord`.
  - The span's `error` is auto-captured and length-capped. `metadata` is for non-sensitive
    structured attributes only (counts, sizes) — do not put raw content there.
  - Observations ride the same ingest path as call records. With multiple wrapped clients
    using different API keys, span observations are not emitted (to avoid the wrong
    account); use one wrapped client per process for spans.

### Fixed
- `Recorder.close()` now flushes buffered records/observations before marking the recorder
  closed (previously it could drop the final batch).

## [0.4.2a0] - 2026-06-27

### Added
- **Automatic trace context propagation** (`with_trace`), parity with the TS SDK. Wrap a
  unit of work in `with with_trace():` and every LLM call inside is grouped under one trace
  with no manual `trace_id` threading; each call gets its own span. Built on `contextvars`,
  so it follows `await` / `asyncio.Task` automatically (no runtime flag needed).
  - New exports: `with_trace`, `get_ambient_trace_context`, `TraceContext`.
  - Precedence: explicit `config.trace_id` > ambient `with_trace` > none. Opt out with
    `config.auto_context = False`. Streaming calls snapshot their trace at call entry, so a
    stream consumed outside the `with_trace` block is still attributed correctly.
  - Note: `contextvars` does not auto-propagate into `run_in_executor` / thread pools; wrap
    the offloaded call with `contextvars.copy_context().run(...)` if you need the trace there.

## [0.4.1a0] - 2026-06-27

### Added
- **Prompt-caching cost & savings tracking** (parity with the TS SDK). Captures cached
  read/write tokens for OpenAI / Anthropic / Gemini and records discounted cost plus the
  amount saved by caching. New `LlmCallRecord` fields `cached_read_tokens`,
  `cached_write_tokens`, `cache_savings_usd`; new helper `calculate_cost_with_cache()`.
  Per-provider multipliers verified against official pricing on 2026-06-27.
- **Streaming call recording.** `stream=True` responses (and Gemini
  `generate_content_stream`) are now wrapped by a transparent proxy that records once on
  completion, error, or early exit (break / close / `with` exit / GC) for OpenAI /
  Anthropic / Gemini, sync and async — closing the parity gap with the TS SDK. Cached
  tokens are captured on streams too.
  - OpenAI streams only emit usage when `stream_options={"include_usage": True}` is set;
    without it the call is still recorded (count / latency) with zero tokens.
  - `asyncio.CancelledError` (client disconnect / timeout) is recorded, not dropped.
  - Not yet recorded (a warning is logged when present): Anthropic `messages.stream()`
    context-manager helper, Mistral `chat.stream`.

## [0.4.0a2] - 2026-06-17

### Added
- **Automatic end-user attribution** (`capture_user_id`, default `True`): the wrapper
  reads each provider's opaque end-user identifier and records it as the `userId` tag,
  so per-user breakdowns in the dashboard (`/users`) work with zero extra config when the
  app already passes one. Captured fields: OpenAI `safety_identifier`, Anthropic
  `metadata.user_id`.
  - The legacy OpenAI `user` field is intentionally **not** auto-captured (it commonly
    holds PII such as email / raw IDs). Pass `tags["userId"]` explicitly to record it.
  - An explicit `tags["userId"]` always wins; values are truncated to 256 chars; Gemini /
    Mistral are no-ops. Set `capture_user_id=False` to disable.
  - For Anthropic the shared `metadata` dict is snapshotted at call entry so concurrent
    mutation during the `await` cannot misattribute the `userId`.

## [0.4.0a1] - 2026-05-29

### Added
- **Async wrap for Gemini and Mistral**: complete the async matrix for all four providers.
  - Gemini = `client.aio.models.generate_content` (google-genai) is now detected and wrapped alongside the sync API. A single `wrap()` call covers both code paths.
  - Mistral = `client.chat.complete_async` (mistralai 1.x) is wrapped in addition to `chat.complete`. The same Mistral client object exposes both, so both get patched.
- Provider-table in README updated to reflect full async support; Phase 5 backlog now lists streaming + Responses API only.

## [0.3.0a1] - 2026-05-29

### Added
- **Async wrap for OpenAI and Anthropic**: `inspect.iscoroutinefunction` detection auto-dispatches to async or sync wrapper. AsyncOpenAI / AsyncAnthropic clients are wrapped seamlessly.
- Stream-mode safety check on async path: `stream=True` calls warn once per provider and skip recording (instead of silently posting 0-token records).
- `__version__` and `User-Agent` header bumped accordingly.

### Fixed
- Dashboard MCP onboarding hint clarifies that some MCP clients prefix tool names with `argosvix::` instead of hardcoding `argosvix__` (cross-client convention difference).

## [0.2.0a1] - 2026-05-29

### Added
- **Phase 2 providers**: Anthropic, Google Gemini, and Mistral sync wrap.
  - Anthropic = `client.messages.create`
  - Gemini = `client.models.generate_content` (google-genai), with fallback to legacy `GenerativeModel.generate_content`
  - Mistral = `client.chat.complete`
- Shape-based provider detection fallback for adapter or proxy clients whose constructor name doesn't include the provider keyword.

### Fixed
- `wrap()` is now genuinely idempotent: each `_wrap_<provider>` returns a boolean indicating whether monkeypatching succeeded, and the wrap marker is only set on success. Previous behavior could mark a client as wrapped even after a no-op fall-through, blocking a re-wrap attempt.
- All providers warn once and skip recording when called with `stream=True` (previously silent 0-token records).

## [0.1.0a1] - 2026-05-29

### Added
- Initial Phase 1 alpha release.
- OpenAI sync `client.chat.completions.create` wrap.
- Buffered ingest to `https://ingest.argosvix.com/v1/ingest` with periodic flush, retry on 5xx, and `atexit` flush for short-lived processes.
- Pricing table mirroring `@argosvix/sdk` (JS) across all four providers.
- `LlmCallRecord` dataclass with camelCase wire-format serialization that matches the backend ingest contract.
- 27 pytest cases covering pricing, type serialization, and wrap behavior.
