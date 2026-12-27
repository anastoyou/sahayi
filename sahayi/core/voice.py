"""Microphone recording, speech recognition and spoken replies."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import threading
import time
import wave
from typing import Any

import edge_tts
import numpy as np

from .config import Settings
from .errors import AgentError

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
SPEECH_LEVEL = 500  # Loudness of 16-bit audio that counts as speech
MAX_SECONDS = 120
MALAYALAM = re.compile(r"[\u0d00-\u0d7f]")
LANGUAGES = ["ml-IN", "en-IN"]
# Voices that hold a conversation in both languages, then the older Malayalam-only ones,
# which mispronounce English words inside a Malayalam sentence.
VOICES = {
    "en-US-AvaMultilingualNeural": "Ava (woman)",
    "en-US-EmmaMultilingualNeural": "Emma (woman)",
    "en-US-AndrewMultilingualNeural": "Andrew (man)",
    "en-US-BrianMultilingualNeural": "Brian (man)",
    "ml-IN-SobhanaNeural": "Sobhana (woman, Malayalam only)",
    "ml-IN-MidhunNeural": "Midhun (man, Malayalam only)",
}
BACKUP_ENGLISH = "en-US-AriaNeural"
BACKUP_MALAYALAM = "ml-IN-SobhanaNeural"
EMOJI = re.compile("[\u2190-\u2bff\ufe0f\U0001f000-\U0001faff]+")
WINDOWS_PATH = re.compile(r"\b[A-Za-z]:\\(?:[^\\\s`\"']+\\)*([^\\\s`\"']+)")
VOICE_NOTE = (
    "[This message was spoken. The same recording was transcribed for each language "
    "below, best guess first. Guesses in the wrong language are nonsense, and app or "
    "setting names are often misheard. Act on what was most likely said, and reply in "
    "the language that was really spoken. Your answer will be heard, not read, so use one "
    "or two short sentences and no lists, unless more was asked for.] "
)


class Recorder:
    """Records until stop() is called. `finished` turns true after the user pauses."""

    def __init__(self, silence_seconds: float = 0.8) -> None:
        self.silence_seconds = silence_seconds
        self._chunks: list[bytes] = []
        self._lock = threading.Lock()
        self._stream: Any = None
        self._started = 0.0
        self._last_speech: float | None = None

    def add(self, data: bytes, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        samples = np.frombuffer(data, dtype=np.int16).astype(np.float64)
        with self._lock:
            self._chunks.append(data)
            if samples.size and np.sqrt(np.mean(samples**2)) > SPEECH_LEVEL:
                self._last_speech = now

    def is_finished(self, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        if self._stream is not None and now - self._started > MAX_SECONDS:
            return True
        with self._lock:
            last = self._last_speech
        return last is not None and now - last > self.silence_seconds

    @property
    def finished(self) -> bool:
        return self.is_finished()

    @property
    def heard_speech(self) -> bool:
        return self._last_speech is not None

    def start(self) -> None:
        import sounddevice

        try:
            stream = sounddevice.RawInputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                callback=lambda data, *_: self.add(bytes(data)),
            )
            self._started = time.monotonic()
            self._stream = stream
            stream.start()
        except sounddevice.PortAudioError as exc:
            self._stream = None
            raise AgentError(
                "The microphone could not be used. Check that it is connected and "
                "allowed in Windows Settings > Privacy > Microphone."
            ) from exc

    def stop(self) -> bytes:
        """Stop recording and return a WAV file."""
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        with self._lock:
            audio = b"".join(self._chunks)
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(SAMPLE_RATE)
            file.writeframes(audio)
        return buffer.getvalue()


def _recognise(wav: bytes, language: str) -> list[str]:
    """What Google's free speech service heard, best guess first. Needs no key."""
    import speech_recognition

    with wave.open(io.BytesIO(wav)) as file:
        audio = speech_recognition.AudioData(
            file.readframes(file.getnframes()), file.getframerate(), file.getsampwidth()
        )
    recogniser = speech_recognition.Recognizer()
    recogniser.operation_timeout = 20
    try:
        result = recogniser.recognize_google(audio, language=language, show_all=True)
    except speech_recognition.UnknownValueError:
        return []
    except (speech_recognition.RequestError, OSError) as exc:
        raise AgentError(
            "The free speech service did not answer. Check the internet connection, "
            "or type your message."
        ) from exc
    guesses = result.get("alternative", []) if isinstance(result, dict) else []
    return [item["transcript"] for item in guesses if item.get("transcript")]


async def transcribe(wav: bytes, settings: Settings) -> tuple[str, str]:
    """Turn speech into text, plus a note with the other guesses for the AI model.

    The model settles which language was spoken while it works on the request, because
    asking it separately first would make the user wait. No words give empty strings.
    """
    chosen = settings.speech_language
    languages = LANGUAGES if chosen == "auto" else [chosen]
    results = await asyncio.gather(
        *(asyncio.to_thread(_recognise, wav, language) for language in languages)
    )
    heard = {name: guesses for name, guesses in zip(languages, results) if guesses}
    if not heard:
        return "", ""
    # Speech in the other language loses most of its words.
    text = max((guesses[0] for guesses in heard.values()), key=lambda t: len(t.split()))
    return text, VOICE_NOTE + json.dumps(heard, ensure_ascii=False)


def choose_voices(text: str, settings: Settings) -> list[str]:
    """The voices to try in turn. The online service sometimes refuses one."""
    is_malayalam = bool(MALAYALAM.search(text))
    backup = BACKUP_MALAYALAM if is_malayalam else BACKUP_ENGLISH
    if settings.voice.startswith("ml-") and not is_malayalam:
        return [backup]
    return [settings.voice, settings.voice, backup]


def speakable(text: str) -> str:
    """Remove formatting that sounds wrong when read aloud."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = WINDOWS_PATH.sub(r"\1", text)  # Only the name at the end of a path
    text = EMOJI.sub(" ", text)
    text = re.sub(r"^\s*(?:#+|[-*+])\s+", "", text, flags=re.MULTILINE)
    return re.sub(r"[*`|]+", "", text).strip()


async def synthesize(text: str, settings: Settings) -> bytes:
    """Return MP3 speech, or nothing if there is nothing to say."""
    text = speakable(text)
    if not text:
        return b""
    problem: Exception | None = None
    for voice in choose_voices(text, settings):
        audio = bytearray()
        try:
            async for chunk in edge_tts.Communicate(text, voice).stream():
                if chunk["type"] == "audio":
                    audio += chunk["data"]
            return bytes(audio)
        except Exception as exc:
            log.warning("The voice %s did not answer: %s", voice, exc)
            problem = exc
    raise AgentError(f"The voice service is not available: {problem}") from problem