"""Text-to-speech service for the RDS AI Instructor.

Uses edge-tts (free, natural voices) with Indonesian and English support.
"""
import io
import os
import re
import tempfile

import edge_tts

# Voice picks. Multilingual voices handle mixed language reasonably well.
_VOICES = {
    "en": "en-US-EmmaMultilingualNeural",
    "id": "id-ID-ArdiNeural",
}


def pick_voice(lang: str) -> str:
    return _VOICES.get((lang or "en").lower()[:2], _VOICES["en"])


_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\uFE0F\u200D]"
)


def clean_for_speech(text: str) -> str:
    """Strip markdown, emoji and symbols that TTS should not read aloud."""
    text = re.sub(r"```[a-zA-Z0-9_+-]*\n?", " ", text or "")
    text = _EMOJI_RE.sub("", text)
    text = re.sub(r"!?\[[^\]]*\]\([^)]*\)", " ", text)        # links / images
    text = re.sub(r"https?://\S+", " ", text)                    # bare URLs
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.M)     # headings
    text = re.sub(r"^\s*[-*+>]\s+", "", text, flags=re.M)        # bullets / quotes
    text = re.sub(r"(\*\*|__|~~|`|\*|_|#)", "", text)            # inline markers
    text = re.sub(r"\s+", " ", text)
    return text.strip()


async def synthesize(text: str, lang: str = "en") -> bytes:
    """Return MP3 audio bytes for the given text. Empty bytes on failure."""
    text = clean_for_speech(text)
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
