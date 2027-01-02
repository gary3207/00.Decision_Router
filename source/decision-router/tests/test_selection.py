import importlib.util
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_pkg = types.ModuleType("sel_pkg")
_pkg.__path__ = [str(ROOT)]
sys.modules["sel_pkg"] = _pkg
sel = importlib.import_module("sel_pkg.selection")

HEAD = "| 순\u2060위 | 구\u2060성 | 추\u2060론 강\u2060도 | 평균 통과 / 7 | 1\u2060회 | 2회 | 3회 | 다수결 | 형식\u2060만 틀림 | 실제 오답 |\n"
LEVELS = "| 구성 | L1 · 하<br>2 | L2 · 중하<br>1 | L3 · 중<br>1 | L4 · 중상<br>1 | L5 · 상<br>1 | L6 · 최\u2060상<br>1 | 합계<br>7 |\n"
SOL = "[GPT\u20116.2 Sol (high)](models/sol.md)<br><sup>v4.3</sup>"
LOCAL = "[Glimmer 1.5<br>+ DF (muse\u2011inference)](models/glimmer.md)<br><sup>v4.3</sup>"


def rule(head):
    return head + "| --- " * (head.count("|") - 1) + "|\n"


# The open-weight section repeats the local rows under the same headings; the two tables of a section differ in order.
PAGE = f"""# 코딩 순위

## Open Weight 순위

### 점수

{rule(HEAD)}| 🥇 | {LOCAL} | xhigh | **0.0** | 0 | 0 | 0 | 0 | 0 | 21 |

## 전체 순위 (클라우드 포함)

### 점수

{rule(HEAD)}| 🥇 | {SOL} | high | **5.7** (+0.7) | 6 | 5 | 6 | 6 | 2 | 2 |
| 2 | {LOCAL} | xhigh | **5.3** | 5 | 5 | 6 | 5 | 0 | 5 |

### 소요시간과 속도

{rule("| 순위 | 구성 | 3회 합\u2060계 | 1회 | 2회 | 3회 | 문항 평균 |" + chr(10))}| 🥇 | {SOL} | 21\u2060분 | 7분 | 7분 | 7분 | 1분 0초 |
| 2 | {LOCAL} | 1시간 3분 | 21분 | 21분 | 21분 | 3분 0초 |

### 난이도별 평균 통과

통과 문항 수의 3회 평균입니다.

{rule(LEVELS)}| {LOCAL} | 2.0 | 1.0 | 1.0 | 0.7 | 0.3 | 0.3 | 5.3 |
| {SOL} | 2.0 | 1.0 | 0.3 (+0.7) | 1.0 | 1.0 | 0.3 | 5.7 (+0.7) |

### 난이도별 다수결 통과

{rule(LEVELS)}| {SOL} | 9 | 9 | 9 | 9 | 9 | 9 | 9 |
"""
PAGES = dict.fromkeys(sel.CATEGORIES, PAGE)


class ParseTest(unittest.TestCase):
    def test_reads_the_average_run_by_name(self):
        sol, local = sel.parse_ab(PAGES)
        self.assertEqual((sol["name"], sol["effort"], local["name"], local["effort"]),
                         ("GPT-6.2 Sol", "high", "Glimmer 1.5 + DF (muse-inference)", "xhigh"))
        self.assertEqual((set(sol["levels"]), set(sol["secs"])), (set(sel.CATEGORIES), set(sel.CATEGORIES)))
        self.assertEqual((sol["secs"]["summary"], local["secs"]["coding"]), (420, 1260))  # one run
        # a right answer in the wrong format counts as right
        self.assertEqual(sol["levels"]["coding"], [[2, 2], [1, 1], [1, 1], [1, 1], [1, 1], [1 / 3, 1]])
        self.assertEqual(local["levels"]["coding"], [[2, 2], [1, 1], [1, 1], [2 / 3, 1], [1 / 3, 1], [1 / 3, 1]])

    def test_changed_layout_or_totals_raise(self):
        for old, new in (("## 전체 순위", "## 순위"), ("### 소요시간과 속도", "### 시간"), ("| 6 | 5 | 6 | 6 | 2 |", "| 6 | 6 | 6 | 6 | 2 |"),
                         ("| 6 | 5 | 6 | 6 | 2 |", "| 6 | 5 | 6 | 6 | 1 |"), ("L6 · 최\u2060상", "L7 · 최상"), ("형식\u2060만 틀림", "형식 오류")):
            with self.subTest(new=new), self.assertRaises(ValueError):
                self.assertIn(old, PAGE)
                sel.parse_ab({**PAGES, "summary": PAGE.replace(old, new)})
        with self.assertRaises(ValueError):  # empty tables must not replace good scores
            sel.parse_ab(dict.fromkeys(PAGES, "\n".join(line for line in PAGE.splitlines() if "models/" not in line)))
        with self.assertRaises(ValueError):  # a model missing from one category
            sel.parse_ab({**PAGES, "summary": PAGE.replace("Glimmer 1.5", "Glimmer 2")})


def fact(index, cost, secs=1, wrong=0):
    return {"index": index, "cost": cost, "secs": secs, "wrong": wrong}


