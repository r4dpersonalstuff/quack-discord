"""Speech-to-text service for the RDS AI Instructor.

Uses Groq Whisper (free tier) first, then OpenAI Whisper. Both expose an
OpenAI-compatible /audio/transcriptions endpoint, so one code path covers both.
"""
import io
import os
import wave
import asyncio
import subprocess
import tempfile

import aiohttp

from chat import _ffmpeg_exe


def _groq_key():
    raw = os.getenv("GROQ_API_KEY", "")
    for part in raw.replace("\n", ",").split(","):
        k = part.strip()
        if k:
            return k
    return ""


def _openai_key():
    return (os.getenv("OPENAI_API_KEY") or "").strip()


def _ffmpeg():
    return _ffmpeg_exe()


async def _pcm_to_wav_16k(pcm: bytes) -> bytes:
    """Convert 48 kHz stereo s16le PCM to a 16 kHz mono WAV file in memory."""
    ffmpeg = _ffmpeg()
    if not ffmpeg:
        # Fall back: wrap raw PCM as 48k stereo WAV (Whisper can still read it).
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes(pcm)
        return buf.getvalue()
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-f", "s16le", "-ar", "48000", "-ac", "2", "-i", "pipe:0",
        "-ar", "16000", "-ac", "1", "-f", "wav", "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    out, _ = await proc.communicate(input=pcm)
    if not out:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes(pcm)
        return buf.getvalue()
    return out


async def transcribe(pcm_or_wav: bytes, *, is_pcm: bool = True,
                    language: str | None = None) -> str:
    """Transcribe audio to text. Returns '' on failure."""
    if is_pcm:
        wav = await _pcm_to_wav_16k(pcm_or_wav)
    else:
        wav = pcm_or_wav

    # Build provider list.
    providers = []
    gk = _groq_key()
    if gk:
        providers.append(("groq", "https://api.groq.com/openai/v1/audio/transcriptions",
                          gk, "whisper-large-v3"))
    ok = _openai_key()
    if ok:
        providers.append(("openai", "https://api.openai.com/v1/audio/transcriptions",
                          ok, "whisper-1"))

    if not providers:
        return ""

    for name, url, key, model in providers:
        try:
            form = aiohttp.FormData()
            form.add_field("file", wav, filename="audio.wav", content_type="audio/wav")
            form.add_field("model", model)
            if language:
                form.add_field("language", language)
            form.add_field("response_format", "json")
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as session:
                async with session.post(url, headers={"Authorization": f"Bearer {key}"},
                                       data=form) as resp:
                    if resp.status != 200:
                        print(f"STT failed ({name}): HTTP {resp.status} {(await resp.text())[:200]}")
                        continue
                    data = await resp.json()
                    text = (data.get("text") or "").strip()
                    if text:
                        return text
        except Exception as e:
            print(f"STT error ({name}): {type(e).__name__}: {e}")
    return ""
