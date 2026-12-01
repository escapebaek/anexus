"""서버 채점.

브라우저는 "문제 ID → 고른 선택지 번호(1~5)"만 보내고, 정답 비교는 여기서 한다.
정답(correct_option)은 '다', '㉯', '가/가(GPT5)', '4.' 처럼 자유 형식이라
맨 앞의 선택지 기호를 번호로 바꿔 비교한다.
"""
from django.utils.html import strip_tags

OPTION_LABELS = ("가나다라마", "㉮㉯㉰㉱㉲", "12345", "①②③④⑤", "ABCDE")
OPTION_LETTERS = "ABCDE"
EMPTY_OPTION_VALUES = {"", "default"}
MAX_QUESTIONS_PER_RESULT = 2000


def is_blank_option(text):
    return (text or "").replace("​", "").strip().lower() in EMPTY_OPTION_VALUES


def split_option_label(text, number):
    """선택지 앞에 붙은 기호를 떼어낸다: ('㉮ 도파민', 1) → ('㉮', '도파민').
    그 자리에 와야 할 기호('가'/'㉮'/'1'/'①'/'A' 중 number 번째)일 때만 떼고,
    아니면 A~E 를 기호로 쓰고 내용은 그대로 둔다."""
    raw = (text or "").replace("\u200b", "").strip()
    for labels in OPTION_LABELS:
        label = labels[number - 1]
        if raw[:1].upper() != label:
            continue
        rest = raw[1:]
        if not rest:
            return raw[:1], ""
        # '1 L', 'A – UA' 처럼 숫자·영문자로 시작하는 내용은 뒤에 '.' 나 ')' 가 있을 때만 기호로 본다
        if rest[0] in ".)" or (rest[0].isspace() and not label.isascii()):
            return raw[:1], rest.lstrip(".) \t").strip()
    return OPTION_LETTERS[number - 1], raw


def answer_index(correct_option):
    """정답 문자열 → 선택지 번호(1~5). 정답이 없거나 '미정'이면 None (채점 제외)."""
    text = (correct_option or "").replace("​", "").replace("﻿", "").strip()
    text = text.lstrip("/ ").strip()
    if not text or text.lower() == "default" or text.startswith("미정"):
        return None
    first = text[0].upper()
    for labels in OPTION_LABELS:
        pos = labels.find(first)
        if pos >= 0:
            return pos + 1
    return None


def answer_disputed(correct_option):
    """정답에 이견이 있는 문제인지 (채점은 맨 앞 정답으로 그대로 함).
    '나 (이견 있음)' · '라?/라(GPT5)' 처럼 확실하지 않다고 적었거나, '다/라(GPT5)' · '마(AI) / 다' 처럼
    출처마다 정답이 다르거나, '다(GPT5)/미정' 처럼 한쪽은 미정이면 이견. 맨 앞부터 미정이면 '미정'(채점 제외)이라 이견 아님."""
    text = (correct_option or "").replace("\u200b", "").replace("\ufeff", "").strip()
    if answer_index(text) is None:
        return False
    if "이견" in text or "?" in text or "？" in text:
        return True
    letters = set()
    for part in text.split("/"):
        part = part.strip()
        if not part:
            continue
        if part.startswith("미정"):
            return True
        index = answer_index(part)
        if index:
            letters.add(index)
    return len(letters) > 1


def _selected_index(value):
    try:
        index = int(value)
    except (TypeError, ValueError):
        return None
    return index if 1 <= index <= 5 else None


def grade(questions, answers):
    """questions: 화면에 나온 순서대로의 Question 목록, answers: {문제ID(str): 선택지 번호}.
    반환: (개수 dict, 문제별 결과 list)"""
    counts = {"correct": 0, "incorrect": 0, "unanswered": 0, "noanswer": 0}
    details = []
    for question in questions:
        selected = _selected_index(answers.get(str(question.id)))
        correct = answer_index(question.correct_option)
        if correct is None:
            result = "noanswer"
        elif selected is None:
            result = "unanswered"
        elif selected == correct:
            result = "correct"
        else:
            result = "incorrect"
        counts[result] += 1
        details.append({
            "question_id": question.id,
            "question": " ".join(strip_tags(question.question_text).split()),
            "selected": selected,
            "selected_answer": getattr(question, f"option{selected}") if selected else "",
            "correct_answer": question.correct_option or "",
            "result": result,
            "category": question.category.name if question.category else "N/A",
        })
    return counts, details