class ChooseTest(unittest.TestCase):
    TABLE = {("a/weak", "low"): fact(30, 1, secs=9), ("b/mid", "low"): fact(75, 2, secs=5, wrong=2),
             ("b/mid", "high"): fact(80, 3, secs=7, wrong=1), ("a/top", "low"): fact(100, 9, secs=1)}

    def test_gates_then_cheapest_or_fastest(self):
        self.assertEqual(sel.choose(self.TABLE, 1)[0], ("a/weak", "low"))
        self.assertEqual(sel.choose(self.TABLE, 5), [("b/mid", "high"), ("a/top", "low")])  # mid@low: 2 more wrong
        self.assertEqual(sel.choose(self.TABLE, 5, fast=True)[0], ("a/top", "low"))
        self.assertEqual(sel.choose(self.TABLE, 6), [("a/top", "low")])
        # averages of three runs: exactly one more wrong answer still passes, 1 1/3 does not
        thirds = {("a/best", "low"): fact(100, 9, wrong=2 / 3), ("a/one", "low"): fact(100, 2, wrong=25 - 70 / 3),
                  ("a/more", "low"): fact(100, 1, wrong=2)}
        self.assertEqual(sel.choose(thirds, 1)[0], ("a/one", "low"))

    def test_limits_do_not_lower_the_bar(self):
        only = lambda key: lambda p: p[0] == key
        self.assertEqual(sel.choose(self.TABLE, 6, only("b/mid")), [("b/mid", "high")])  # none passes: the strongest
        self.assertEqual(sel.choose(self.TABLE, 1, only("nope")), [])

    def test_unmeasured_pair_is_used_only_when_no_measured_one_passes(self):
        table = {("a/new", "low"): fact(100, 1, wrong=None), ("b/old", "low"): fact(80, 5)}
        self.assertEqual(sel.choose(table, 5), [("b/old", "low")])
        self.assertEqual(sel.choose(table, 6), [("a/new", "low")])

    def test_need(self):
        self.assertEqual([sel.need(d, i) for d, i in ((1, 0), (3, 1), (5, 1), (1, 2), (5, 2), (6, 1), (6, 2))],
                         [1, 3, 5, 4, 6, 6, 6])

    def test_facts_use_the_category_and_only_questions_up_to_the_difficulty(self):
        aa = {"gpt-6-2-sol-high": {"evaluations": {"artificial_analysis_intelligence_index": 50,
                                                   "artificial_analysis_engineering_index": 60},
                                   "artificial_analysis_intelligence_index_cost": {"cost_per_task": {"total_cost": 0.5}},
                                   "performance_v3": {"mean_output_tokens_per_second": 50,
                                                      "mean_time_to_first_answer_token_seconds": 2}}}
        ab = [{"name": "GPT-6.2 Sol", "effort": "high", "secs": dict.fromkeys(sel.CATEGORIES, 10),
               "levels": {c: [[1, 1], [0, 0], [0, 0], [0, 0], [3, 4]] for c in sel.CATEGORIES}}]
        cands = [{"provider": "openai-codex", "model": "gpt-6.2-sol"}, {"provider": "x", "model": "no-scores"}]
        k = ("openai-codex/gpt-6.2-sol", "high")
        self.assertEqual(sel.facts(cands, aa, ab, "coding", 4), {k: fact(60, 0.5, 2, 0)})
        self.assertEqual(sel.facts(cands, aa, ab, "reasoning", 5), {k: fact(50, 0.5, 2, 1)})
        self.assertEqual(sel.facts(cands, aa, ab, "other", 5), {k: fact(50, 0.5, 12, None)})

    def test_local_model_is_free_and_judged_by_its_own_test_row(self):
        aa = {"muse-glimmer-1-5": {"evaluations": {"artificial_analysis_intelligence_index": 31,
                                                   "artificial_analysis_engineering_index": 28},
                                   "artificial_analysis_intelligence_index_cost": {"cost_per_task": {"total_cost": 0.4}},
                                   "performance_v3": {"mean_output_tokens_per_second": 200}}}
        row = lambda name, right: {"name": name, "effort": "xhigh", "secs": dict.fromkeys(sel.CATEGORIES, 500),
                                   "levels": {c: [[1, 1], [0, 0], [0, 0], [0, 0], [right, 4]] for c in sel.CATEGORIES}}
        ab = [row("Muse Glimmer 1.5", 0), row("Muse Glimmer 1.5 + DFlash", 2)]
        name = "Muse Glimmer 1.5 + DFlash"
        self.assertEqual(sel.local_fact("Muse-Glimmer-1.5", aa, ab, name, "coding", 5), fact(28, 0, 100, 2))
        self.assertEqual(sel.local_fact("Muse-Glimmer-1.5", aa, ab, name, "coding", 4), fact(28, 0, 100, 0))
        # AA's speed is a cloud host's, not this machine's
        self.assertEqual(sel.local_fact("Muse-Glimmer-1.5", aa, ab, name, "other", 5), fact(31, 0, float("inf"), None))
        self.assertIsNone(sel.local_fact("unknown", aa, ab, name, "coding", 1))

    def test_balance_keeps_the_order_and_never_empties_the_list(self):
        u = lambda week: {"windows": [{"label": "Weekly", "used_percent": week}]}
        ranked = [("a/x", "low"), ("custom/l", ""), ("b/y", "low")]
        usage = {"a": u(90), "b": u(60)}
        self.assertEqual(sel.balance(ranked, {"a", "b"}, usage), ranked[1:])
        self.assertEqual(sel.balance(ranked[:1], {"a", "b"}, usage), ranked[:1])

    def test_spared_provider_by_weekly_quota_only(self):
        u = lambda week, session=0: {"windows": [{"label": "Session", "used_percent": session},
                                                 {"label": "Weekly", "used_percent": week}]}
        self.assertEqual(sel.spared({"a", "b"}, {"a": u(90), "b": u(70)}), {"a"})
        self.assertEqual(sel.spared({"a", "b"}, {"a": u(89), "b": u(70, session=99)}), set())
        self.assertEqual(sel.spared({"a", "b"}, {"a": u(90), "b": None}), set())


if __name__ == "__main__":
    unittest.main()
