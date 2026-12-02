"""Thin, safe wrapper around the OpenAI Responses API.

Design rules
* AI is optional. If no OPENAI_API_KEY is configured every feature falls back
  to deterministic, rule-based output.
* All AI output is structured JSON validated with Pydantic; invalid output is
  rejected rather than shown.
* ``store=False`` asks OpenAI not to retain the request for later retrieval.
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
    """Calls the OpenAI Responses API and returns validated Pydantic objects."""

    def __init__(self, settings: Settings):
        if not settings.ai_enabled:
            raise AIUnavailableError("AI assistance is not configured (no OPENAI_API_KEY).")
        from openai import OpenAI

        self.model = settings.openai_model
        self._client = OpenAI(api_key=settings.openai_api_key, timeout=settings.ai_timeout_seconds, max_retries=2)

    def generate(self, *, task: str, payload: str, output_model: type[ModelT], max_output_tokens: int = 3000) -> ModelT:
        instructions = f"{FAIRNESS_INSTRUCTIONS}\n\nTASK:\n{task}\n\nRespond with JSON only."
        try:
            response = self._client.responses.create(
                model=self.model,
                instructions=instructions,
                input=payload,
                max_output_tokens=max_output_tokens,
                store=False,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": output_model.__name__,
                        "schema": _schema_for(output_model),
                        "strict": False,
                    }
                },
            )
        except Exception as exc:  # network, auth, rate limit, model errors
            logger.warning("OpenAI request failed: %s", exc)
            message = str(exc).lower()
            if "api key" in message or "401" in message or "authentication" in message:
                raise AIUnavailableError("The OpenAI API key was rejected. Check OPENAI_API_KEY.") from exc
            if "model" in message and ("not found" in message or "does not exist" in message):
                raise AIUnavailableError(f"The OpenAI model '{self.model}' is not available. Check OPENAI_MODEL.") from exc
            if "rate" in message or "429" in message or "quota" in message:
                raise AIUnavailableError("The AI service is busy or over quota. Try again shortly.") from exc
            raise AIUnavailableError("The AI service could not be reached. You can continue without AI.") from exc

        raw = getattr(response, "output_text", "") or ""
        try:
            return output_model.model_validate(_extract_json(raw))
        except (ValueError, ValidationError) as exc:
            logger.warning("AI returned invalid JSON: %s", exc)
            raise AIUnavailableError("The AI response could not be understood. Please try again.") from exc


def get_ai_client(settings: Settings) -> AIClient | None:
    """Return an AIClient, or None when AI is not configured."""
    if not settings.ai_enabled:
        return None
    try:
        return AIClient(settings)
    except AIUnavailableError:
        return None
