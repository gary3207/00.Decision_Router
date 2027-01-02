"""Which model and effort does a job: the user's A/B test, then the AA index, then cost. Pure code, no network.

A pair (provider/model, effort) must pass two gates in turn; the scores are never blended, so a weakness in one
category cannot hide in an average:
  1. A/B: on questions of the same category up to the job's difficulty, at most EXTRA_WRONG more wrong answers
     per run on average than the best allowed pair. An answer that is right but badly formatted counts as right.
  2. AA index: at least PASS_SHARE of the best allowed pair's index, by what the job needs (difficulty + importance).
The cheapest pair left wins; the fastest when the user asked for speed.
"""
from __future__ import annotations

import re

from . import router

EFFORTS = router.TABLE_EFFORTS
CATEGORIES = {"coding": "코딩", "reasoning": "추론", "summary": "요약", "classification": "분류"}
# Share of the best index needed for 1..6. The lines sit in the gaps between today's model scores: a line right under
# one model's score would flip many picks when AA moves that score by a point.
PASS_SHARE = (0.15, 0.30, 0.45, 0.59, 0.725, 0.90)
EXTRA_WRONG = 1
BALANCE_GAP = 20  # %p of weekly quota: a provider this far behind the fullest one is spared when another passes too


# ── the A/B repository's pages ────────────────────────────────────────────────

def _cells(line: str) -> list:
    for a, b in (("\u2060", ""), ("\u2011", "-"), ("\u00a0", " "), ("**", ""), ("<br>", " ")):
        line = line.replace(a, b)
    line = re.sub(r"<sup>.*?</sup>", "", line)
    line = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", line)
    return [" ".join(c.split()) for c in line.strip().strip("|").split("|")]


def _seconds(text: str) -> float:
    return sum(float(n) * {"시간": 3600, "분": 60, "초": 1}[u]
               for n, u in re.findall(r"(\d+(?:\.\d+)?)\s*(시간|분|초)", text))


def _tables(page: str) -> dict:
    """{'### ' heading: {구성: {column: cell}}} of the overall ranking; the open-weight one before it repeats the headings."""
    section = re.search(r"(?ms)^## 전체 순위(.*?)(?=^## |\Z)", page)
    out = {}
    for heading, body in re.findall(r"(?ms)^### ([^\n]+)\n(.*?)(?=^### |\Z)", section[1] if section else ""):
        head, *rows = [_cells(line) for line in body.splitlines() if line.startswith("|")] or [[]]
        out[heading] = {r.get("구성"): r for r in (dict(zip(head, row)) for row in rows[1:])}
    return out


def _levels(row: dict, runs: int) -> list:
    """[(right, right but badly formatted, asked) for L1..L6]: answers over all runs, from averages like '9.3 (+0.7)'."""
    out = {}
    for column, cell in row.items():
        if level := re.fullmatch(r"L(\d+) .* (\d+)", column):
            right, extra = re.fullmatch(r"([\d.]+)(?: \(\+([\d.]+)\))?", cell).groups(default=0)
            out[int(level[1])] = round(float(right) * runs), round(float(extra) * runs), int(level[2])
    if sorted(out) != [1, 2, 3, 4, 5, 6]:
        raise ValueError(f"A/B: levels {sorted(out)}")
    return [out[i] for i in sorted(out)]


def parse_ab(pages: dict) -> list:
    """{category: page} -> [{name, effort, levels: {category: [[right, asked] for L1..L6]}, secs: {category: seconds}}],
    all per run on average. Rows are joined by name and checked against the run totals: a changed layout raises instead
    of giving a model wrong scores."""
    found = {}
    try:
        for category in CATEGORIES:
            tables = _tables(pages[category])
            for full, row in tables["점수"].items():
                effort = row["추론 강도"]
                passed = [int(cell) for column, cell in row.items() if re.fullmatch(r"\d+회", column)]
                n = len(passed)
                levels = _levels(tables["난이도별 평균 통과"][full], n)
                right, extra, _ = map(sum, zip(*levels))
                if not n or (right, extra) != (sum(passed), int(row["형식만 틀림"])):
                    raise ValueError(f"A/B: {full} {category} does not add up")
                item = found.setdefault((full.removesuffix(f" ({effort})"), effort), {"levels": {}, "secs": {}})
                item["levels"][category] = [[(ok + extra) / n, asked] for ok, extra, asked in levels]
                item["secs"][category] = _seconds(tables["소요시간과 속도"][full][f"{n}회 합계"]) / n
    except (KeyError, AttributeError) as exc:  # a table, column or row is gone, or a cell reads differently
        raise ValueError(f"A/B: page layout changed: {exc!r}") from exc
    if not found or any(len(item["secs"]) != len(CATEGORIES) for item in found.values()):
        raise ValueError("A/B: no models, or not the same ones in every category")
    return [{"name": name, "effort": effort, **item} for (name, effort), item in found.items()]


