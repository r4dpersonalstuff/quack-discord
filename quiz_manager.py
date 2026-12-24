"""Quiz / examination manager for the RDS AI Instructor."""
import json
import re

from chat import _ai_request


def _clean_item(item) -> dict | None:
    if isinstance(item, dict):
        q = str(item.get("question") or item.get("q") or "").strip()
        a = str(item.get("answer") or item.get("a") or "").strip()
        if q:
            return {"question": q, "answer": a}
    elif isinstance(item, str):
        q = item.strip()
        if q:
            return {"question": q, "answer": ""}
    return None


def _extract_json(raw: str):
    """Try to parse a JSON array or an object holding a questions list."""
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    candidates = [text]
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    for cand in candidates:
        try:
            data = json.loads(cand)
        except Exception:
            continue
        if isinstance(data, dict):
            data = data.get("questions") or data.get("quiz") or []
        if isinstance(data, list):
            return data
    return None


def _parse_questions(raw: str) -> list[dict]:
    if not raw:
        return []
    data = _extract_json(raw)
    out = []
    if data is not None:
        for item in data:
            q = _clean_item(item)
            if q and q not in out:
                out.append(q)
        if out:
            return out
    # Fallback: parse "Q: ..." / "A: ..." or "Question: ..." / "Answer: ..." lines.
    current = None
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        mq = re.match(r"^(?:q|question)\s*\d*\s*[:.)\-]\s*(.+)$", line, re.IGNORECASE)
        ma = re.match(r"^(?:a|answer)\s*\d*\s*[:.)\-]\s*(.+)$", line, re.IGNORECASE)
        if mq:
            if current:
                out.append(current)
            current = {"question": mq.group(1).strip(), "answer": ""}
        elif ma and current:
            current["answer"] = ma.group(1).strip()
    if current:
        out.append(current)
    seen = set()
    unique = []
    for q in out:
        if q["question"] in seen:
            continue
        seen.add(q["question"])
        unique.append(q)
    return unique


async def start_quiz(channel_id: int, subject: str, material: str | None = None) -> str:
    import instructor as ins
    st = ins._state(channel_id)
    system = (
        "You are generating a short quiz for RoSchool students. "
        "Return ONLY a JSON array of 5 objects with keys 'question' and 'answer' "
        "(the expected correct answer). Do not add markdown, comments or extra text. "
        "Questions should be based on the provided material/subject. Keep questions "
        "clear and concise, and always give a short answer key."
    )
    user_msg = f"Subject: {subject or 'general'}.\n"
    if material:
        user_msg += "Material:\n" + material[:4000]
    questions = []
    for attempt in range(2):
        prompt = user_msg
        if attempt:
            prompt += "\nReturn only a valid JSON array of 5 objects. No other text."
        raw = await _ai_request(system, [{"role": "user", "content": prompt}])
        questions = _parse_questions(raw or "")
        if questions:
            break
    if not questions:
        questions = [{"question": f"Explain one key concept in {subject or 'this topic'}.",
                      "answer": ""}]
    st["quiz"] = {
        "subject": subject,
        "questions": questions,
        "index": 0,
        "score": 0,
        "total": len(questions),
        "answers": [],
    }
    st["mode"] = "exam"
    ins.save_state()
    q = questions[0]["question"]
    return f"Quiz started ({len(questions)} questions). Question 1: {q}"


_META_REQUEST_RE = re.compile(
    r"^\s*(?:(?:can|could|would|will)\s+you\s+|please\s+|sir\s+|miss\s+)*"
    r"(?:repeat|say\s+(?:that|it)\s+again|come\s+again|pardon|what(?:'s|\s+was|\s+is)\s+the\s+question|"
    r"read\s+(?:the\s+question\s+)?again|explain\s+(?:that|it|the\s+question)|"
    r"clarify|i\s+don'?t\s+understand|i\s+do\s+not\s+understand|speak\s+slower)"
    r"(?:\b|[?.!]|$)",
    re.IGNORECASE,
)


def _is_meta_request(text: str) -> bool:
    return bool(_META_REQUEST_RE.match(text or ""))


