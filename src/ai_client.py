"""Thin, safe wrapper around AI providers (Google Gemini, Groq or OpenAI).

All three are called through the OpenAI Python SDK: OpenAI with its Responses
API, and Gemini / Groq through their OpenAI-compatible chat-completions
endpoints (see ``config.settings.AI_PROVIDERS``).

Design rules
* AI is optional. If no AI key is configured every feature falls back to
  deterministic, rule-based output.
* All AI output is structured JSON validated with Pydantic; invalid output is
  rejected rather than shown.
* For OpenAI, ``store=False`` asks it not to retain the request. Free tiers of
  other providers may keep or use submitted content (see the provider note).
* Callers must redact personal data (see ``redact_pii``) before sending text.
* AI output is always a DRAFT; nothing here writes to the database.
"""

from __future__ import annotations

import json
import logging
import re
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from config.settings import Settings

logger = logging.getLogger(__name__)
ModelT = TypeVar("ModelT", bound=BaseModel)

EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Indian mobiles (5+5), NANP-style (3-3-4) and landlines with a leading 0 area
# code. Deliberately does NOT match year ranges such as "2022-2026".
PHONE_PATTERN = re.compile(
    r"(?<![\d.])(?:\+\d{1,3}[\s-]?)?"
    r"(?:\d{5}[\s-]?\d{5}|\(?\d{3}\)?[\s-]?\d{3}[\s-]?\d{4}|\(?0\d{2,4}\)?[\s-]?\d{3,4}[\s-]?\d{4})"
    r"(?![\d.])"
)
URL_QUERY_PATTERN = re.compile(r"(https?://\S+?)\?\S+")

FAIRNESS_INSTRUCTIONS = """
You assist a human trainer. Follow these rules strictly:
- Use ONLY the information provided. Never invent experience, skills, achievements, dates, observations or quotes.
- When information is absent, say the resume/notes provide no evidence — never conclude the person lacks the ability.
- Never state or imply that a person is employable or unemployable, hireable or not, or guaranteed a job.
- Never comment on or infer accent, caste, religion, gender, disability, age, appearance, health,
  family or socioeconomic background.
- Never treat nervousness or hesitation as lack of competence or dishonesty; never question honesty, personality or intelligence.
- Do not evaluate technical skills in depth; technical assessment is conducted separately.
- Write in clear, constructive, professional British/Indian English suitable for a student.
- Every output is a draft that the trainer will review and edit.
""".strip()


class AIUnavailableError(RuntimeError):
    """AI is not configured or the request failed; message is user-safe."""


def redact_pii(text: str, names: list[str] | None = None) -> str:
    """Replace emails, phone numbers, URL query strings and given names before sending to AI."""
    if not text:
        return ""
    redacted = EMAIL_PATTERN.sub("[EMAIL]", text)
    redacted = URL_QUERY_PATTERN.sub(r"\1", redacted)
    redacted = PHONE_PATTERN.sub("[PHONE]", redacted)
    for name in names or []:
        for part in sorted({name, *name.split()}, key=len, reverse=True):  # full name first
            part = part.strip()
            if len(part) >= 3:
                redacted = re.sub(rf"\b{re.escape(part)}\b", "[CANDIDATE]", redacted, flags=re.IGNORECASE)
    return redacted


def _schema_for(model: type[BaseModel]) -> dict:
    return model.model_json_schema()


def _extract_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).rstrip("`").strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object in AI response")
    return json.loads(text[start : end + 1])


