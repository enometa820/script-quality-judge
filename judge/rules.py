"""모델 없이 답이 나오는 검사를 모은다.

주요 기능: 숫자 대조, 분량 계산, 인용 확인.
불리는 곳: judge/core.py, tests/test_judge.py
입력: 원문과 장면 문장. 출력: 파이썬 값. 부작용: 없음.
"""
import re
import unicodedata

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
CHARS_PER_SEC = 7.1  # 모은 대본 23개의 글자 수 ÷ 낭독 초. 1.1배속이다
MIN_QUOTE = 4  # 정규화한 글자 수. 이보다 짧으면 우연히 맞는다


def numbers(text: str) -> list[str]:
    """글의 숫자를 쉼표를 빼고 순서대로 돌려준다."""
    return [n.replace(",", "") for n in NUMBER.findall(text)]


def new_numbers(source: str, scenes: list[str]) -> list[dict]:
    """원문에 같은 꼴로 없는 숫자를 장면 번호와 함께 돌려준다. 표기만 다를 수 있어 후보일 뿐이다."""
    known = set(numbers(source))
    return [{"scene": i, "number": n} for i, s in enumerate(scenes, 1) for n in numbers(s) if n not in known]


def squash(text: str) -> str:
    """대조용으로 글자와 숫자만 남긴다. 띄어쓰기와 문장부호 차이로 맞는 인용을 버리지 않기 위해서다."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def has_quote(quote: str, text: str) -> bool:
    """인용이 글에 실제로 있는지 본다.

    What: 정규화한 인용이 글에 이어진 채로 있는지 확인한다. 줄임표로 나눈 조각은 순서대로 있어야 한다.
    Why: 모델이 지어낸 근거로 대본을 막지 않는다.
    Input: 인용과 대조할 글. Output: 있으면 True.
    """
    parts = [squash(p) for p in re.split(r"\.{3,}|…", quote)]
    parts = [p for p in parts if p]
    if sum(map(len, parts)) < MIN_QUOTE:
        return False
    body, at = squash(text), 0
    for part in parts:
        found = body.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return True


def amount(scenes: list[str], target_sec: float | None, narration_sec: float | None) -> dict:
    """분량을 센다. 결과를 막지 않는 참고 값이다.

    Input: 장면, 목표 초, 낭독 초(없으면 글자 수로 추정한다).
    Output: 글자 수, 낭독 초, 추정 여부, 목표가 있으면 비율과 모자란 글자 수.
    """
    chars = len(" ".join(scenes))
    seconds = narration_sec or chars / CHARS_PER_SEC
    out = {"chars": chars, "narration_sec": round(seconds, 1), "estimated": not narration_sec}
    if target_sec:
        out["target_sec"] = target_sec
        out["filled"] = round(seconds / target_sec, 2)
        out["chars_short"] = max(0, round((target_sec - seconds) * chars / seconds)) if seconds else 0
    return out


LIGHT = re.compile(r"(대요|래요|죠|거든요)[.?!]?$")


def light_endings(scenes: list[str]) -> int:
    """「~대요 · ~죠 · ~거든요」로 끝나는 문장 수를 센다. 라벨 30개에서 뉴스에 2개 이상 있던 대본 3개는 모두 수정 필요였다."""
    sentences = [x.strip() for s in scenes for x in re.split(r"(?<=[.?!])\s+", s) if x.strip()]
    return sum(bool(LIGHT.search(x)) for x in sentences)


def dense_scenes(scenes: list[str]) -> list[int]:
    """숫자가 3개 이상이라 한 번 듣고 따라가기 어려울 장면 번호를 돌려준다(S2)."""
    return [i for i, s in enumerate(scenes, 1) if len(numbers(s)) >= 3]
