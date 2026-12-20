"""Text-to-speech service for the RDS AI Instructor.

Uses edge-tts (free, natural voices) with Indonesian and English support.
"""
import io
import os
import tempfile

import edge_tts

# Voice picks. Multilingual voices handle mixed language reasonably well.
_VOICES = {
    "en": "en-US-EmmaMultilingualNeural",
    "id": "id-ID-ArdiNeural",
}


def pick_voice(lang: str) -> str:
    return _VOICES.get((lang or "en").lower()[:2], _VOICES["en"])


async def synthesize(text: str, lang: str = "en") -> bytes:
    """Return MP3 audio bytes for the given text. Empty bytes on failure."""
    text = (text or "").strip()
    if not text:
        return b""
    # Edge TTS has a per-request length limit; chunk if needed.
    chunks = []
    rest = text
    limit = 3000
    while len(rest) > limit:
        cut = rest.rfind(".", 0, limit)
        if cut < limit // 2:
            cut = rest.rfind(" ", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        chunks.append(rest)

    out = io.BytesIO()
    tmp_path = None
    try:
        # Synthesize each chunk to a temp file and concatenate MP3 bytes.
        # MP3 frames concatenate cleanly enough for playback.
        data = b""
        for chunk in chunks:
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
                tmp_path = f.name
            comm = edge_tts.Communicate(chunk, pick_voice(lang))
            await comm.save(tmp_path)
            with open(tmp_path, "rb") as f:
                data += f.read()
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            tmp_path = None
        return data
    except Exception as e:
        print(f"TTS error: {type(e).__name__}: {e}")
        if tmp_path:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return b""