async def answer_quiz(channel_id: int, user, answer_text: str) -> str:
    import instructor as ins
    st = ins._state(channel_id)
    quiz = st.get("quiz")
    if not quiz:
        return "No quiz is running. Start one with /quiz start."
    idx = quiz["index"]
    if idx >= len(quiz["questions"]):
        return "The quiz has already ended. Use /quiz results."
    q = quiz["questions"][idx]
    # Requests to repeat or clarify the question are not answers.
    if _is_meta_request(answer_text):
        return f"Sure. Question {idx + 1}: {q['question']}"
    # Evaluate.
    system = (
        "You are grading a student answer for RDS. First decide whether the "
        "student's message is an answer attempt. If it is NOT an answer attempt "
        "(for example: asks to repeat the question, asks for clarification, says "
        "they do not understand, or talks about something else), reply on the "
        "first line with 'NOT_ANSWER', then on the next lines give a short "
        "helpful reply to the student. Do not reveal the answer. Otherwise, "
        "reply on the first line with 'CORRECT' or 'INCORRECT', then on the next "
        "lines give a brief explanation. Do not reveal the full model answer "
        "unless needed."
    )
    msg = (f"Question: {q['question']}\nExpected: {q['answer']}\n"
           f"Student answer: {answer_text}")
    feedback = ""
    meta = None
    first = ""
    for attempt in range(2):
        prompt_msg = msg
        if attempt:
            prompt_msg += ("\nStart your reply with exactly CORRECT, INCORRECT or "
                           "NOT_ANSWER on the first line.")
        feedback = await _ai_request(system, [{"role": "user", "content": prompt_msg}]) or ""
        raw = feedback.strip()
        meta = re.match(
            r"^[\s*#`_>\"']*(?:not[ _-]?an[ _-]?answer|not_answer|notanswer)\b[ :\-]*(.*)",
            raw, re.IGNORECASE | re.DOTALL,
        )
        first = re.sub(r"^[\s*#`_>\"']+", "", raw.splitlines()[0]).lower() if raw else ""
        if meta or first.startswith("correct") or first.startswith("incorrect"):
            break
    if not feedback:
        feedback = "Noted."
    raw = feedback.strip()
    if meta:
        body = re.sub(r"^[\s*#`_>\"']+", "", meta.group(1)).strip()
        return body or f"Sure. Question {idx + 1}: {q['question']}"
    first = re.sub(r"^[\s*#`_>\"']+", "", raw.splitlines()[0]).lower() if raw else ""
    correct = first.startswith("correct")
    if correct:
        quiz["score"] += 1
    quiz["answers"].append({"q": q["question"], "a": answer_text, "feedback": feedback})
    quiz["index"] += 1
    if quiz["index"] >= len(quiz["questions"]):
        score = quiz["score"]
        total = quiz["total"]
        summary = f"Quiz finished! Score: {score}/{total}."
        # Clear the active quiz so voice/text input goes back to the instructor,
        # but keep the result for /learn results.
        st["last_quiz"] = quiz
        st["quiz"] = None
        st["mode"] = "teaching" if st.get("lesson_title") else "discussion"
        ins.save_state()
        return feedback + "\n" + summary
    next_q = quiz["questions"][quiz["index"]]["question"]
    ins.save_state()
    return feedback + f"\n\nQuestion {quiz['index']+1}: {next_q}"


def stop_quiz(channel_id: int) -> str:
    import instructor as ins
    st = ins._state(channel_id)
    quiz = st.get("quiz")
    if not quiz:
        return "No quiz is running."
    score = quiz["score"]
    total = quiz["index"]
    st["last_quiz"] = quiz
    st["quiz"] = None
    st["mode"] = "teaching" if st.get("lesson_title") else "discussion"
    ins.save_state()
    return f"Quiz stopped. Progress: {score}/{total} correct so far."


def results(channel_id: int) -> str:
    import instructor as ins
    st = ins._state(channel_id)
    quiz = st.get("quiz") or st.get("last_quiz")
    if quiz is None:
        return "No quiz data available."
    return f"Score so far: {quiz['score']}/{quiz['index']} (of {quiz['total']})."
