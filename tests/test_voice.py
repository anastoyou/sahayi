import asyncio
import io
import wave

import numpy as np

from sahayi.core import voice
from sahayi.core.config import Settings
from sahayi.core.voice import SAMPLE_RATE, Recorder, choose_voices, speakable, synthesize


def test_recorder_finishes_after_a_pause():
    recorder = Recorder(silence_seconds=1)
    quiet = np.zeros(1600, dtype=np.int16).tobytes()
    loud = np.full(1600, 5000, dtype=np.int16).tobytes()
    recorder.add(quiet, now=0)
    assert not recorder.is_finished(now=50)  # Keeps waiting for the first words
    recorder.add(loud, now=51)
    assert not recorder.is_finished(now=51.5)
    assert recorder.is_finished(now=52.5)
    with wave.open(io.BytesIO(recorder.stop())) as file:
        assert file.getframerate() == SAMPLE_RATE
        assert file.getnframes() == 3200


def test_voice_follows_the_language():
    settings = Settings()
    assert choose_voices("Hello", settings)[0] == settings.voice
    assert choose_voices("Notepad തുറന്നു", settings)[0] == settings.voice
    settings = Settings(voice="ml-IN-MidhunNeural")
    assert choose_voices("Notepad തുറന്നു", settings)[0] == "ml-IN-MidhunNeural"
    assert choose_voices("Hello", settings) == [voice.BACKUP_ENGLISH]


def test_another_voice_steps_in(monkeypatch):
    class Communicate:
        def __init__(self, text, name):
            self.name = name

        async def stream(self):
            if self.name == Settings().voice:
                raise ConnectionError("closed")
            yield {"type": "audio", "data": self.name.encode()}

    monkeypatch.setattr(voice.edge_tts, "Communicate", Communicate)
    assert asyncio.run(synthesize("Hello", Settings())) == voice.BACKUP_ENGLISH.encode()


def test_formatting_is_not_read_aloud():
    text = "# Done\n- **Saved** [file](https://example.com)"
    assert speakable(text) == "Done\nSaved file"
    assert speakable(r"Saved to C:\Users\Anu\report.pdf ✅") == "Saved to report.pdf"


def test_speaks_both_languages():
    """Uses the online voice service, so this test needs internet access."""
    for text in ("Hello, I am ready.", "നമസ്കാരം, Notepad തുറന്നു."):
        assert len(asyncio.run(synthesize(text, Settings()))) > 1000


def hear(monkeypatch, heard, language="auto"):
    monkeypatch.setattr(voice, "_recognise", lambda _, name: heard.get(name, []))
    return asyncio.run(voice.transcribe(b"", Settings(speech_language=language)))


def test_fuller_transcript_is_shown_and_the_model_sees_all(monkeypatch):
    assert hear(monkeypatch, {}) == ("", "")
    both = {"ml-IN": ["എന്റെ കമ്പ്യൂട്ടറിൽ എത്ര സ്ഥലം"], "en-IN": ["Hindi computer"]}
    text, note = hear(monkeypatch, both)
    assert text == both["ml-IN"][0]
    assert "Hindi computer" in note
    text, note = hear(monkeypatch, both, "en-IN")
    assert text == "Hindi computer" and both["ml-IN"][0] not in note
