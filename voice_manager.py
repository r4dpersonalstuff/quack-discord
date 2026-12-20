"""Voice channel management for the RDS AI Instructor.

Handles joining/leaving, receiving per-user audio, voice-activity detection,
speech segmentation, transcription hand-off, and queued TTS playback.
"""
import asyncio
import io
import os
import struct
import tempfile
import time

import discord
import discord.ext.voice_recv as voice_recv

# Load a bundled libopus on Linux hosts that do not have it installed system-wide.
try:
    import discord.opus as _opus
    _opus_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib", "libopus.so.0")
    if os.path.exists(_opus_path) and not _opus.is_loaded():
        _opus.load_opus(_opus_path)
except Exception as _e:
    print(f"Opus load skipped/failed: {type(_e).__name__}: {_e}")

from chat import _ffmpeg_exe
from stt_service import transcribe
from tts_service import synthesize

# --- Diagnostic instrumentation for DAVE receive path ---
try:
    import discord.ext.voice_recv.reader as _vr_reader
    import discord.ext.voice_recv.rtp as _vr_rtp

    _rtp_count = {"n": 0}
    _orig_callback = _vr_reader.AudioReader.callback
    def _diag_callback(self, packet_data):
        try:
            if not _vr_rtp.is_rtcp(packet_data):
                _rtp_count["n"] += 1
                if _rtp_count["n"] <= 5 or _rtp_count["n"] % 50 == 0:
                    try:
                        pkt = _vr_rtp.decode_rtp(packet_data)
                        uid = self.voice_client._get_id_from_ssrc(pkt.ssrc)
                        print(f"[voice][rtp] #{_rtp_count['n']} ssrc={pkt.ssrc} user={uid}", flush=True)
                    except Exception as e:
                        print(f"[voice][rtp] #{_rtp_count['n']} decode err {e}", flush=True)
        except Exception:
            pass
        return _orig_callback(self, packet_data)
    _vr_reader.AudioReader.callback = _diag_callback

    _orig_dave = _vr_reader.AudioReader._dave_decrypt
    _dave_drop_count = {"n": 0}
    def _diag_dave(self, packet):
        res = _orig_dave(self, packet)
        if not res:
            _dave_drop_count["n"] += 1
            n = _dave_drop_count["n"]
            if n <= 10 or n % 100 == 0:
                try:
                    session = getattr(self.voice_client._connection, "dave_session", None)
                    uid = self.voice_client._get_id_from_ssrc(packet.ssrc)
                    print(f"[voice][dave] DROP #{n} ssrc={packet.ssrc} user={uid} session_ready={getattr(session, 'ready', None)}", flush=True)
                except Exception as e:
                    print(f"[voice][dave] DROP #{n} err {e}", flush=True)
        return res
    _vr_reader.AudioReader._dave_decrypt = _diag_dave
except Exception as _e:
    print(f"Diag patch skipped: {type(_e).__name__}: {_e}", flush=True)

# Tunable VAD parameters.
RMS_THRESHOLD = 400          # int16 RMS above this counts as speech
SILENCE_FRAMES_TO_END = 25   # consecutive silent chunks before utterance ends
MIN_SPEECH_FRAMES = 4        # ignore utterances shorter than this
POST_SPEECH_COOLDOWN = 0.6   # seconds to keep ignoring input after bot speaks


def _rms(pcm: bytes) -> float:
    if not pcm:
        return 0.0
    # s16le samples
    count = len(pcm) // 2
    if count == 0:
        return 0.0
    fmt = "<" + "h" * count
    try:
        samples = struct.unpack(fmt, pcm[:count * 2])
    except struct.error:
        return 0.0
    sq = sum(s * s for s in samples)
    return (sq / count) ** 0.5


class _InstructorSink(voice_recv.AudioSink):
    def __init__(self, session):
        super().__init__()
        self.session = session

    def wants_opus(self):
        return False

    def write(self, user, data):
        try:
            self.session._on_audio(user, data)
        except Exception as e:
            print(f"Sink write error: {e}")

    def cleanup(self):
        pass


