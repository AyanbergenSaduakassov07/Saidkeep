"""Cloud providers must only receive placeholders for known people."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from backend.ai import router
from backend.ai.base import ProviderConfig
from backend.ai.providers.anthropic_provider import AnthropicProvider
from backend.ai.providers.openai_compatible_provider import OpenAICompatibleProvider
from backend.ai.providers.openai_provider import OpenAIProvider
from backend.database import Organization, ProviderCall, User

NAMES = ("Айгерим Сәрсенбаева", "Иван Петров", "Alice Johnson")
MENTIONS = "Айгерим Сәрсенбаеваға, Ивану Петрову and Alice Johnson"
SYSTEM = "Alice Johnson chairs the meeting."


class Extracted(BaseModel):
    mentions: list[str]


class BudgetReview(BaseModel):
    title: str


@pytest.fixture
def org(db):
    organization = Organization(name="Test", slug="test-cloud-redaction")
    db.add(organization)
    db.flush()
    db.add_all(
        User(org_id=organization.id, email=f"person{i}@example.test", full_name=name) for i, name in enumerate(NAMES)
    )
    db.commit()
    return organization


def assert_no_names(text: str) -> None:
    assert all(token not in text for name in NAMES for token in name.split())
    assert "[person" in text


@pytest.mark.parametrize("provider_type", [OpenAIProvider, OpenAICompatibleProvider, AnthropicProvider])
@pytest.mark.parametrize("operation", ["answer", "extract"])
@pytest.mark.asyncio
async def test_cloud_call_redacts_prompt_and_system_and_restores_output(db, org, provider_type, operation):
    router.set_policy(db, org.id, operation, router.CLOUD_ALLOWED)
    provider = provider_type(
        ProviderConfig(name="test", model="test", api_key_env="UNUSED", base_url="https://example.test")
    )
    seen = []

    async def create(*, messages, **kwargs):
        seen.extend(message["content"] for message in messages)
        if "system" in kwargs:
            seen.append(kwargs["system"])
        prompt = next(message["content"] for message in messages if message["role"] == "user")
        if provider_type is AnthropicProvider:
            block = (
                SimpleNamespace(type="tool_use", name="record_extraction", input={"mentions": [prompt]})
                if operation == "extract"
                else SimpleNamespace(type="text", text=prompt)
            )
            return SimpleNamespace(content=[block], model="test")
        content = json.dumps({"mentions": [prompt]}) if operation == "extract" else prompt
        choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="test")

    provider._client = SimpleNamespace(
        messages=SimpleNamespace(create=create),
        chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
    )
    if operation == "extract":
        result = await provider.extract(MENTIONS, Extracted, system=SYSTEM)
        assert result.mentions == [MENTIONS]
    else:
        result = await provider.generate(MENTIONS, system=SYSTEM)
        assert result.text == MENTIONS

    assert_no_names("\n".join(seen))
    call = db.query(ProviderCall).one()
    assert call.is_cloud and call.redaction_enabled
    assert call.redactions_applied == 8
    if (provider_type, operation) != (OpenAICompatibleProvider, "extract"):
        assert call.characters_sent == sum(map(len, seen))


@pytest.mark.asyncio
async def test_stream_restores_tokens_split_across_chunks(db, org):
    provider = OpenAIProvider(ProviderConfig(name="openai", model="test", api_key_env="UNUSED"))

    async def create(*, messages, **kwargs):
        prompt = messages[-1]["content"]
        assert_no_names(prompt)

        async def stream():
            for character in prompt:
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=character))])

        return stream()

    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    chunks = [chunk async for chunk in provider.generate_stream(MENTIONS)]
    assert "".join(chunks) == MENTIONS


@pytest.mark.asyncio
async def test_embedding_redacts_names_but_loopback_receives_originals(db, org):
    seen = []

    async def create(**kwargs):
        seen.extend(kwargs["input"])
        return SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[1.0])])

    for url in ("https://example.test", "http://localhost:11434"):
        config = ProviderConfig(name="openai", model="test", api_key_env="UNUSED", base_url=url)
        provider = OpenAIProvider(config)
        provider._client = SimpleNamespace(embeddings=SimpleNamespace(create=create))
        assert await provider.embed([MENTIONS]) == [[1.0]]

    assert_no_names(seen[0])
    assert seen[1] == MENTIONS


@pytest.mark.asyncio
async def test_google_translate_only_receives_placeholders(db, org, monkeypatch):
    import httpx

    from backend.live.translate import GoogleTranslator
    from backend.meetings import redaction

    router.set_policy(db, org.id, "translate", router.CLOUD_ALLOWED)
    load_roster = redaction._name_pattern
    lookups = []

    def load_once():
        lookups.append(True)
        return load_roster()

    monkeypatch.setattr(redaction, "_name_pattern", load_once)

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert_no_names(body["q"])
        return httpx.Response(200, json={"data": {"translations": [{"translatedText": body["q"]}]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        translator = GoogleTranslator(api_key="test", client=client)
        assert await translator.translate(MENTIONS, source=None, targets=["en", "ru"], context=[]) == {
            "en": MENTIONS,
            "ru": MENTIONS,
        }
        assert len(lookups) == 1
        assert await translator.translate(MENTIONS, source=None, targets=["en"], context=[]) == {"en": MENTIONS}
        assert len(lookups) == 2

    calls = db.query(ProviderCall).all()
    assert len(calls) == 3
    assert all(call.is_cloud and call.redaction_enabled and call.redactions_applied == 6 for call in calls)


@pytest.mark.asyncio
async def test_cloud_call_stops_when_roster_lookup_fails(db, org, monkeypatch):
    from backend.meetings import redaction

    provider = OpenAIProvider(ProviderConfig(name="openai", model="test", api_key_env="UNUSED"))

    def broken_roster():
        raise RuntimeError("roster unavailable")

    def unexpected_client():
        pytest.fail("provider was called without redaction")

    monkeypatch.setattr(redaction, "_name_pattern", broken_roster)
    monkeypatch.setattr(provider, "_get_client", unexpected_client)
    with pytest.raises(RuntimeError, match="roster unavailable"):
        await provider.generate(MENTIONS)


@pytest.mark.parametrize(
    "surface", ["Айгеримдікі", "Айгеримдерге", "Петровтардың", "Иванович", "Ивановна", "ИВАН", "иван"]
)
def test_roster_matches_inflected_names(db, org, surface: str) -> None:
    from backend.meetings.redaction import redact_names

    protected, names = redact_names(surface)
    assert names == {protected: surface}


@pytest.mark.parametrize("enabled", [False, True])
def test_audit_records_redaction_state_for_unknown_host(db, org, monkeypatch, enabled: bool) -> None:
    from backend.meetings.egress_log import logged_text_call
    from backend.meetings.redaction import ENV_FLAG

    monkeypatch.setenv(ENV_FLAG, str(int(enabled)))
    with logged_text_call("test", "answer", texts=["No roster names"], endpoint_host=None):
        pass
    call = db.query(ProviderCall).one()
    assert call.is_cloud
    assert call.redaction_enabled is enabled
    assert call.redactions_applied == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["omit", "mangle"])
@pytest.mark.parametrize("mixed_targets", [False, True])
async def test_google_rejects_damaged_placeholders(db, org, damage: str, mixed_targets: bool) -> None:
    import httpx

    from backend.live.translate import GoogleTranslator, TranslationError

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        protected = body["q"]
        assert_no_names(protected)
        text = "translation" if damage == "omit" else protected.replace("[person:", "[ personne :")
        if body["target"] == "ru":
            text = protected
        return httpx.Response(200, json={"data": {"translations": [{"translatedText": text}]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        translator = GoogleTranslator(api_key="test", client=client)
        if mixed_targets:
            assert await translator.translate(MENTIONS, source=None, targets=["en", "ru"], context=[]) == {
                "ru": MENTIONS
            }
        else:
            with pytest.raises(TranslationError, match="placeholder"):
                await translator.translate(MENTIONS, source=None, targets=["en"], context=[])

    assert sorted(call.succeeded for call in db.query(ProviderCall).all()) == (
        [False, True] if mixed_targets else [False]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["generate", "generate_stream", "extract"])
async def test_openai_accepts_replies_omitting_input_names(db, org, operation: str) -> None:
    provider = OpenAIProvider(ProviderConfig(name="openai", model="test", api_key_env="UNUSED"))
    summary = "The budget was discussed."
    title = "Budget review"

    async def create(*, messages, **kwargs):
        assert_no_names(messages[-1]["content"])
        if operation == "generate_stream":

            async def stream():
                for delta in ("The budget ", "was discussed."):
                    yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=delta))])

            return stream()
        content = json.dumps({"title": title}) if operation == "extract" else summary
        choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="test")

    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    prompt = "Айгерим and Петров discussed the budget."
    if operation == "extract":
        assert (await provider.extract(prompt, BudgetReview)).title == title
    elif operation == "generate_stream":
        assert "".join([chunk async for chunk in provider.generate_stream(prompt)]) == summary
    else:
        assert (await provider.generate(prompt)).text == summary
    assert db.query(ProviderCall).one().succeeded is True


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["generate", "generate_stream", "extract"])
async def test_openai_rejects_damaged_placeholders(db, org, operation: str) -> None:
    from backend.ai.base import ProviderError

    provider = OpenAIProvider(ProviderConfig(name="openai", model="test", api_key_env="UNUSED"))

    async def create(*, messages, **kwargs):
        prompt = messages[-1]["content"]
        assert_no_names(prompt)
        damaged = prompt.replace("[person:", "[ personne :", 1)
        if operation == "generate_stream":

            async def stream():
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=damaged))])

            return stream()
        content = json.dumps({"mentions": [damaged]}) if operation == "extract" else damaged
        choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="test")

    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    chunks = []

    async def invoke() -> None:
        if operation == "extract":
            await provider.extract(MENTIONS, Extracted)
        elif operation == "generate_stream":
            async for chunk in provider.generate_stream(MENTIONS):
                chunks.append(chunk)
        else:
            await provider.generate(MENTIONS)

    with pytest.raises(ProviderError, match="placeholder"):
        await invoke()
    assert not chunks
    assert db.query(ProviderCall).one().succeeded is False


@pytest.mark.asyncio
@pytest.mark.parametrize("omit_from_target", [True, False])
async def test_llm_translation_checks_current_tokens_in_each_target(db, org, omit_from_target: bool) -> None:
    from backend.ai.base import ProviderError
    from backend.live.translate import LLMTranslator

    provider = OpenAIProvider(ProviderConfig(name="openai", model="test", api_key_env="UNUSED"))

    async def create(*, messages, **kwargs):
        prompt = json.loads(messages[-1]["content"])
        assert_no_names(prompt["current"])
        assert_no_names(prompt["previous"][0])
        content = json.dumps(
            {
                "translations": [
                    {"lang": "en", "text": prompt["current"]},
                    {"lang": "ru", "text": "missing" if omit_from_target else prompt["current"]},
                ]
            }
        )
        choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")
        return SimpleNamespace(choices=[choice], model="test")

    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    translator = LLMTranslator(provider)
    args = {"source": "kk", "targets": ["en", "ru"], "context": ["Earlier Alice Johnson spoke"]}
    current = "Айгеримдікі"
    if omit_from_target:
        with pytest.raises(ProviderError, match="placeholder"):
            await translator.translate(current, **args)
    else:
        assert await translator.translate(current, **args) == {"en": current, "ru": current}
