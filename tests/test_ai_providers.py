"""AI provider configuration (Gemini / Groq / OpenAI) and the provider-agnostic client.

No network calls: the OpenAI SDK client is replaced by small fakes.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from config.settings import AI_PROVIDERS, ConfigurationError, Settings, resolve_ai_settings
from src.ai_client import AIClient, AIUnavailableError

AI_VARS = ("AI_PROVIDER", "AI_API_KEY", "AI_MODEL", "GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "OPENAI_MODEL")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in AI_VARS:
        monkeypatch.delenv(var, raising=False)


# -- configuration -------------------------------------------------------------

def test_no_key_means_ai_off():
    assert resolve_ai_settings() == (None, None, "")


def test_gemini_key_alone_selects_gemini(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    provider, key, model = resolve_ai_settings()
    assert provider.key == "gemini" and key == "g-key" and model == "gemini-3.5-flash"
    assert provider.base_url.startswith("https://generativelanguage.googleapis.com/")


def test_explicit_provider_with_generic_key(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "Groq")
    monkeypatch.setenv("AI_API_KEY", "q-key")
    provider, key, model = resolve_ai_settings()
    assert provider.key == "groq" and key == "q-key" and model == "openai/gpt-oss-120b"


def test_model_override(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("AI_API_KEY", "k")
    monkeypatch.setenv("AI_MODEL", "gemini-2.5-flash")
    assert resolve_ai_settings()[2] == "gemini-2.5-flash"


def test_old_openai_settings_still_work(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "o-key")
    monkeypatch.setenv("OPENAI_MODEL", "my-model")
    provider, key, model = resolve_ai_settings()
    assert provider.key == "openai" and key == "o-key" and model == "my-model"


def test_provider_none_disables_ai(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "none")
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    assert resolve_ai_settings()[0] is None


def test_unknown_provider_is_rejected(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "skynet")
    with pytest.raises(ConfigurationError, match="not supported"):
        resolve_ai_settings()


def test_provider_without_key_is_off(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    provider, key, _ = resolve_ai_settings()
    assert provider.key == "gemini" and key is None
    assert not make_settings("gemini", None).ai_enabled


# -- client --------------------------------------------------------------------

class Answer(BaseModel):
    summary: str
    points: list[str] = []


class StatusError(Exception):
    def __init__(self, status: int, message: str = "error"):
        super().__init__(message)
        self.status_code = status


class FakeChat:
    """Stands in for client.chat.completions; replays scripted outcomes."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=outcome), finish_reason="stop")])


def make_settings(provider: str, key: str | None = "k") -> Settings:
    p = AI_PROVIDERS[provider]
    return Settings(supabase_url="https://x.supabase.co", supabase_anon_key="anon", ai_api_key=key, ai_model=p.default_model,
                    organisation_name="Org", max_upload_mb=5, ai_timeout_seconds=30, ai_provider=p)


GOOD = json.dumps({"summary": "Clear answers", "points": ["Gave an example"]})


@pytest.mark.parametrize("provider", ["gemini", "groq"])
def test_chat_providers_return_validated_json(provider):
    fake = FakeChat([GOOD])
    client = AIClient(make_settings(provider), client=fake)
    result = client.generate(task="t", payload="p", output_model=Answer)
    assert result.summary == "Clear answers"
    call = fake.calls[0]
    assert call["model"] == AI_PROVIDERS[provider].default_model
    assert call["response_format"]["type"] == "json_schema"
    assert "Respond with a single JSON object" in call["messages"][0]["content"]


def test_falls_back_when_provider_rejects_options():
    fake = FakeChat([StatusError(400, "Unknown parameter: reasoning_effort"), "```json\n" + GOOD + "\n```"])
    result = AIClient(make_settings("gemini"), client=fake).generate(task="t", payload="p", output_model=Answer)
    assert result.points == ["Gave an example"]
    assert fake.calls[1]["response_format"] == {"type": "json_object"}
    assert "reasoning_effort" not in fake.calls[1]


def test_last_resort_sends_plain_request():
    fake = FakeChat([StatusError(400), StatusError(400), GOOD])
    AIClient(make_settings("groq"), client=fake).generate(task="t", payload="p", output_model=Answer)
    assert "response_format" not in fake.calls[2]


@pytest.mark.parametrize("error, message", [
    (StatusError(429, "Resource exhausted"), "free limit"),
    (StatusError(401, "Invalid API key"), "API key was rejected"),
    (StatusError(404, "model not found"), "model"),
    (ConnectionError("network down"), "could not be reached"),
])
def test_errors_are_friendly_and_not_retried(error, message):
    fake = FakeChat([error])
    with pytest.raises(AIUnavailableError, match=message):
        AIClient(make_settings("gemini"), client=fake).generate(task="t", payload="p", output_model=Answer)
    assert len(fake.calls) == 1


def test_invalid_json_is_rejected():
    fake = FakeChat(["Sorry, I cannot help with that."])
    with pytest.raises(AIUnavailableError, match="could not be understood"):
        AIClient(make_settings("gemini"), client=fake).generate(task="t", payload="p", output_model=Answer)


def test_openai_uses_responses_api_with_store_false():
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(output_text=GOOD)

    fake = SimpleNamespace(responses=SimpleNamespace(create=create))
    AIClient(make_settings("openai"), client=fake).generate(task="t", payload="p", output_model=Answer)
    assert calls[0]["store"] is False and calls[0]["text"]["format"]["type"] == "json_schema"


def test_groq_sends_shorter_resume_text():
    from src.resume_analyzer import AIResumeReview, ExtractionResult, ai_review_resume, analyse_resume

    sent = []

    class Capture:
        max_input_chars = AI_PROVIDERS["groq"].max_input_chars

        def generate(self, *, task, payload, output_model, max_output_tokens=0):
            sent.append(payload)
            return AIResumeReview()

    text = "Projects\nBuilt a dashboard with SQL and Excel. " * 600
    review = analyse_resume(ExtractionResult(text=text, file_type="pdf", page_count=1), "Data Analyst")
    ai_review_resume(Capture(), text, review)
    resume_part = sent[0].split("RESUME TEXT:\n", 1)[1]
    assert len(resume_part) <= 8000
