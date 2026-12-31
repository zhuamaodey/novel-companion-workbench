"""用虚构章节核对两侧章序、引用和送审边界，不调用真实 CLI。"""
import json
import unittest
from unittest.mock import Mock

from companion.comparison import BEATS, SIDES, Chapter, compare, validate
from companion.reading import MAX_TEXT


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.books = (
            (Chapter("本地书名甲", "借钟三日。"), Chapter("中卷", "钟停了。"),
             Chapter("尾声", "🔔天亮了。\n钟已归还。是谁修的？")),
            (Chapter("本地书名乙", "借伞三日。"), Chapter("中卷", "伞破了。"),
             Chapter("尾声", "雨雨雨，借伞人呢？")),
        )
        self.evidence = {
            "参考书": {
                "开场承诺": {"chapter": 1, "quote": "借钟三日。"},
                "首次推进": {"chapter": 2, "quote": "钟停了。"},
                "兑现": {"chapter": 3, "quote": "钟已归还。"},
                "章末悬念": {"chapter": 3, "quote": "是谁修的？"},
            },
            "自稿": {
                "开场承诺": {"chapter": 1, "quote": "借伞三日。"},
                "首次推进": {"chapter": 2, "quote": "伞破了。"},
                "兑现": None,
                "章末悬念": {"chapter": 3, "quote": "借伞人呢？"},
            },
        }
        self.comments = {
            side: {beat: {"expectation": f"{side}{beat}的期待", "emotion": "紧张转为惊讶"}
                   for beat in reversed(BEATS)} for side in reversed(SIDES)
        }
        self.ask = Mock(side_effect=[self.evidence, self.comments])

    def test_same_number_distinct_books_and_no_invented_payoff(self):
        self.evidence["参考书"]["开场承诺"]["extra"] = "不转交附加指令"
        result = compare(self.books, self.ask)
        self.assertEqual(len(result), 8)
        self.assertEqual(result[0, 2].chapter, 2)
        self.assertIn("钟已归还。", result[0, 2].text())
        self.assertIn("参考书兑现的期待", result[0, 2].text())
        self.assertIn("紧张转为惊讶", result[0, 2].text())
        self.assertIn("自稿章末悬念的期待", result[1, 3].text())
        self.assertEqual(result[1, 0].chapter, 0)
        self.assertEqual(result[1, 0].quote, "借伞三日。")
        self.assertIsNone(result[1, 2].chapter)
        self.assertIn("未见明确的兑现", result[1, 2].text())
        self.assertNotIn("期待", result[1, 2].text())
        self.assertEqual([c.args[0] for c in self.ask.call_args_list], ["codex", "claude"])
        for call in self.ask.call_args_list:
            prompt = call.args[1]
            self.assertNotIn("本地书名", prompt)
            self.assertNotIn("不转交附加指令", prompt)
            material = json.loads(prompt.split("选章材料\n")[1])
            self.assertEqual(material["参考书"][2], {"chapter": 3, "text": self.books[0][2].text})
            self.assertEqual(material["自稿"][0], {"chapter": 1, "text": "借伞三日。"})

    def test_no_cross_book_or_cross_chapter_fallback_or_ambiguous_jump(self):
        self.evidence["自稿"]["开场承诺"] = {"chapter": 1, "quote": "借钟三日。"}
        self.evidence["自稿"]["首次推进"] = {"chapter": 1, "quote": "伞破了。"}
        self.evidence["自稿"]["章末悬念"] = {"chapter": 3, "quote": "雨雨"}
        self.evidence["参考书"]["兑现"] = {"chapter": 3, "quote": "捏造的引用"}
        result = compare(self.books, self.ask)
        for key in ((1, 0), (1, 1), (1, 3), (0, 2)):
            self.assertIsNone(result[key].chapter)
            self.assertFalse(result[key].quote)
            self.assertFalse(result[key].emotion)
        self.assertIn("多次", result[1, 3].text())
        self.assertNotIn("捏造的引用", self.ask.call_args.args[1])
        self.assertEqual(result[0, 1].quote, "钟停了。")

    def test_invalid_pointers_do_not_reach_claude(self):
        for side in SIDES:
            for beat, chapter in zip(BEATS, (True, 0, 4, "1")):
                self.evidence[side][beat] = {"chapter": chapter, "quote": "借钟三日。"}
        self.evidence["自稿"]["兑现"] = {"chapter": 3, "quote": " "}
        self.evidence["参考书"]["章末悬念"] = {"chapter": 3, "quote": "天亮了。\n钟已归还。"}
        result = compare(self.books, self.ask)
        self.assertTrue(all(f.chapter is None and f.reason for f in result.values()))
        self.ask.assert_called_once()

    def test_counts_blank_and_total_checked_before_dispatch(self):
        ch = Chapter("标题", "字")
        at_limit = ((ch,)*5, (ch, ch, Chapter("长章", "风" * (MAX_TEXT - 7))))
        validate(at_limit)
        for books in (self.books[:1], ((ch,)*2, (ch,)*5), ((ch,)*3, (ch,)*6),
                      ((ch,)*3, (ch, ch, Chapter("空章", "\n "))), (at_limit[0], at_limit[1] + (ch,))):
            with self.assertRaises(ValueError):
                compare(books, self.ask)
        self.ask.assert_not_called()

    def test_malformed_model_response_hides_payload(self):
        self.comments["参考书"]["兑现"] = {"expectation": "不能显示的内容", "emotion": []}
        for replies in ([{"错误": "不能显示的内容"}], [self.evidence, self.comments]):
            with self.assertRaises(ValueError) as caught:
                compare(self.books, Mock(side_effect=replies))
            self.assertNotIn("不能显示的内容", str(caught.exception))