# ── gates ─────────────────────────────────────────────────────────────────────

def _index(row: dict, category: str):
    field = "engineering" if category == "coding" else "intelligence"
    return (row.get("evaluations") or {}).get(f"artificial_analysis_{field}_index")


def _ab_stats(t: dict, category: str, difficulty: int) -> tuple:
    """(wrong, secs) of an A/B row up to ``difficulty``; secs is per question over all levels."""
    levels = t["levels"][category]
    return sum(n - ok for ok, n in levels[:difficulty]), t["secs"][category] / max(1, sum(n for _, n in levels))


def facts(cands: list, aa: dict, ab: list, category: str, difficulty: int) -> dict:
    """{(provider/model, effort): {index, cost, secs, wrong}}; wrong is None when the A/B test did not measure it.
    Pairs without an AA index or cost cannot be judged and are left out."""
    out = {}
    for c in cands:
        tested = {r["effort"]: r for r in router.ab_rows(c["model"], ab)} if category in CATEGORIES else {}
        for effort in EFFORTS:
            row = aa.get(router.aa_slug(c["model"], effort)) or {}
            index = _index(row, category)
            cost = ((row.get("artificial_analysis_intelligence_index_cost") or {}).get("cost_per_task") or {}).get("total_cost")
            if index is None or cost is None:
                continue
            t = tested.get(effort)
            if t:
                wrong, secs = _ab_stats(t, category, difficulty)
            else:
                p, wrong = row.get("performance_v3") or {}, None
                speed = p.get("mean_output_tokens_per_second")
                secs = (p.get("mean_time_to_first_answer_token_seconds") or 0) + 500 / speed if speed else float("inf")
            out[router.key(c), effort] = {"index": index, "cost": cost, "secs": secs, "wrong": wrong}
    return out


def local_fact(model, aa, ab, name, category, difficulty):
    """The local model's fact, same keys as a facts() value; None when AA has no base (max) row or index for it.
    Cost is 0; wrong/secs come from its A/B row (first match) only in a measured category, else None/inf
    (AA's speed is a cloud host's, not this machine's)."""
    row = aa.get(router.aa_slug(model, "max")) or {}
    index = _index(row, category)
    if index is None:
        return None
    wrong, secs = None, float("inf")
    if category in CATEGORIES:
        rows = router.ab_rows(model, ab, name)
        if rows:
            wrong, secs = _ab_stats(rows[0], category, difficulty)
    return {"index": index, "cost": 0, "secs": secs, "wrong": wrong}


def need(difficulty: int, importance: int) -> int:
    """1..6. Work that is easy but does harm when wrong still needs 4."""
    return min(len(PASS_SHARE), max(4 if importance == 2 else 1, difficulty + importance - 1))


def choose(table: dict, level: int, usable=None, fast: bool = False) -> list:
    """Passing pairs, best first (never empty for a non-empty pool). ``usable`` limits the pool (quota, a named model or
    effort) without lowering the bar, which always comes from the whole table."""
    pool = [p for p in table if usable is None or usable(p)]
    if not pool:
        return []
    bar = PASS_SHARE[level - 1] * max(f["index"] for f in table.values())
    best = min((f["wrong"] for f in table.values() if f["wrong"] is not None), default=0)
    strong = [p for p in pool if table[p]["index"] >= bar]
    passing = [p for p in strong  # rounded: averages of three runs are not exact floats
               if table[p]["wrong"] is not None and round(table[p]["wrong"] - best, 1) <= EXTRA_WRONG] \
        or [p for p in strong if table[p]["wrong"] is None] \
        or [max(pool, key=lambda p: table[p]["index"])]
    order = ("secs", "cost") if fast else ("cost", "secs")
    return sorted(passing, key=lambda p: [table[p][k] for k in order])


def _weekly_left(usage):
    left = [100 - w["used_percent"] for w in (usage or {}).get("windows", [])
            if w.get("used_percent") is not None and "week" in str(w.get("label")).lower()]
    return min(left) if left else None


def spared(providers, usage: dict) -> set:
    """Providers whose weekly quota is BALANCE_GAP or more behind the fullest one."""
    left = {p: v for p in providers if (v := _weekly_left(usage.get(p))) is not None}
    return {p for p, v in left.items() if max(left.values()) - v >= BALANCE_GAP}


def balance(ranked, providers, usage: dict) -> list:
    """Ranked pairs without those whose provider is spared, order kept; ranked itself when nothing would be left."""
    behind = spared(providers, usage)
    return [p for p in ranked if p[0].split("/", 1)[0] not in behind] or ranked
