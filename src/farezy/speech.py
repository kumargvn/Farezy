"""Speech for browsers that cannot listen or have no voice in a language.

Only this file knows which speech service is in use. It is Google's, on the same free key as the chat. Google may
keep what it receives on the free tier, so the page says so before it records anyone. Each speech model has its own
free allowance, separate from the chat's. For reading aloud it is small: 3 answers a minute for each
model, and reports of 10 a day.
To use another service, write a class with the same two methods and return it from load_speech.
"""

import io
import re
import wave
from typing import Any, Protocol

from .llm import ModelError, ask_gemini, gemini_client

LISTENING_MODEL = "gemini-3.5-transcribe"
SPEAKING_MODELS = (  # best first. When one reaches its limit, the next takes over
    "gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts")
VOICE = "Kore"


class Speech(Protocol):
    def transcribe(self, audio: bytes, media_type: str, language: str) -> str:
        """Return the words in a recording, or "" if there are none. The language is a code such as te-IN."""

    def speak(self, text: str) -> bytes:
        """Return the text read aloud, as a WAV file."""


class GeminiSpeech:
    def __init__(self, api_key: str | None = None, base_url: str | None = None):
        from google.genai import types

        self._types = types
        self._client = gemini_client(api_key, base_url, version="v1beta")  # the stable version has no transcription

    def transcribe(self, audio: bytes, media_type: str, language: str) -> str:
        types = self._types
        config = types.GenerateContentConfig(
            # Only one language: with English as a second, Telugu came back in English letters.
            audio_transcription_config=types.AudioTranscriptionConfig(language_codes=[language]))
        recording = types.Part.from_bytes(data=audio, mime_type=media_type)
        parts = _parts(ask_gemini(self._client, LISTENING_MODEL, recording, config))
        return " ".join("".join(p.text or "" for p in parts).split())

    def speak(self, text: str) -> bytes:
        types = self._types
        config = types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE))))
        for model in SPEAKING_MODELS:
            try:
                parts = _parts(ask_gemini(self._client, model, re.sub(r"[*_#`]", "", text), config))
            except ModelError as error:
                if error.limit_reached and model != SPEAKING_MODELS[-1]:
                    continue
                raise
            for part in parts:
                if part.inline_data and part.inline_data.data:
                    return _wav(part.inline_data.data)
            break
        raise ModelError("The speech service sent no sound")


def _parts(response: Any) -> list:
    content = response.candidates[0].content if response.candidates else None
    return (content.parts if content else None) or []


def _wav(sound: bytes) -> bytes:
    """The older models send bare samples, which browsers cannot play."""
    if sound.startswith(b"RIFF"):
        return sound
    file = io.BytesIO()
    with wave.open(file, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(24_000)
        out.writeframes(sound)
    return file.getvalue()


def load_speech() -> Speech:
    return GeminiSpeech()
