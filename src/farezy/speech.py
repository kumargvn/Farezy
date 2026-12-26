"""Speech for browsers that cannot listen or have no voice in a language.

Only this file knows which speech services are in use. Each has a free allowance:
- Azure reads answers aloud if AZURE_SPEECH_KEY and AZURE_SPEECH_REGION are set. Its free tier allows 500,000 characters a month.
- Google listens, and reads aloud when Azure cannot. It uses the same free key as the chat, but its own allowance: 3
  answers a minute for each model, and reports of 10 a day. Google may keep what it receives on the free tier, so the
  page says so before it records anyone.
To add a voice, write a class with the same `speak` method and list it in load_speech.
"""

import io
import logging
import os
import re
import wave
from html import escape
from typing import Any, NamedTuple, Protocol

import httpx

from .llm import ModelError, ask_gemini, gemini_client

log = logging.getLogger(__name__)

LISTENING_MODEL = "gemini-3.5-transcribe"
SPEAKING_MODELS = (  # best first. When one reaches its limit, the next takes over
    "gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts")
VOICE = "Kore"
AZURE_VOICES = {
    "en-IN": "en-IN-NeerjaNeural", "hi-IN": "hi-IN-SwaraNeural", "te-IN": "te-IN-ShrutiNeural",
    "ta-IN": "ta-IN-PallaviNeural", "kn-IN": "kn-IN-SapnaNeural", "ml-IN": "ml-IN-SobhanaNeural",
    "mr-IN": "mr-IN-AarohiNeural",
}


class Sound(NamedTuple):
    data: bytes
    media_type: str


class Voice(Protocol):
    def speak(self, text: str, language: str) -> Sound:
        """Read a text aloud, or raise a ModelError."""


class Speech(Protocol):
    def transcribe(self, audio: bytes, media_type: str, language: str) -> str:
        """Return the words in a recording, or "" if there are none. The language is a code such as te-IN."""

    def speak(self, text: str, language: str) -> Sound:
        """Read a text aloud."""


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

    def speak(self, text: str, language: str) -> Sound:
        types = self._types
        config = types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE))))
        for model in SPEAKING_MODELS:
            try:
                parts = _parts(ask_gemini(self._client, model, text, config))
            except ModelError as error:
                if error.limit_reached and model != SPEAKING_MODELS[-1]:
                    continue
                raise
            for part in parts:
                if part.inline_data and part.inline_data.data:
                    return Sound(_wav(part.inline_data.data), "audio/wav")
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


class AzureVoice:
    def __init__(self, key: str, region: str, base_url: str | None = None):
        self._key = key
        self._url = (base_url or f"https://{region}.tts.speech.microsoft.com") + "/cognitiveservices/v1"

    def speak(self, text: str, language: str) -> Sound:
        ssml = (f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="{language}">'
                f'<voice name="{AZURE_VOICES[language]}">{escape(text)}</voice></speak>')
        try:
            response = httpx.post(self._url, content=ssml.encode(), timeout=15, headers={
                "Ocp-Apim-Subscription-Key": self._key, "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3", "User-Agent": "farezy"})
        except httpx.HTTPError as error:
            raise ModelError("Azure did not answer") from error
        if response.status_code != 200:
            raise ModelError(
                f"Azure refused to speak (error {response.status_code}). Check AZURE_SPEECH_KEY and AZURE_SPEECH_REGION",
                limit_reached=response.status_code == 429)
        if not response.content:
            raise ModelError("Azure sent no sound")
        return Sound(response.content, "audio/mpeg")


class SpeechServices:
    """Listens with one service, and speaks with the first voice that works."""

    def __init__(self, google: Speech, *voices: Voice):
        self.transcribe = google.transcribe
        self._voices = voices

    def speak(self, text: str, language: str) -> Sound:
        text = speakable(text)
        for voice in self._voices[:-1]:
            try:
                return voice.speak(text, language)
            except ModelError as error:
                log.warning("Trying the next voice: %s", error)
        return self._voices[-1].speak(text, language)


def speakable(text: str) -> str:
    """Text as it should be read out, as in web/speech.js: "₹" is read as rupees, and references letter by letter."""
    text = re.sub(r"[*_#`]", "", text)
    text = re.sub(r"\b(?:INR|Rs\.?)\s*(?=\d)", "₹", text, flags=re.IGNORECASE)
    return re.sub(r"\b(?:FZ|HH)[A-Z0-9]{7}\b", lambda match: " ".join(match[0]), text)


def load_speech() -> Speech:
    google = GeminiSpeech()
    key, region = (os.environ.get(name, "").strip() for name in ("AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION"))
    if not (key and region):
        return SpeechServices(google, google)
    # Azure shows a region as "Southeast Asia" in some places and "southeastasia" in others.
    return SpeechServices(google, AzureVoice(key, region.replace(" ", "").lower()), google)
