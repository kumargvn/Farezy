"""Connection to the AI model. Only this file knows which provider is in use.

A conversation is a list of plain dicts, so it can be stored as JSON:
    {"role": "user", "text": ...}       what the traveler wrote
    {"role": "check", "text": ...}      an automatic correction from our own code
    {"role": "model", "text": ..., "calls": [{"id", "name", "args"}], "raw": ...}
    {"role": "tool", "results": [{"id", "name", "result"}]}
"raw" is the provider's own copy of the turn, which some models need back unchanged.

To add a provider, write a class with the same `generate` method and list it in PROVIDERS.
"""

import json
import os
from typing import Any, Protocol

DEFAULT_MODEL = "gemini/gemini-3.5-flash-lite"
TIMEOUT_SECONDS = 20
ATTEMPTS = 3


class ModelError(Exception):
    """The AI model could not be used. The text is safe to show."""

    def __init__(self, message: str, limit_reached: bool = False):
        super().__init__(message)
        self.limit_reached = limit_reached


class ChatModel(Protocol):
    def generate(self, system: str, messages: list[dict], tools: list[dict]) -> dict:
        """Return the next "model" message. Each tool has a name, description and JSON schema."""


def gemini_client(api_key: str | None = None, base_url: str | None = None, version: str | None = None):
    from google import genai  # slow to import, and only the chat and its speech need it
    from google.genai import types

    key = api_key or os.environ.get("GEMINI_API_KEY")
    if not key:
        raise ModelError("No Gemini key found. Put GEMINI_API_KEY=your-key in a file named .env in this folder")
    return genai.Client(
        api_key=key, vertexai=False,
        http_options=types.HttpOptions(
            base_url=base_url, api_version=version, timeout=TIMEOUT_SECONDS * 1000,
            retry_options=types.HttpRetryOptions(
                attempts=ATTEMPTS, initial_delay=0.5, max_delay=4,
                http_status_codes=[408, 500, 502, 503, 504],  # not 429, because retries also count to the limit
            ),
        ),
    )


def ask_gemini(client: Any, model: str, contents: Any, config: Any) -> Any:
    """Make one call, turning a failure into a ModelError."""
    import httpx2
    from google.genai.errors import APIError

    try:
        return client.models.generate_content(model=model, contents=contents, config=config)
    except APIError as error:
        raise ModelError(_explain(error.code), limit_reached=error.code == 429) from error
    except httpx2.HTTPError as error:
        raise ModelError("The AI service did not answer. Please try again") from error


class Gemini:
    def __init__(self, model: str, api_key: str | None = None, base_url: str | None = None):
        from google.genai import types

        self._types = types
        self._model = model
        self._client = gemini_client(api_key, base_url)

    def generate(self, system: str, messages: list[dict], tools: list[dict]) -> dict:
        types = self._types
        config = types.GenerateContentConfig(
            system_instruction=system,
            max_output_tokens=4096,
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(
                    name=t["name"], description=t["description"], parameters_json_schema=t["schema"])
                for t in tools
            ])],
        )
        return self._message(ask_gemini(self._client, self._model, [self._content(m) for m in messages], config))

    def _content(self, message: dict) -> Any:
        types = self._types
        if message["role"] == "tool":
            parts = [
                types.Part(function_response=types.FunctionResponse(
                    id=r["id"], name=r["name"], response={"result": r["result"]}))
                for r in message["results"]
            ]
            return types.Content(role="user", parts=parts)
        if message.get("raw"):
            return types.Content.model_validate_json(json.dumps(message["raw"]))
        role = "model" if message["role"] == "model" else "user"
        return types.Content(role=role, parts=[types.Part(text=message["text"])])

    def _message(self, response: Any) -> dict:
        candidate = response.candidates[0] if response.candidates else None
        content = candidate.content if candidate else None
        parts = (content.parts if content else None) or []
        finished = candidate is not None and candidate.finish_reason == self._types.FinishReason.STOP
        if not parts or not finished:
            # Blocked or cut off. Empty text tells the agent to ask again.
            return {"role": "model", "text": "", "calls": []}
        return {
            "role": "model",
            "text": "".join(p.text for p in parts if p.text and not p.thought).strip(),
            "calls": [
                {"id": p.function_call.id, "name": p.function_call.name, "args": p.function_call.args or {}}
                for p in parts if p.function_call
            ],
            "raw": content.model_dump(mode="json", exclude_none=True),
        }


def _explain(status: int | None) -> str:
    if status in (400, 401, 403, 404):
        return (f"The AI service refused the request (error {status}). "
                "Check GEMINI_API_KEY, FAREZY_MODEL and that billing is on")
    if status == 429:
        return ("Farezy has reached its AI limit for now. Please wait a minute and send that again. "
                "If it keeps happening, the limit for the day is used up")
    return "The AI service has a problem. Please try again"


PROVIDERS = {"gemini": Gemini}


def load_model(name: str | None = None) -> ChatModel:
    """Build the model named in FAREZY_MODEL, such as gemini/gemini-3.5-flash-lite."""
    provider, _, model = (name or os.environ.get("FAREZY_MODEL") or DEFAULT_MODEL).partition("/")
    if provider not in PROVIDERS or not model:
        raise ModelError(f"FAREZY_MODEL must look like {DEFAULT_MODEL}")
    return PROVIDERS[provider](model)
