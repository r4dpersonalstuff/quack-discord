"""Quiz / examination manager for the RDS AI Instructor."""
import json
import re

from chat import _ai_request


def _parse_questions(raw: str) -> list[dict]:
    if not raw:
        return []
    # Try to extract a JSON array.
    m = re.search(r"\[[\s\S]*\]", raw)
    if m:
        try:
            data = json.loads(m.group(0))
            out = []
            for item in data:
                if isinstance(item, dict) and item.get("question"):
                    out.append({
                        "question": str(item.get("question")),
                        "answer": str(item.get("answer", "")),
                    })
            if out:
                return out
        except Exception:
            pass
    # Fallback: treat each line starting with Q as a question.
    out = []
    for line in raw.splitlines():
        line = line.strip()
        if re.match(r"^(q|question)\d*[:.)]", line, re.IGNORECASE):
            out.append({"question": line, "answer": ""})
    return out


async def start_quiz(channel_id: int, subject: str, material: str | None = None) -> str:
    import instructor as ins
    st = ins._state(channel_id)
    system = (
        "You are generating a short quiz for RoSchool students. "
        "Return ONLY a JSON array of 5 objects with keys 'question' and 'answer' "
        "(the expected correct answer). Questions should be based on the provided "
        "material/subject. Keep questions clear and concise."
    )
    user_msg = f"Subject: {subject or 'general'}.\n"
    if material:
        user_msg += "Material:\n" + material[:4000]
    raw = await _ai_request(system, [{"role": "user", "content": user_msg}])
    questions = _parse_questions(raw or "")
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
    feedback = await _ai_request(system, [{"role": "user", "content": msg}])
    if not feedback:
        feedback = "Noted."
    raw = feedback.strip()
    meta = re.match(
        r"^[\s*#`_>\"']*(?:not[ _-]?an[ _-]?answer|not_answer|notanswer)\b[ :\-]*(.*)",
        raw, re.IGNORECASE | re.DOTALL,
    )
    if meta:
        body = re.sub(r"^[\s*#`_>\"']+", "", meta.group(1)).strip()
        return body or f"Sure. Question {idx + 1}: {q['question']}"
    first = re.sub(r"^[\s*#`_>\"']+", "", raw.splitlines()[0]).lower()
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
        # but keep the result for /quiz_results.
        st["last_quiz"] = quiz
        st["quiz"] = None
        st["mode"] = "teaching" if st.get("lesson_title") else "discussion"
        return feedback + "\n" + summary
    next_q = quiz["questions"][quiz["index"]]["question"]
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
    return f"Quiz stopped. Progress: {score}/{total} correct so far."


def results(channel_id: int) -> str:
    import instructor as ins
    st = ins._state(channel_id)
    quiz = st.get("quiz") or st.get("last_quiz")
    if quiz is None:
        return "No quiz data available."
    return f"Score so far: {quiz['score']}/{quiz['index']} (of {quiz['total']})."
