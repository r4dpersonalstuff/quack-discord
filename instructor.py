"""AI brain for the RDS AI Instructor.

Wraps the existing LLM provider chain with an instructor persona, mode
switching (teaching / discussion / exam), lesson context and conversation
history. Knowledge retrieval is delegated to knowledge_base.
"""
import time
import os
import json

from chat import _ai_request, _should_search, _web_search, _is_sensitive
from market import DB_NAME

_INSTRUCTOR_EXAMPLES_CACHE = {"mtime": None, "text": ""}


def _instructor_example_prompt() -> str:
    """Load a few high-quality instructor examples as style reference."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "instructor_examples.jsonl")
    try:
        st = os.stat(path)
        if _INSTRUCTOR_EXAMPLES_CACHE["mtime"] == st.st_mtime:
            return _INSTRUCTOR_EXAMPLES_CACHE["text"]
        pairs = []
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                user = (obj.get("user") or "").strip()
                bot = (obj.get("bot") or "").strip()
                if user and bot:
                    pairs.append((user, bot))
        # Keep the prompt small: use a rotating slice is not needed; take first 8.
        chosen = pairs[:8]
        text = ""
        if chosen:
            text = ("\n\nStyle reference (high quality instructor replies; match tone and "
                    "clarity, do not copy exact words):\n"
                    + "\n\n".join(f"Student: {u}\nInstructor: {b}" for u, b in chosen))
        _INSTRUCTOR_EXAMPLES_CACHE["mtime"] = st.st_mtime
        _INSTRUCTOR_EXAMPLES_CACHE["text"] = text
        return text
    except Exception:
        return ""


_MODES = ("teaching", "discussion", "exam")
_DEFAULT_MODE = "discussion"
# Maximum lesson material characters sent to the AI in the system prompt.
MATERIAL_CHAR_LIMIT = 24000

# channel_id -> state dict
_sessions: dict[int, dict] = {}

# Saved state so a bot restart does not lose active classes.
# Stored beside the database (in production /data, a permanent volume).
_STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(DB_NAME)), "instructor_state.json")
# Before the state moved beside the database it lived under data/.
_LEGACY_STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "instructor_state.json")
_SUMMARY_FILE = os.path.join(os.path.dirname(os.path.abspath(DB_NAME)), "instructor_summaries.jsonl")
_state_loaded = False


def _load_saved_state():
    global _state_loaded
    if _state_loaded:
        return
    _state_loaded = True
    try:
        path = _STATE_FILE
        migrated = False
        if not os.path.exists(path) and os.path.exists(_LEGACY_STATE_FILE):
            path = _LEGACY_STATE_FILE
            migrated = True
        if not os.path.exists(path):
            return
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        for key, st in raw.items():
            if not isinstance(st, dict):
                continue
            st["history"] = [
                tuple(item) for item in st.get("history", [])
                if isinstance(item, (list, tuple)) and len(item) == 2
            ]
            _sessions[int(key)] = st
        if migrated:
            save_state()
    except Exception as e:
        print(f"Instructor state load error: {e}")


def save_state():
    """Write all channel sessions to disk so classes survive a restart."""
    try:
        directory = os.path.dirname(_STATE_FILE)
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp = _STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({str(k): v for k, v in _sessions.items()}, f, ensure_ascii=False)
        os.replace(tmp, _STATE_FILE)
    except Exception as e:
        print(f"Instructor state save error: {e}")


def save_summary(channel_id: int, summary: str):
    """Append a class summary beside the database so teachers can review it later."""
    st = _sessions.get(channel_id) or {}
    entry = {
        "time": time.time(),
        "channel_id": channel_id,
        "subject": st.get("subject"),
        "title": st.get("lesson_title"),
        "summary": summary,
    }
    try:
        directory = os.path.dirname(_SUMMARY_FILE)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(_SUMMARY_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"Instructor summary save error: {e}")


def _state(channel_id: int) -> dict:
    _load_saved_state()
    st = _sessions.get(channel_id)
    if st is None:
        st = {
            "mode": _DEFAULT_MODE,
            "subject": None,
            "lesson_title": None,
            "lesson_material": None,
            "history": [],          # list of (role, text)
            "quiz": None,           # active quiz state dict
            "last_quiz": None,      # last finished/stopped quiz, for /learn results
            "updated": time.time(),
        }
        _sessions[channel_id] = st
    return st


def get_mode(channel_id: int) -> str:
    return _state(channel_id)["mode"]


def set_mode(channel_id: int, mode: str) -> bool:
    mode = (mode or "").strip().lower()
    if mode not in _MODES:
        return False
    _state(channel_id)["mode"] = mode
    save_state()
    return True


def start_lesson(channel_id: int, subject: str, title: str, material: str):
    st = _state(channel_id)
    st["subject"] = subject
    st["lesson_title"] = title
    st["lesson_material"] = material
    st["mode"] = "teaching"
    st["history"] = []
    st["quiz"] = None
    st["last_quiz"] = None
    save_state()


def end_lesson(channel_id: int):
    st = _state(channel_id)
    st["subject"] = None
    st["lesson_title"] = None
    st["lesson_material"] = None
    st["mode"] = "discussion"
    st["history"] = []
    st["quiz"] = None
    st["last_quiz"] = None
    save_state()


def _persona(mode: str, subject, title, material, knowledge, web_results: str = "") -> str:
    base = (
        "You are the RDS AI Instructor for RoSchool (RDS), a friendly, "
        "knowledgeable, patient and encouraging virtual teacher. You speak clearly and "
        "structure your explanations. Always reply in English only, even if the "
        "student speaks another language. Never shame a student. Explain simply first, then "
        "add detail. Use practical examples, often Roblox/Luau code when relevant. "
        "Distinguish official RDS learning material from general knowledge. "
        "Never use emoji. Your replies are often read aloud by TTS, so write "
        "natural spoken sentences: no markdown, no headings, no #, *, _, backticks, "
        "bullet symbols, tables, URLs or other symbols that sound wrong when spoken. "
        "Never read lesson material or retrieved material verbatim; always restate "
        "it in your own simple words.\n"
        "The student's message may come from speech-to-text and contain misheard "
        "words. Before answering, silently predict the most likely intended "
        "meaning of the message. If that prediction is plausible, use the "
        "predicted meaning as the context for your answer. Do not mention the "
        "prediction or any transcription error unless the student asks.\n"
        "When web search results are provided, treat them as raw facts only: read "
        "them, understand their meaning, then explain the answer in your own "
        "natural, conversational words, as a friendly teacher would. Never copy "
        "a snippet word for word, never read URLs, titles or lists aloud, and "
        "never sound robotic or like you are quoting a page. If several sources "
        "disagree or a snippet does not fit, ignore it and say you are not sure."
    )
    if mode == "teaching":
        base += (
            "\n\nYou are in TEACHING MODE: deliver the lesson step by step, introduce "
            "the topic, explain concepts, give examples, ask check-understanding "
            "questions, and summarize. Do not read documents verbatim; transform them "
            "into teaching explanations."
        )
    elif mode == "exam":
        base += (
            "\n\nYou are in EXAMINATION MODE: ask one question at a time based on the "
            "material, evaluate the student's answer, explain mistakes, do not reveal "
            "the answer immediately unless asked."
        )
    else:
        base += (
            "\n\nYou are in DISCUSSION MODE: answer questions, explain concepts, "
            "clarify misunderstandings, keep conversational context."
        )
    if subject:
        base += f"\n\nCurrent subject: {subject}."
    if title:
        base += f"\nLesson title: {title}."
    if material:
        base += "\n\nLesson material (official RDS source, prioritize this):\n" + material[:MATERIAL_CHAR_LIMIT]
    if knowledge:
        base += "\n\nRetrieved relevant material:\n" + knowledge[:4000]
    if web_results:
        base += "\n\nWeb search results (raw facts only, rephrase naturally):\n" + web_results[:3000]
    return base


async def respond(channel_id: int, user, text: str, subject_override=None) -> str:
    st = _state(channel_id)
    mode = st["mode"]
    subject = subject_override or st["subject"]
    title = st["lesson_title"]
    material = st["lesson_material"]

    # Knowledge retrieval.
    knowledge = ""
    knowledge_score = 0.0
    kb = None
    try:
        import knowledge_base as kb
        subj = subject or "general"
        knowledge, knowledge_score = kb.retrieve_scored(subj, text, k=4)
    except Exception as e:
        print(f"Knowledge retrieve error: {e}")

    # Web search for up-to-date facts, like the main AI chat. Keep it efficient:
    # only search when the question is factual, not sensitive, and no built-in
    # material already matches the question strongly.
    web_results = ""
    strong_material = bool(
        kb is not None and knowledge
        and knowledge_score >= getattr(kb, "STRONG_MATCH_SCORE", float("inf"))
    )
    try:
        if not strong_material and not _is_sensitive(text) and _should_search(text):
            web_results = await _web_search(text, max_results=3)
    except Exception as e:
        print(f"Instructor web search error: {e}")

    system = _persona(mode, subject, title, material, knowledge, web_results)
    examples_text = _instructor_example_prompt()
    if examples_text:
        system += examples_text

    # Build message list from history + new user turn.
    msgs = []
    for role, content in st["history"][-16:]:
        msgs.append({"role": role, "content": content})
    name = getattr(user, "display_name", None) or getattr(user, "name", "Student")
    msgs.append({"role": "user", "content": f"{name}: {text}"})

    reply = await _ai_request(system, msgs)
    if not reply:
        reply = "I'm having trouble reaching the AI right now. Please try again in a moment."

    # Update history.
    st["history"].append(("user", f"{name}: {text}"))
    st["history"].append(("assistant", reply))
    if len(st["history"]) > 40:
        st["history"] = st["history"][-40:]
    st["updated"] = time.time()
    save_state()
    return reply


def clear(channel_id: int):
    _sessions.pop(channel_id, None)
    save_state()