class AIClient:
    """Calls the configured AI provider and returns validated Pydantic objects."""

    def __init__(self, settings: Settings, client=None):
        if not settings.ai_enabled:
            raise AIUnavailableError("AI assistance is not configured (no AI_API_KEY).")
        self.provider = settings.ai_provider
        self.model = settings.ai_model
        self.max_input_chars = self.provider.max_input_chars
        if client is not None:  # injected in tests
            self._client = client
            return
        from openai import OpenAI

        self._client = OpenAI(api_key=settings.ai_api_key, base_url=self.provider.base_url,
                              timeout=settings.ai_timeout_seconds, max_retries=2)

    # -- public ------------------------------------------------------------
    def generate(self, *, task: str, payload: str, output_model: type[ModelT], max_output_tokens: int = 3000) -> ModelT:
        schema = _schema_for(output_model)
        instructions = (f"{FAIRNESS_INSTRUCTIONS}\n\nTASK:\n{task}\n\n"
                        f"Respond with a single JSON object only, matching this JSON schema:\n"
                        f"{json.dumps(schema, ensure_ascii=False)}")
        try:
            if self.provider.api_style == "responses":
                raw = self._responses(instructions, payload, output_model.__name__, schema, max_output_tokens)
            else:
                raw = self._chat(instructions, payload, output_model.__name__, schema, max_output_tokens)
        except AIUnavailableError:
            raise
        except Exception as exc:  # network, auth, rate limit, model errors
            raise self._friendly(exc) from exc
        try:
            return output_model.model_validate(_extract_json(raw))
        except (ValueError, ValidationError) as exc:
            logger.warning("AI returned invalid JSON: %s", exc)
            raise AIUnavailableError("The AI response could not be understood. Please try again.") from exc

    # -- providers ---------------------------------------------------------
    def _responses(self, instructions, payload, name, schema, max_tokens) -> str:
        response = self._client.responses.create(
            model=self.model, instructions=instructions, input=payload, max_output_tokens=max_tokens, store=False,
            text={"format": {"type": "json_schema", "name": name, "schema": schema, "strict": False}},
        )
        return getattr(response, "output_text", "") or ""

    def _chat(self, instructions, payload, name, schema, max_tokens) -> str:
        """OpenAI-compatible chat completions with graceful fallbacks.

        Providers differ in which options they accept, so the request is tried
        from most to least specific; a variant is skipped only when the provider
        rejects the request itself (HTTP 400/422), never on auth or rate limits.
        Reasoning models get extra room because thinking counts as output.
        """
        messages = [{"role": "system", "content": instructions}, {"role": "user", "content": payload}]
        budget = max(max_tokens * 3, 6000)
        variants = [
            {"response_format": {"type": "json_schema",
                                 "json_schema": {"name": name, "schema": schema, "strict": False}},
             "reasoning_effort": "low"},
            {"response_format": {"type": "json_object"}},
            {},
        ]
        last_error: Exception | None = None
        for extra in variants:
            try:
                response = self._client.chat.completions.create(
                    model=self.model, messages=messages, max_tokens=budget, **extra)
            except Exception as exc:
                if _status(exc) in (400, 422) and not _is_model_error(exc):
                    logger.info("Provider rejected request options %s: %s", list(extra), exc)
                    last_error = exc
                    continue
                raise
            choice = response.choices[0]
            text = (choice.message.content or "").strip()
            if text:
                return text
            if getattr(choice, "finish_reason", "") == "length":
                raise AIUnavailableError("The AI ran out of space before answering. Please try again.")
            last_error = ValueError("empty response")
        raise last_error or AIUnavailableError("The AI service returned no answer.")

    def _friendly(self, exc: Exception) -> AIUnavailableError:
        logger.warning("%s request failed: %s", self.provider.label, exc)
        name = self.provider.label
        status = _status(exc)
        message = str(exc).lower()
        if status in (401, 403) or "api key" in message or "authentication" in message or "permission" in message:
            return AIUnavailableError(f"The {name} API key was rejected. Check AI_API_KEY in the app secrets.")
        if _is_model_error(exc):
            return AIUnavailableError(f"The {name} model '{self.model}' is not available. Check AI_MODEL.")
        if status == 429 or "rate" in message or "quota" in message or "resource_exhausted" in message:
            return AIUnavailableError(f"{name} is busy or the free limit was reached. Wait a minute and try again, "
                                      "or continue without AI.")
        return AIUnavailableError(f"{name} could not be reached. You can continue without AI.")


def _status(exc: Exception) -> int | None:
    status = getattr(exc, "status_code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    return status if isinstance(status, int) else None


def _is_model_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return _status(exc) == 404 or ("model" in message and any(
        w in message for w in ("not found", "does not exist", "not supported", "decommissioned", "unknown model")))


def get_ai_client(settings: Settings) -> AIClient | None:
    """Return an AIClient, or None when AI is not configured."""
    if not settings.ai_enabled:
        return None
    try:
        return AIClient(settings)
    except AIUnavailableError:
        return None
