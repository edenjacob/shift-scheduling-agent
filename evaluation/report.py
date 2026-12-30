"""Blind manual review and the final comparison, after evaluation.run has finished.

    python -m evaluation.report review    write review.html, the 68 answers without model names
    python -m evaluation.report summary   read reviews.json and write summary.json and summary.md
"""

import argparse
import json
import math
import random
from pathlib import Path
from statistics import mean, median
from typing import Any

from evaluation.is_correct import EvaluationResult, record_review
from evaluation.run import (
    RESULTS,
    Record,
    answer_path,
    load_cases,
    read_json,
    write_json,
)

Z_95 = 1.959963984540054
CATEGORIES = {"regular": "רגילות", "edge": "מקרי קצה", "no_answer": "הבהרה או בלי תשובה"}
# Fixed in the project report before the experiment
WEIGHTS = {"reliability": 0.8, "time": 0.1, "quota": 0.1}
TIME_LIMITS = (15, 30, 45, 60)  # median seconds for 5, 4, 3 and 2 points
REQUEST_LIMITS = (3, 4, 5, 6)  # average requests for 5, 4, 3 and 2 points


class NotReady(Exception):
    """Something has to be finished before this step."""


def wilson(successes: int, runs: int) -> tuple[float, float]:
    """95% Wilson interval of a success rate."""
    rate, z2 = successes / runs, Z_95 ** 2
    centre = (rate + z2 / (2 * runs)) / (1 + z2 / runs)
    half = Z_95 / (1 + z2 / runs) * math.sqrt(rate * (1 - rate) / runs + z2 / (4 * runs ** 2))
    return max(0.0, centre - half), min(1.0, centre + half)


def points(value: float, limits: tuple[int, ...]) -> int:
    """5 points up to the first limit, one less for each limit that was passed."""
    return 5 - sum(value > limit for limit in limits)


def load_answers(folder: Path, cases: list[Record]) -> dict[str, dict[str, Record]]:
    """Return model -> question -> saved answer. Every answer has to exist."""
    if not (folder / "experiment.json").exists():
        raise NotReady("The experiment has not started. Run: python -m evaluation.run")
    models = read_json(folder / "experiment.json")["models"]
    paths = {(m, c["id"]): answer_path(folder, m, c["id"]) for m in models for c in cases}
    missing = sum(not path.exists() for path in paths.values())
    if missing:
        raise NotReady(f"{missing} answers are missing. Run: python -m evaluation.run")
    return {m: {c["id"]: read_json(paths[m, c["id"]]) for c in cases} for m in models}


# Blind review


def _evidence(step: Record) -> str:
    result = step["result"]
    if step["tool"] == "solve_schedule":  # 84 rows that the code has already checked
        result = {key: value for key, value in result.items() if key != "schedule"}
    return f"{step['tool']} {step['arguments']}\n{json.dumps(result, ensure_ascii=False)}"


def write_review(folder: Path, cases: list[Record], shuffle: Any = None) -> Path:
    """Write the page in random order. Names and scores are only in review_key.json."""
    answers = load_answers(folder, cases)
    key_path = folder / "review_key.json"
    if key_path.exists():  # keep the order, so earlier verdicts still fit
        key = read_json(key_path)
    else:
        pairs = [[model, c["id"]] for model in answers for c in cases]
        (shuffle or random.SystemRandom().shuffle)(pairs)
        key = {f"R{n:02}": pair for n, pair in enumerate(pairs, start=1)}
        write_json(key_path, key)
    expected = {c["id"]: c["expected"] for c in cases}
    items = [{
        "id": review_id,
        "answer": expected[case_id]["answer"],
        "facts": json.dumps(expected[case_id], ensure_ascii=False, indent=1),
        "turns": [{"question": t["question"], "text": t["model_text"] or "(לא התקבלה תשובה)",
                   "evidence": "\n\n".join(_evidence(s) for s in t["steps"] if not s["automatic"])
                               or "לא הופעל אף כלי"}
                  for t in answers[model][case_id]["turns"]],
    } for review_id, (model, case_id) in key.items()]
    template = Path(__file__).with_name("review_page.html").read_text(encoding="utf-8")
    # "<" is escaped, so an answer cannot close the script element
    data = json.dumps(items, ensure_ascii=False).replace("<", "\\u003c")
    path = folder / "review.html"
    path.write_text(template.replace("__ITEMS__", data), encoding="utf-8")
    return path


