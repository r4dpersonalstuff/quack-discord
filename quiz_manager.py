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
    # Evaluate.
    system = (
        "You are grading a student answer for RDS. Given the question and expected "
        "answer, decide if the student's answer is correct or partially correct. "
        "Reply with one short line: 'Correct' or 'Incorrect' followed by a brief "
        "explanation. Do not reveal the full model answer unless needed."
    )
    msg = (f"Question: {q['question']}\nExpected: {q['answer']}\n"
           f"Student answer: {answer_text}")
    feedback = await _ai_request(system, [{"role": "user", "content": msg}])
    if not feedback:
        feedback = "Noted."
    clean = re.sub(r"^[\s*#`_>\"']+", "", feedback.lower())
    correct = clean.startswith("correct")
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
