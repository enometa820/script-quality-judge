"""규칙 검사와 모델 질문을 이어 대본 하나를 판정한다.

주요 기능: 입력 읽기, 네 가지 질문, 다수결, 인용 확인, 결과 만들기.
불리는 곳: judge/__main__.py, tests/test_judge.py
입력: 원문과 장면. 출력: 결과 dict(꼴은 docs/spec/judge.md).
부작용: ask 가 모델을 부르고 답을 저장한다.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from judge import prompts, rules
from judge.llm import MODEL, JudgeError, ask

F8_MIN_MISSING = 1  # 조정용에서 한 칸만 빈 대본도 사람이 정보 부족으로 봤다
NAMES = {**{k: v[0] for k, v in prompts.CHECKS.items()}, "F4": "결론을 바꾸는 누락", "F7": "핵심 장면 누락", "F8": "장르에 맞는 정보량"}


def load(raw: dict) -> dict:
    """두 가지 입력 꼴을 하나로 맞춘다.

    Input: 쇼더스에서 모은 파일이나 직접 쓴 입력.
    Output: source · scenes · kind · format · target_sec · narration_sec.
    Exception: 원문이나 장면이 비면 ValueError.
    """
    if "script" in raw:
        scenes = [s["text"] for s in raw["script"]["sections"]]
        fmt, seconds = raw.get("applied_format"), raw["script"].get("narration_sec")
        source = raw.get("source_text")
    else:
        source, scenes, fmt, seconds = raw.get("source"), raw.get("scenes"), raw.get("format"), raw.get("narration_sec")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("원문이 비었다")
    if not isinstance(scenes, list) or not scenes or not all(isinstance(s, str) and s.strip() for s in scenes):
        raise ValueError("장면이 비었다")
    return {"source": source, "scenes": scenes, "kind": raw.get("kind"), "format": fmt, "target_sec": raw.get("target_sec"), "narration_sec": seconds}


def by_id(answer: dict, ids: list[str]) -> dict:
    """답을 id 로 묶는다. 빠지거나 겹친 답이 있으면 JudgeError. 답하지 않은 질문을 통과로 세지 않기 위해서다."""
    got = [a["id"] for a in answer["answers"]]
    if sorted(got) != sorted(ids):
        raise JudgeError(f"질문과 답이 다르다: 질문 {sorted(ids)}, 답 {sorted(got)}")
    return {a["id"]: a for a in answer["answers"]}


def vote(rounds, decide) -> dict:
    """두 번 묻고 갈리면 한 번 더 물어 다수결로 정한다.

    What: id 마다 decide 값이 많은 쪽과 그쪽 답 하나, 표 수를 돌려준다.
    Why: 같은 질문에도 모델의 답이 바뀐다. 몇 대 몇인지 남겨 약한 판정을 드러낸다.
    Input: rounds 는 회차를 받아 {id: 답} 을 주는 함수, decide 는 답에서 견줄 값을 뽑는 함수다.
    Output: {id: {"value", "answer", "votes"}}. votes 는 「2/3」 꼴이다.
    """
    with ThreadPoolExecutor(2) as pool:
        got = list(pool.map(rounds, (0, 1)))
    if any(decide(got[0][i]) != decide(got[1][i]) for i in got[0]):
        got.append(rounds(2))
    out = {}
    for i in got[0]:
        value, count = Counter(decide(g[i]) for g in got).most_common(1)[0]
        out[i] = {"value": value, "answer": next(g[i] for g in got if decide(g[i]) == value), "votes": f"{count}/{len(got)}"}
    return out


def required_items(source: str, read: dict) -> tuple[list[dict], list[dict]]:
    """원문에서 뽑은 것 가운데 인용이 실제로 있는 것만 확인할 항목으로 만든다. 버린 것도 돌려준다."""
    questions = prompts.SLOTS[read["kind"]]
    numbers = sorted(s["number"] for s in read["slots"])
    if numbers != list(range(1, len(questions) + 1)):
        raise JudgeError(f"필수 칸의 답이 빠지거나 겹쳤다: {numbers}")
    items, dropped = [], []
    for s in read["slots"]:
        if s["in_source"]:
            item = {"id": f"N{s['number']}", "type": "slot", "question": questions[s["number"] - 1], "text": s["answer"], "quote": s["quote"]}
            (items if rules.has_quote(s["quote"], source) else dropped).append(item)
    for n, c in enumerate(read["caveats"][:4], 1):
        item = {"id": f"C{n}", "type": "caveat", "text": c["text"], "quote": c["quote"]}
        (items if rules.has_quote(c["quote"], source) else dropped).append(item)
    return items, dropped


def judge(item: dict, ask=ask) -> dict:
    """대본 하나를 판정한다.

    What: 규칙 → 원문 읽기 → 빠진 것 · 틀린 것 · 제안 → 인용 확인 → 결과 순서로 돈다.
    Why: 막는 이유마다 확인된 인용을 붙여 사람이 바로 고칠 수 있게 한다.
    Input: load 가 맞춘 입력. ask 는 시험에서 가짜로 바꾼다.
    Output: verdict 가 pass 나 fix 인 결과.
    Exception: 모델이 답하지 못하거나 답의 꼴이 어긋나면 JudgeError.
    """
    source, scenes, fmt = item["source"], item["scenes"], item["format"]
    script = "\n".join(scenes)

    # [STEP 1] 규칙으로 답이 나오는 것을 센다.
    hints, light = rules.new_numbers(source, scenes), rules.light_endings(scenes)

    # [STEP 2] 대본을 보여 주지 않고 원문에서 필요한 것을 뽑는다.
    read = ask(*prompts.read_source(source, item["kind"]), check=lambda a: required_items(source, a))
    items, dropped = required_items(source, read)

    # [STEP 3] 빠진 것, 틀린 것, 제안을 묻는다. 답이 빠지면 ask 가 다시 묻는다.
    def ask_each(question: tuple, ids: list[str], run: int = 0) -> dict:
        return by_id(ask(*question, run=run, check=lambda a: by_id(a, ids)), ids)

    def missing_round(run: int) -> dict:
        ordered = items[::-1] if run % 2 else items
        return ask_each(prompts.find_missing(source, scenes, ordered), [i["id"] for i in items], run)

    def wrong_round(run: int) -> dict:
        ids = [*prompts.CHECKS, *(["F7"] if fmt in prompts.BEATS else [])]
        return ask_each(prompts.find_wrong(source, scenes, fmt, hints, bool(run % 2), light), ids, run)

    # 대본에 있다고 했는데 인용이 대본에 없으면 「모름」으로 둔다. 있다고도 없다고도 세지 않는다.
    def coverage(a: dict) -> str:
        if a["covered"]:
            return "있음" if rules.has_quote(a["quote"], script) else "모름"
        return "오해" if a["misleads"] else "없음"

    with ThreadPoolExecutor(3) as pool:
        missing_job = pool.submit(vote, missing_round, coverage) if items else None
        wrong_job = pool.submit(vote, wrong_round, lambda a: a["violated"])
        advice_job = pool.submit(ask_each, prompts.suggest(scenes, read["kind"]), list(prompts.SUGGESTIONS))
        missing = missing_job.result() if missing_job else {}
        wrong, advice = wrong_job.result(), advice_job.result()

    # [STEP 4] 틀린 것은 대본의 인용이 있어야 남긴다. 원문 인용을 냈다면 그것도 있어야 한다.
    issues = []
    for key, result in wrong.items():
        a = result["answer"]
        if not result["value"]:
            continue
        issue = {"id": key, "name": NAMES[key], "scene": a["scene"], "script_quote": a["script_quote"], "source_quote": a["source_quote"], "reason": a["reason"], "votes": result["votes"]}
        in_script = 1 <= a["scene"] <= len(scenes) and rules.has_quote(a["script_quote"], scenes[a["scene"] - 1])
        # 단정 · 과장은 견줄 원문이 있어야 성립한다. 장면 누락은 인용할 대본 구절이 없는 것이 정상이다.
        in_source = rules.has_quote(a["source_quote"], source) if a["source_quote"].strip() else key != "F3"
        (issues if (in_script or key == "F7") and in_source else dropped).append(issue)

    # [STEP 5] 빠진 것을 F4 와 F8 로 나눈다.
    blanks = []
    for i in items:
        result = missing[i["id"]]
        i["state"], i["votes"] = result["value"], result["votes"]
        row = {"scene": None, "script_quote": "", "source_quote": i["quote"], "votes": result["votes"]}
        if i["type"] == "slot" and result["value"] in ("없음", "오해"):
            blanks.append({"id": "F8", "name": NAMES["F8"], "item": i["id"], **row, "reason": f"「{i['question']}」의 답이 없다: {i['text']}"})
        elif i["type"] == "caveat" and result["value"] == "오해":
            issues.append({"id": "F4", "name": NAMES["F4"], **row, "reason": f"{i['text']} {result['answer']['reason']}"})
    # 뉴스는 「왜」(N3)와 「영향」(N4) 가운데 하나만 있으면 된다. 둘 다 요구하면 멀쩡한 뉴스 대본을 막는다.
    if read["kind"] == "news" and any(i["id"] in ("N3", "N4") and i["state"] == "있음" for i in items):
        blanks = [b for b in blanks if b["item"] not in ("N3", "N4")]
    # 같은 원문 구절이 빠진 것을 F4 가 이미 지적했으면 F8 로 되풀이하지 않는다.
    told = [rules.squash(i["source_quote"]) for i in issues if i["id"] == "F4"]
    blanks = [b for b in blanks if not any(q in t or t in q for t in told for q in [rules.squash(b["source_quote"])])]
    if len(blanks) >= F8_MIN_MISSING:
        issues += blanks

    # [STEP 6] 표가 갈린 지적은 막지 않고 「확인해 볼 것」으로 내린다.
    unsure = [i for i in issues if i["votes"] in ("1/3", "2/3")]
    issues = [i for i in issues if i not in unsure]

    # [STEP 7] 제안과 참고 값을 붙인다. 이것들은 결과를 바꾸지 않는다.
    suggestions = [
        {"id": k, "scene": a["scene"], "script_quote": a["script_quote"], "advice": a["advice"]}
        for k, a in advice.items() if a["needed"] and rules.has_quote(a["script_quote"], script)
    ]
    suggestions += [{"id": "S2", "scene": n, "script_quote": scenes[n - 1], "advice": "숫자가 3개 이상이다. 나누거나 줄인다"} for n in rules.dense_scenes(scenes)]
    return {
        "verdict": "fix" if issues else "pass",
        "kind": read["kind"],
        "issues": sorted(issues, key=lambda i: i["id"]),
        "unsure": sorted(unsure, key=lambda i: i["id"]),
        "suggestions": sorted(suggestions, key=lambda s: s["id"]),
        "amount": rules.amount(scenes, item["target_sec"], item["narration_sec"]),
        "required": items,
        "dropped": dropped,
        "meta": {"model": MODEL, "criteria_version": prompts.CRITERIA_VERSION},
    }
