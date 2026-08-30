"""Async wrap tests (dummy classes modeled after AsyncOpenAI / AsyncAnthropic)."""

from __future__ import annotations

import asyncio
from typing import Any

from argosvix import ArgosvixConfig, get_recorder, wrap


class FakeUsage:
    def __init__(self, prompt: int, completion: int) -> None:
        self.prompt_tokens = prompt
        self.completion_tokens = completion
        self.total_tokens = prompt + completion


class FakeOpenAIChatCompletion:
    def __init__(self, model: str, prompt: int, completion: int) -> None:
        self.model = model
        self.usage = FakeUsage(prompt, completion)


class FakeAsyncCompletions:
    async def create(self, **kwargs: Any) -> FakeOpenAIChatCompletion:
        await asyncio.sleep(0)
        return FakeOpenAIChatCompletion(model=kwargs["model"], prompt=11, completion=22)


class FakeAsyncChat:
    def __init__(self) -> None:
        self.completions = FakeAsyncCompletions()


class AsyncOpenAI:
    """Fake AsyncOpenAI = chat.completions.create is coroutine. Detected as openai provider."""

    def __init__(self) -> None:
        self.chat = FakeAsyncChat()


def test_openai_async_wrap_records_via_await() -> None:
    client = AsyncOpenAI()
    wrap(
        client,
        ArgosvixConfig(
            api_key="argosvix_live_test",
            tags={"runtime": "asyncio"},
            flush_interval_ms=60_000,
        ),
    )

    async def run() -> Any:
        return await client.chat.completions.create(
            model="gpt-5.5",
            messages=[{"role": "user", "content": "hi"}],
        )

    resp = asyncio.run(run())
    assert resp.model == "gpt-5.5"

    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.provider == "openai"
    assert record.prompt_tokens == 11
    assert record.completion_tokens == 22
    assert record.tags == {"runtime": "asyncio"}
    rec.close()


# ----------------------------------------------------------------------
# Anthropic async
# ----------------------------------------------------------------------


class FakeAnthropicUsage:
    def __init__(self, prompt: int, completion: int) -> None:
        self.input_tokens = prompt
        self.output_tokens = completion


class FakeAnthropicMessage:
    def __init__(self, model: str, prompt: int, completion: int) -> None:
        self.model = model
        self.usage = FakeAnthropicUsage(prompt, completion)


class FakeAsyncAnthropicMessages:
    async def create(self, **kwargs: Any) -> FakeAnthropicMessage:
        await asyncio.sleep(0)
        return FakeAnthropicMessage(model=kwargs["model"], prompt=33, completion=44)


class AsyncAnthropic:
    def __init__(self) -> None:
        self.messages = FakeAsyncAnthropicMessages()


def test_anthropic_async_wrap_records_via_await() -> None:
    client = AsyncAnthropic()
    wrap(
        client,
        ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000),
    )

    async def run() -> Any:
        return await client.messages.create(
            model="claude-opus-4",
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=512,
        )

    resp = asyncio.run(run())
    assert resp.model == "claude-opus-4"

    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.provider == "anthropic"
    assert record.prompt_tokens == 33
    assert record.completion_tokens == 44
    rec.close()


def test_openai_async_error_path_records_then_raises() -> None:
    client = AsyncOpenAI()

    async def boom(**_kwargs: Any) -> FakeOpenAIChatCompletion:
        err = RuntimeError("simulated 503")
        err.status_code = 503  # type: ignore[attr-defined]
        raise err

    client.chat.completions.create = boom  # type: ignore[method-assign]

    wrap(
        client,
        ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000),
    )

    async def run() -> None:
        await client.chat.completions.create(
            model="gpt-5.5",
            messages=[{"role": "user", "content": "x"}],
        )

    import pytest

    with pytest.raises(RuntimeError, match="503"):
        asyncio.run(run())

    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    assert rec._buffer[0].error == "simulated 503"
    assert rec._buffer[0].error_details is not None
    assert rec._buffer[0].error_details.status_code == 503
    rec.close()


def test_openai_async_stream_call_skips_recording() -> None:
    client = AsyncOpenAI()
    wrap(
        client,
        ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000),
    )

    async def run() -> Any:
        return await client.chat.completions.create(
            model="gpt-5.5",
            messages=[{"role": "user", "content": "x"}],
            stream=True,
        )

    asyncio.run(run())
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 0
    rec.close()


# ----------------------------------------------------------------------
# Gemini async (google-genai client.aio.models.generate_content)
# ----------------------------------------------------------------------


class FakeGeminiUsage:
    def __init__(self, prompt: int, completion: int) -> None:
        self.prompt_token_count = prompt
        self.candidates_token_count = completion
        self.total_token_count = prompt + completion


class FakeGeminiResponse:
    def __init__(self, prompt: int, completion: int) -> None:
        self.usage_metadata = FakeGeminiUsage(prompt, completion)


class FakeGeminiAsyncModels:
    async def generate_content(self, model: str, contents: Any, **_kwargs: Any) -> FakeGeminiResponse:
        await asyncio.sleep(0)
        return FakeGeminiResponse(prompt=55, completion=66)


class FakeGeminiAioNamespace:
    def __init__(self) -> None:
        self.models = FakeGeminiAsyncModels()


class FakeGeminiSyncModels:
    def generate_content(self, model: str, contents: Any, **_kwargs: Any) -> FakeGeminiResponse:
        return FakeGeminiResponse(prompt=11, completion=22)


class GenAIClient:
    """Fake google-genai Client with both sync + async APIs."""

    def __init__(self) -> None:
        self.models = FakeGeminiSyncModels()
        self.aio = FakeGeminiAioNamespace()