def load_reviews(folder: Path) -> dict[tuple[str, str], Record]:
    """Return (model, question) -> manual verdict. Every answer has to have one."""
    key_path, path = folder / "review_key.json", folder / "reviews.json"
    if not key_path.exists() or not path.exists():
        raise NotReady("Finish review.html and put reviews.json in " + str(folder))
    key, rows = read_json(key_path), {row["id"]: row for row in read_json(path)}
    incomplete = [i for i in key if not (
        type(rows.get(i, {}).get("correct")) is bool
        and rows[i].get("reason", "").strip() and rows[i].get("reviewer", "").strip())]
    if incomplete:
        raise NotReady(f"{len(incomplete)} answers have no verdict, reason or reviewer: "
                       + ", ".join(incomplete[:10]))
    return {tuple(pair): rows[i] for i, pair in key.items()}


# Summary


def _rate(verdicts: list[bool]) -> Record:
    low, high = wilson(sum(verdicts), len(verdicts))
    return {"successes": sum(verdicts), "runs": len(verdicts), "wilson_95": [low, high]}


def _score(verdicts: dict[str, bool], groups: dict[str, str], answers: dict[str, Record]) -> Record:
    seconds = median(a["seconds"] for a in answers.values())
    requests = mean(a["requests"] for a in answers.values())
    total = _rate(list(verdicts.values()))
    marks = {"reliability": 5 * total["successes"] / total["runs"],
             "time": points(seconds, TIME_LIMITS), "quota": points(requests, REQUEST_LIMITS)}
    return {
        **total,
        "categories": {name: _rate([v for i, v in verdicts.items() if groups[i] == name])
                       for name in CATEGORIES},
        "median_seconds": seconds, "requests_per_question": requests, "marks": marks,
        "weighted": sum(WEIGHTS[name] * mark for name, mark in marks.items()),
    }


def choose(scores: dict[str, Record]) -> Record:
    """The rule of the project report: the success rate decides only without an overlap."""
    (a, first), (b, second) = scores.items()
    overlap = (first["wilson_95"][0] <= second["wilson_95"][1]
               and second["wilson_95"][0] <= first["wilson_95"][1])

    def rank(score: Record) -> tuple[float, ...]:
        if not overlap:
            return (score["successes"],)
        marks = score["marks"]
        return (WEIGHTS["time"] * marks["time"] + WEIGHTS["quota"] * marks["quota"],
                score["weighted"])

    ranks = rank(first), rank(second)
    return {"overlap": overlap,
            "model": None if ranks[0] == ranks[1] else a if ranks[0] > ranks[1] else b}


def summarize(folder: Path, cases: list[Record], mapping: dict[str, str]) -> Record:
    answers, reviews = load_answers(folder, cases), load_reviews(folder)
    groups = {c["id"]: mapping[c["category"]] for c in cases}
    models, audit = {}, {}
    for model, saved in answers.items():
        final, manual = {}, {}
        disagreements, failures = [], []
        for case_id, answer in saved.items():
            automatic, verdict = answer["automatic"], reviews[model, case_id]
            result = EvaluationResult(case_id, automatic["status"],
                                      tuple(automatic["structural_errors"]),
                                      automatic["text_reason"])
            record = (record_review(result, verdict["correct"], verdict["reason"],
                                    verdict["reviewer"])
                      if automatic["status"] == "review" else record_review(result))
            final[case_id], manual[case_id] = bool(record.final_correct), verdict["correct"]
            detail = {"case_id": case_id, "automatic_status": automatic["status"],
                      "automatic_reason": "; ".join(automatic["structural_errors"])
                                          or automatic["text_reason"],
                      "manual_correct": verdict["correct"], "manual_reason": verdict["reason"],
                      "reviewer": verdict["reviewer"]}
            if automatic["status"] != "review" and final[case_id] != manual[case_id]:
                disagreements.append(detail)
            if not final[case_id]:
                failures.append(detail)
        statuses = [a["automatic"]["status"] for a in saved.values()]
        models[model] = {
            **_score(final, groups, saved),
            "automatic": {s: statuses.count(s) for s in ("pass", "fail", "review")},
            "total_requests": sum(a["requests"] for a in saved.values()),
            "provider_failures": sum(len(a["provider_failures"]) for a in saved.values()),
            "answers_replaced_by_the_app": sum(t["replaced"] for a in saved.values()
                                               for t in a["turns"]),
            "disagreements": disagreements, "failures": failures,
        }
        audit[model] = _score(manual, groups, saved)
    official, counterfactual = choose(models), choose(audit)
    return {"models": models, "choice": official,
            "manual_only": {"models": audit, "choice": counterfactual,
                            "choice_would_change": official["model"] != counterfactual["model"]}}


