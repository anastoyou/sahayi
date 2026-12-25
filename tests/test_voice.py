import asyncio
import io
import wave

import numpy as np

from sahayi.core.config import Settings
from sahayi.core.voice import SAMPLE_RATE, Recorder, choose_voice, speakable, synthesize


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
    assert choose_voice("Hello", settings) == settings.voice_english
    assert choose_voice("Notepad തുറന്നു", settings) == settings.voice_malayalam


def test_formatting_is_not_read_aloud():
    text = "# Done\n- **Saved** [file](https://example.com)"
    assert speakable(text) == "Done\nSaved file"


def test_speaks_both_languages():
    """Uses the online voice service, so this test needs internet access."""
    for text in ("Hello, I am ready.", "നമസ്കാരം, Notepad തുറന്നു."):
        assert len(asyncio.run(synthesize(text, Settings()))) > 1000