def test_gemini_async_wrap_records_via_await() -> None:
    client = GenAIClient()
    wrap(
        client,
        ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000),
    )

    async def run_async() -> Any:
        return await client.aio.models.generate_content(
            model="gemini-2.5-flash",
            contents="hello",
        )

    resp = asyncio.run(run_async())
    assert resp.usage_metadata.total_token_count == 121

    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.provider == "gemini"
    assert record.prompt_tokens == 55
    assert record.completion_tokens == 66
    rec.close()


def test_gemini_sync_and_async_both_wrap() -> None:
    """After wrapping both APIs, calls through either sync or async are recorded."""
    client = GenAIClient()
    wrap(
        client,
        ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000),
    )

    client.models.generate_content(model="gemini-2.5-flash", contents="sync")

    async def run() -> None:
        await client.aio.models.generate_content(model="gemini-2.5-flash", contents="async")

    asyncio.run(run())

    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 2
    assert rec._buffer[0].prompt_tokens == 11
    assert rec._buffer[1].prompt_tokens == 55
    rec.close()


# ----------------------------------------------------------------------
# Mistral async (mistralai chat.complete_async)
# ----------------------------------------------------------------------


class FakeMistralUsage:
    def __init__(self, prompt: int, completion: int) -> None:
        self.prompt_tokens = prompt
        self.completion_tokens = completion
        self.total_tokens = prompt + completion


class FakeMistralResponse:
    def __init__(self, model: str, prompt: int, completion: int) -> None:
        self.model = model
        self.usage = FakeMistralUsage(prompt, completion)


class FakeMistralChat:
    def complete(self, **kwargs: Any) -> FakeMistralResponse:
        return FakeMistralResponse(model=kwargs["model"], prompt=7, completion=3)

    async def complete_async(self, **kwargs: Any) -> FakeMistralResponse:
        await asyncio.sleep(0)
        return FakeMistralResponse(model=kwargs["model"], prompt=70, completion=30)


class MistralWithAsync:
    def __init__(self) -> None:
        self.chat = FakeMistralChat()


def test_mistral_async_wrap_records_via_await() -> None:
    client = MistralWithAsync()
    wrap(
        client,
        ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000),
    )

    async def run() -> Any:
        return await client.chat.complete_async(
            model="mistral-large-latest",
            messages=[{"role": "user", "content": "hi"}],
        )

    resp = asyncio.run(run())
    assert resp.model == "mistral-large-latest"
    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 1
    record = rec._buffer[0]
    assert record.provider == "mistral"
    assert record.prompt_tokens == 70
    rec.close()


def test_mistral_sync_and_async_both_wrap() -> None:
    client = MistralWithAsync()
    wrap(
        client,
        ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000),
    )

    client.chat.complete(model="mistral-large-latest", messages=[])

    async def run() -> None:
        await client.chat.complete_async(model="mistral-large-latest", messages=[])

    asyncio.run(run())

    rec = get_recorder(client)
    assert rec is not None
    assert len(rec._buffer) == 2
    assert rec._buffer[0].prompt_tokens == 7
    assert rec._buffer[1].prompt_tokens == 70
    rec.close()


def test_anthropic_async_metadata_snapshot_against_mutation() -> None:
    # Even when a shared metadata dict is mutated during an await, the userId is
    # recorded with the value snapshotted at entry.
    md = {"user_id": "user_A"}
    client = AsyncAnthropic()

    async def mutating_create(**kwargs: Any) -> FakeAnthropicMessage:
        # Simulates the caller mutating the original metadata dict during the await.
        md["user_id"] = "user_B"
        await asyncio.sleep(0)
        return FakeAnthropicMessage(model=kwargs["model"], prompt=1, completion=1)

    client.messages.create = mutating_create  # type: ignore[method-assign]
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000))

    async def run() -> Any:
        return await client.messages.create(
            model="claude-opus-4",
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=64,
            metadata=md,
        )

    asyncio.run(run())
    rec = get_recorder(client)
    assert rec is not None
    assert rec._buffer[0].tags.get("userId") == "user_A"
    rec.close()


def test_async_create_behind_functools_wraps_uses_async_path() -> None:
    # openai 3.x / anthropic 1.x expose async methods through a functools.wraps
    # decorated sync function, so plain inspect.iscoroutinefunction() returns
    # False. Regression test for the unwrap-based detection (2026-08-28).
    import functools

    client = AsyncAnthropic()
    original = client.messages.create

    @functools.wraps(original)
    def decorated(*args: Any, **kwargs: Any) -> Any:
        return original(*args, **kwargs)

    client.messages.create = decorated  # type: ignore[method-assign]
    import inspect

    assert not inspect.iscoroutinefunction(client.messages.create)
    wrap(client, ArgosvixConfig(api_key="argosvix_live_test", flush_interval_ms=60_000))
    # The async wrapper must have been chosen (awaitable result + recorded usage).
    assert inspect.iscoroutinefunction(client.messages.create) or inspect.iscoroutinefunction(
        inspect.unwrap(client.messages.create)
    )

    async def run() -> Any:
        return await client.messages.create(model="claude-opus-4", max_tokens=8, messages=[])

    result = asyncio.run(run())
    assert result is not None
    # ガベージ記録でないこと(コルーチンから usage を読んだ場合は 0/unknown になる)
    rec = get_recorder(client)
    assert rec is not None
    record = rec._buffer[0]
    assert record.model == "claude-opus-4"
    assert record.prompt_tokens == 33
    assert record.completion_tokens == 44
    rec.close()