def _cell(rate: Record) -> str:
    return f"{rate['successes']}/{rate['runs']}"


def _interval(rate: Record) -> str:
    return "[{:.2f}, {:.2f}]".format(*rate["wilson_95"])


def as_markdown(summary: Record) -> str:
    """The tables of the project report, in Hebrew."""
    models, choice = summary["models"], summary["choice"]
    lines = ["# תוצאות ההשוואה", "",
             "| מודל | סה״כ | וילסון 95% | " + " | ".join(CATEGORIES.values()) + " |",
             "|---" * (3 + len(CATEGORIES)) + "|"]
    lines += [f"| {name} | {_cell(m)} | {_interval(m)} | "
              + " | ".join(_cell(m["categories"][c]) for c in CATEGORIES) + " |"
              for name, m in models.items()]
    lines += ["", "| מודל | אמינות (80%) | זמן תגובה (10%) | מכסה (10%) | ציון משוקלל |",
              "|---" * 5 + "|"]
    lines += [f"| {name} | {m['marks']['reliability']:.2f} | {m['marks']['time']} "
              f"(חציון {m['median_seconds']:.1f} שניות) | {m['marks']['quota']} "
              f"(ממוצע {m['requests_per_question']:.2f} בקשות) | {m['weighted']:.2f} |"
              for name, m in models.items()]
    chosen = choice["model"] or "שוויון, צריך להחליט יחד"
    lines += ["", "רווחי וילסון חופפים. אי אפשר לקבוע במדגם הזה שמודל אחד טוב יותר, "
                  f"והבחירה היא לפי זמן התגובה והמכסה, ובשוויון לפי הציון המשוקלל: "
                  f"{chosen}." if choice["overlap"] else
              f"רווחי וילסון לא חופפים. המודל שהצליח יותר: {chosen}.", "", "## בדיקה ידנית", ""]
    for name, m in models.items():
        a = m["automatic"]
        lines.append(f"- {name}: ציון הקוד {a['pass']} עברו, {a['fail']} נכשלו, {a['review']} "
                     f"הוכרעו ידנית. אי-התאמות: {len(m['disagreements'])}. סה״כ "
                     f"{m['total_requests']} בקשות, {m['provider_failures']} תקלות ספק.")
    manual = summary["manual_only"]
    lines += [f"- לפי הבדיקה הידנית בלבד: {name} {_cell(m)} {_interval(m)}."
              for name, m in manual["models"].items()]
    lines.append("- לפי הבדיקה הידנית בלבד, בחירת המודל "
                 + ("הייתה משתנה." if manual["choice_would_change"] else "לא הייתה משתנה."))
    for name, m in models.items():
        lines += ["", f"## כשלים: {name}", ""]
        lines += [f"- {f['case_id']}: {f['automatic_reason']}. {f['manual_reason']}"
                  for f in m["failures"]] or ["אין."]
    return "\n".join(lines) + "\n"


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("review", "summary"))
    options = parser.parse_args(arguments)
    cases = load_cases()
    try:
        if options.step == "review":
            print(f"Open in a browser: {write_review(RESULTS, cases)}")
            return 0
        mapping = read_json(Path(__file__).with_name("questions.json"))["report_category_mapping"]
        summary = summarize(RESULTS, cases, mapping)
    except NotReady as problem:
        print(f"NOT READY: {problem}")
        return 1
    write_json(RESULTS / "summary.json", summary)
    (RESULTS / "summary.md").write_text(as_markdown(summary), encoding="utf-8")
    print(f"Saved: {RESULTS / 'summary.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
