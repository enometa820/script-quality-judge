"""판정 흐름을 가짜 모델로 시험한다. 실행: python3 -m unittest tests.test_judge"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from judge import llm, rules
from judge.core import judge, load
from judge.llm import JudgeError

SOURCE = "정리함은 집게로 고정한다. 두께 5cm가 넘는 상판에는 달 수 없다. 가격은 21,000원이다. 전선이 바닥에 뒤엉켜 걸린다."
SCENES = ["전선이 바닥에 뒤엉켜 자꾸 걸렸어요.", "이 정리함은 집게로 고정해요.", "가격은 21,000원이에요."]


class FakeModel:
    """질문 종류를 스키마로 알아보고 정한 답을 준다. 회차마다 다른 답도 줄 수 있다."""

    def __init__(self, covered=None, wrong=None, caveat=False):
        self.covered, self.wrong, self.caveat, self.runs, self.kind = covered or {}, wrong or {}, caveat, [], "product"

    def __call__(self, prompt, schema, run=0, check=None):
        props = schema["properties"]
        if "slots" in props:
            quotes = ["전선이 바닥에 뒤엉켜 걸린다", "집게로 고정한다", "가격은 21,000원이다", "두께 5cm가 넘는 상판에는 달 수 없다"]
            slots = [{"number": n, "in_source": True, "answer": q, "quote": q} for n, q in enumerate(quotes, 1)]
            return {"kind": self.kind, "slots": slots, "caveats": [{"text": "두꺼운 상판 제한", "quote": quotes[3]}] if self.caveat else []}
        ids = props["answers"]["items"]["properties"]["id"]["enum"]
        if ids[0].startswith("S"):
            return {"answers": [{"id": i, "needed": False, "scene": 0, "script_quote": "", "advice": ""} for i in ids]}
        self.runs.append((ids[0][0], run))
        if ids[0][0] in "NC":
            default = {"covered": True, "quote": SCENES[1], "misleads": False, "reason": ""}
            return {"answers": [{"id": i, **default, **self.pick(self.covered, i, run)} for i in ids]}
        default = {"violated": False, "scene": 0, "script_quote": "", "source_quote": "", "reason": ""}
        return {"answers": [{"id": i, **default, **self.pick(self.wrong, i, run)} for i in ids]}

    @staticmethod
    def pick(table, key, run):
        """값이 목록이면 회차에 맞는 답을 준다."""
        value = table.get(key, {})
        return value[run] if isinstance(value, list) else value


def run(model, scenes=SCENES, **extra):
    """가짜 모델로 판정한다."""
    return judge(load({"source": SOURCE, "scenes": scenes, "kind": "product", **extra}), ask=model)


MISSING = {"covered": False, "quote": ""}
MADE_UP = {"violated": True, "scene": 2, "script_quote": "집게로 고정해요", "source_quote": "", "reason": "근거 없음"}


class JudgeTest(unittest.TestCase):
    def test_clean_script_passes(self):
        result = run(FakeModel())
        self.assertEqual((result["verdict"], result["issues"]), ("pass", []))

    def test_missing_slot_blocks_with_source_quote(self):
        result = run(FakeModel(covered={"N4": MISSING}))
        self.assertEqual([i["id"] for i in result["issues"]], ["F8"])
        self.assertIn("5cm", result["issues"][0]["source_quote"])

    def test_caveat_blocks_only_when_it_misleads(self):
        self.assertEqual(run(FakeModel(covered={"C1": MISSING}, caveat=True))["verdict"], "pass")
        result = run(FakeModel(covered={"C1": {**MISSING, "misleads": True}}, caveat=True))
        self.assertEqual([i["id"] for i in result["issues"]], ["F4"])

    def test_same_omission_is_reported_once(self):
        gone = {**MISSING, "misleads": True}
        result = run(FakeModel(covered={"C1": gone, "N4": MISSING, "N1": MISSING}, caveat=True))
        self.assertEqual([i["id"] for i in result["issues"]], ["F4", "F8"])

    def test_news_needs_why_or_effect_not_both(self):
        def news(**covered):
            model = FakeModel(covered=covered)
            model.kind = "news"
            return run(model, kind="news")["verdict"]
        self.assertEqual(news(N3=MISSING), "pass")
        self.assertEqual(news(N4=MISSING), "pass")
        self.assertEqual(news(N3=MISSING, N4=MISSING), "fix")
        self.assertEqual(news(N1=MISSING), "fix")
        self.assertEqual(run(FakeModel(covered={"N3": MISSING}))["verdict"], "fix")

    def test_made_up_quote_is_dropped(self):
        self.assertEqual(run(FakeModel(wrong={"F1": MADE_UP}))["verdict"], "fix")
        for change in ({"script_quote": "대본에 없는 말입니다"}, {"scene": 1}, {"scene": 9}, {"source_quote": "원문에 없는 말입니다"}):
            result = run(FakeModel(wrong={"F1": {**MADE_UP, **change}}))
            self.assertEqual((result["verdict"], len(result["dropped"])), ("pass", 1), change)

    def test_overclaim_needs_source_quote(self):
        self.assertEqual(run(FakeModel(wrong={"F3": MADE_UP}))["verdict"], "pass")

    def test_unproven_coverage_is_unknown(self):
        result = run(FakeModel(covered={"N1": {"covered": True, "quote": "대본에 없는 근거입니다"}}))
        self.assertEqual((result["verdict"], result["required"][0]["state"]), ("pass", "모름"))

    def test_split_votes_ask_again(self):
        model = FakeModel(wrong={"F1": [MADE_UP, {}, MADE_UP]})
        result = run(model)
        self.assertEqual((result["verdict"], result["unsure"][0]["votes"]), ("pass", "2/3"))
        self.assertIn(("F", 2), model.runs)
        self.assertNotIn(("N", 2), model.runs)

    def test_three_way_split_does_not_block(self):
        unknown = {"covered": True, "quote": "대본에 없는 근거입니다"}
        result = run(FakeModel(covered={"N4": [MISSING, unknown, {}]}))
        self.assertEqual((result["verdict"], len(result["unsure"])), ("pass", 1))

    def test_format_beat_only_when_known(self):
        beat = {"violated": True, "reason": "해결이 없다"}
        self.assertEqual(run(FakeModel(wrong={"F7": beat}), format="problem_solution")["verdict"], "fix")
        self.assertEqual(run(FakeModel(wrong={"F7": beat}), format="auto")["verdict"], "pass")

    def test_unanswered_question_is_error(self):
        def silent(prompt, schema, run=0, check=None):
            answer = FakeModel()(prompt, schema, run)
            if "answers" in answer:
                answer["answers"].pop()
            return answer
        with self.assertRaises(JudgeError):
            run(silent)

    def test_bad_input(self):
        for raw in ({}, {"source": " ", "scenes": ["가"]}, {"source": "글", "scenes": []}, {"source": "글", "scenes": [""]}):
            with self.assertRaises(ValueError):
                load(raw)


class RulesTest(unittest.TestCase):
    def test_quote(self):
        self.assertTrue(rules.has_quote("가격은 21,000 원", SOURCE))
        self.assertTrue(rules.has_quote("정리함은 … 달 수 없다", SOURCE))
        for bad in ("달 수 없다 … 정리함은", "가격은 22,000원", "가격", "", "…"):
            self.assertFalse(rules.has_quote(bad, SOURCE), bad)

    def test_light_endings(self):
        self.assertEqual(rules.light_endings(["검거했대요. 처벌받죠.", "밝혔습니다.", "좋아요"]), 2)

    def test_numbers_and_amount(self):
        self.assertEqual(rules.new_numbers("21,000원", ["21000원이고 5개"]), [{"scene": 1, "number": "5"}])
        self.assertEqual(rules.amount(["가" * 154], 35, 21.6)["chars_short"], 96)
        self.assertTrue(rules.amount(["가나다"], None, None)["estimated"])


class AskTest(unittest.TestCase):
    def test_cache_and_failure(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(llm.time, "sleep"), mock.patch.object(llm, "log_error") as log:
            with mock.patch.object(llm, "call_model", return_value={"a": 1}) as call:
                self.assertEqual([llm.ask("q", {}, folder=Path(folder)) for _ in range(2)], [{"a": 1}] * 2)
                llm.ask("q", {}, run=1, folder=Path(folder))
                self.assertEqual(call.call_count, 2)
            with mock.patch.object(llm, "call_model", side_effect=OSError("끊김")) as call:
                with self.assertRaises(JudgeError):
                    llm.ask("다른 질문", {}, folder=Path(folder))
                self.assertEqual((call.call_count, log.call_count), (3, 3))

    def test_incomplete_answer_is_asked_again(self):
        def check(answer):
            if not answer.get("done"):
                raise JudgeError("답이 빠졌다")
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(llm.time, "sleep"), mock.patch.object(llm, "log_error"):
            with mock.patch.object(llm, "call_model", return_value={}):
                llm.ask("q", {}, folder=Path(folder))
            with mock.patch.object(llm, "call_model", side_effect=[{}, {"done": 1}]) as call:
                for _ in range(2):
                    self.assertEqual(llm.ask("q", {}, check=check, folder=Path(folder)), {"done": 1})
                self.assertEqual(call.call_count, 2)


if __name__ == "__main__":
    unittest.main()