class VoiceSession:
    def __init__(self, bot, guild, channel, on_utterance):
        self.bot = bot
        self.guild = guild
        self.channel = channel
        self.on_utterance = on_utterance  # async (user, text) -> None
        self.loop = asyncio.get_event_loop()
        self.vc = None
        self.sink = _InstructorSink(self)
        # per-user speech state
        self._state = {}  # user_id -> dict(buffer=bytearray, speaking=bool, silence=int, frames=int)
        self._bot_speaking_until = 0.0
        self._play_queue = asyncio.Queue()
        self._play_task = None
        self._closed = False

    # ---------- lifecycle ----------

    async def join(self):
        # self_deaf MUST be False, otherwise Discord sends no audio packets to us.
        self.vc = await self.channel.connect(cls=voice_recv.VoiceRecvClient, self_deaf=False, self_mute=False)
        self.vc.listen(self.sink)
        self._play_task = self.loop.create_task(self._playback_loop())

    async def leave(self):
        self._closed = True
        try:
            if self.vc and self.vc.is_listening():
                self.vc.stop_listening()
        except Exception:
            pass
        try:
            if self.vc and self.vc.is_connected():
                await self.vc.disconnect(force=True)
        except Exception:
            pass
        if self._play_task:
            self._play_task.cancel()
        self.vc = None

    # ---------- audio receive ----------

    def _on_audio(self, user, data):
        if self._closed:
            return
        if user is None:
            return
        if user.id == self.bot.user.id:
            return
        if time.monotonic() < self._bot_speaking_until:
            return
        pcm = getattr(data, "pcm", None)
        if not pcm:
            return
        uid = user.id
        st = self._state.setdefault(uid, {"buffer": bytearray(), "speaking": False,
                                          "silence": 0, "frames": 0})
        level = _rms(pcm)
        if level >= RMS_THRESHOLD:
            if not st["speaking"]:
                st["speaking"] = True
                st["buffer"] = bytearray()
                st["frames"] = 0
                st["silence"] = 0
                print(f"[voice] speech start user={getattr(user,'id',user)} rms={level:.0f}", flush=True)
            st["buffer"].extend(pcm)
            st["frames"] += 1
            st["silence"] = 0
        else:
            if st["speaking"]:
                st["buffer"].extend(pcm)
                st["silence"] += 1
                if st["silence"] >= SILENCE_FRAMES_TO_END:
                    # utterance ended
                    buf = bytes(st["buffer"])
                    frames = st["frames"]
                    st["speaking"] = False
                    st["buffer"] = bytearray()
                    st["silence"] = 0
                    st["frames"] = 0
                    if frames >= MIN_SPEECH_FRAMES and len(buf) > 0:
                        asyncio.run_coroutine_threadsafe(
                            self._process_utterance(user, buf), self.loop
                        )

    async def _process_utterance(self, user, pcm_bytes):
        try:
            text = await transcribe(pcm_bytes, is_pcm=True)
        except Exception as e:
            print(f"Transcription error: {e}")
            text = ""
        text = (text or "").strip()
        print(f"[voice] transcribed user={getattr(user,'id',user)}: {text!r}", flush=True)
        if not text:
            return
        try:
            await self.on_utterance(user, text)
        except Exception as e:
            print(f"on_utterance error: {type(e).__name__}: {e}")

    # ---------- playback ----------

    async def speak(self, text: str, lang: str = "en"):
        """Synthesize text and queue it for playback."""
        if not text or not text.strip():
            return
        audio = await synthesize(text, lang)
        if audio:
            await self._play_queue.put(audio)

    async def speak_audio(self, audio_bytes: bytes):
        if audio_bytes:
            await self._play_queue.put(audio_bytes)

    async def _playback_loop(self):
        while not self._closed:
            try:
                audio = await asyncio.wait_for(self._play_queue.get(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                return
            try:
                await self._play_one(audio)
            except Exception as e:
                print(f"Playback error: {type(e).__name__}: {e}")

    async def _play_one(self, audio_bytes: bytes):
        if not self.vc or not self.vc.is_connected():
            return
        # Write to temp mp3 and play via ffmpeg.
        fd, path = tempfile.mkstemp(suffix=".mp3")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(audio_bytes)
            ffmpeg = _ffmpeg_exe()
            source = discord.FFmpegPCMAudio(path, executable=ffmpeg) if ffmpeg else discord.FFmpegPCMAudio(path)
            self._bot_speaking_until = time.monotonic() + 9999  # block input during playback
            self.vc.play(source)
            while self.vc.is_playing():
                await asyncio.sleep(0.1)
            # wait for tail
            await asyncio.sleep(0.3)
        finally:
            self._bot_speaking_until = time.monotonic() + POST_SPEECH_COOLDOWN
            try:
                os.remove(path)
            except OSError:
                pass

    def is_speaking(self) -> bool:
        return time.monotonic() < self._bot_speaking_until


class VoiceManager:
    """Manages one VoiceSession per guild."""
    def __init__(self, bot):
        self.bot = bot
        self.sessions: dict[int, VoiceSession] = {}
        async def _diag_speaking(member, ssrc, state):
            print(f"[voice][speak-state] member={getattr(member,'id',member)} ssrc={ssrc} state={state}", flush=True)
        try:
            self.bot.add_listener(_diag_speaking, "on_voice_member_speaking_state")
        except Exception as e:
            print(f"speak-state listener reg failed: {e}", flush=True)
        async def _diag_connect(member):
            print(f"[voice][client-connect] member={getattr(member,'id',member)}", flush=True)
        try:
            self.bot.add_listener(_diag_connect, "on_voice_member_connect")
        except Exception as e:
            print(f"connect listener reg failed: {e}", flush=True)

    def get(self, guild_id: int):
        return self.sessions.get(guild_id)

    async def join(self, channel, on_utterance) -> VoiceSession:
        guild = channel.guild
        # Leave existing session in this guild first.
        if guild.id in self.sessions:
            await self.sessions[guild.id].leave()
            del self.sessions[guild.id]
        session = VoiceSession(self.bot, guild, channel, on_utterance)
        await session.join()
        self.sessions[guild.id] = session
        return session

    async def leave(self, guild_id: int) -> bool:
        session = self.sessions.pop(guild_id, None)
        if session:
            await session.leave()
            return True
        return False
