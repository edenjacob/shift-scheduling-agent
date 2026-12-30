"""Offline checks for the runner and the report. No test calls a real model."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2 as httpx
import pytest
from conftest import FakeModel, say, use
from openai import APIStatusError, APITimeoutError, BadRequestError, RateLimitError

from agent.config import Config
from agent.plant import Assignment, load_plant
from agent.solver import solve
from evaluation import report
from evaluation import run as runner

CASES = {c["id"]: c for c in runner.load_cases()}
CONFIG = Config("https://provider.test/v1", "secret-key", ("vendor/big", "vendor/small"))
WEEK = {"week_start": "2027-01-03"}
DANA_OFF = ("update_availability", {"employee": "E06", "date": "2027-01-05", "shift": "all",
                                    "available": False})


@pytest.fixture(scope="module")
def baseline() -> list[Assignment]:
    return solve(load_plant(), runner.FIRST_WEEK).schedule


class Clock:
    """Time that passes only when someone waits."""

    def __init__(self) -> None:
        self.now, self.waits = 0.0, []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds


def provider(*replies: Any) -> tuple[runner.Provider, Clock]:
    clock = Clock()
    return runner.Provider(FakeModel(*replies), clock.sleep, clock), clock


def refused(code: int) -> APIStatusError:
    kind = {400: BadRequestError, 429: RateLimitError}.get(code, APIStatusError)
    response = httpx.Response(code, request=httpx.Request("POST", "https://provider.test"))
    return kind("secret-key", response=response, body=None)


def timeout() -> APITimeoutError:
    return APITimeoutError(httpx.Request("POST", "https://provider.test"))


def run(qid: str, baseline: list[Assignment], *replies: Any) -> dict[str, Any]:
    source, clock = provider(*replies)
    return runner.run_case(CASES[qid], "m", source, baseline, clock)


def test_the_correct_sequence_passes_after_an_approval(baseline: list[Assignment]) -> None:
    record = run("Q08", baseline, use(DANA_OFF), use(("solve_schedule", WEEK)),
                 use(("validate_schedule", {"schedule_id": "S2"})),
                 say("דנה פרץ לא זמינה ביום שלישי 5.1. הסידור עודכן ותקין."))
    assert record["automatic"]["structural_errors"] == []
    assert record["automatic"]["status"] != "fail"
    assert record["requests"] == 4
    assert len(record["turns"][0]["approvals"][0]["approved"]) == 3
    json.dumps(record)  # everything can be saved


def test_a_change_nobody_asked_for_is_not_approved(baseline: list[Assignment]) -> None:
    other = ("update_availability", {**DANA_OFF[1], "employee": "E14"})
    record = run("Q08", baseline, use(DANA_OFF, other), say("עודכן"))
    event = record["turns"][0]["approvals"][0]
    assert {change[0] for change in event["requested"]} == {"E06", "E14"}
    assert {change[0] for change in event["approved"]} == {"E06"}
    assert record["automatic"]["status"] == "fail"


def test_the_manager_rejects_when_the_question_says_so(baseline: list[Assignment]) -> None:
    change = (DANA_OFF[0], {**DANA_OFF[1], "shift": "evening"})
    record = run("Q14", baseline, use(change), say("לא שיניתי דבר."))
    assert record["turns"][0]["approvals"][0]["approved"] == []
    assert record["automatic"]["structural_errors"] == []


def test_both_messages_of_a_conversation_are_scored(baseline: list[Assignment]) -> None:
    change = ("update_availability", {"employee": "E07", "date": "2027-01-07",
                                      "shift": "evening", "available": False})
    record = run("Q34", baseline, use(("solve_schedule", WEEK)),
                 use(("validate_schedule", {"schedule_id": "S1"})), say("הסידור מוכן ותקין."),
                 use(change), use(("solve_schedule", WEEK)),
                 use(("validate_schedule", {"schedule_id": "S2"})), say("הסידור עודכן ותקין."))
    assert record["automatic"]["structural_errors"] == []
    assert (len(record["turns"]), record["requests"]) == (2, 7)


@pytest.mark.parametrize("arguments", ["{not json", "[1]", "null"])
def test_broken_arguments_are_a_failure_of_the_model(
    arguments: str, baseline: list[Assignment]
) -> None:
    bad = SimpleNamespace(content=None, tool_calls=[SimpleNamespace(
        id="1", function=SimpleNamespace(name="solve_schedule", arguments=arguments))])
    record = run("Q01", baseline, bad, say("הסידור מוכן."))
    assert record["automatic"]["status"] == "fail"
    assert record["turns"][0]["steps"][0]["arguments"] == arguments  # the log is kept as it was


def test_provider_failures_are_retried_and_not_timed(baseline: list[Assignment]) -> None:
    record = run("Q26", baseline, refused(429), refused(503), timeout(), say("לאיזה שבוע לבנות?"))
    assert record["automatic"]["status"] == "pass"
    assert [f["http_status"] for f in record["provider_failures"]] == [429, 503, None]
    assert (record["seconds"], record["requests"]) == (0, 1)
    assert "secret-key" not in json.dumps(record)


def test_requests_keep_the_pace(baseline: list[Assignment]) -> None:
    source, clock = provider(use(("get_availability", WEEK)), say("לא יודע"))
    runner.run_case(CASES["Q28"], "m", source, baseline, clock)
    assert clock.waits == [runner.SECONDS_BETWEEN_REQUESTS]


def test_a_provider_that_stays_down_is_not_an_answer(baseline: list[Assignment]) -> None:
    with pytest.raises(runner.Unfinished):
        run("Q26", baseline, timeout())


def test_wrong_settings_stop_the_run_without_showing_the_key(baseline: list[Assignment]) -> None:
    for code in (400, 401, 404):
        with pytest.raises(runner.StopRun) as error:
            run("Q26", baseline, refused(code))
        assert "secret-key" not in str(error.value)


def test_a_request_refused_because_of_the_model_is_its_failure(baseline: list[Assignment]) -> None:
    record = run("Q01", baseline, use(("solve_schedule", WEEK)), refused(400))
    assert record["automatic"]["status"] == "fail"


def test_a_slow_computer_is_not_an_answer(
    baseline: list[Assignment], monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow(*_: Any) -> None:
        raise RuntimeError("The solver stopped without a proven answer: Not Solved")

    monkeypatch.setattr("agent.tools.solve", slow)
    with pytest.raises(runner.Unfinished):
        run("Q01", baseline, use(("solve_schedule", WEEK)), say("לא הצלחתי"))


# The whole experiment


def start(folder: Path, cases: list[dict[str, Any]], *replies: Any) -> tuple[int, list[str], Any]:
    source, _ = provider(*replies)
    printed: list[str] = []
    return runner.run_all(folder, CONFIG, source, cases, printed.append), printed, source._client


def test_a_stopped_run_continues_without_asking_again(tmp_path: Path) -> None:
    cases = [CASES["Q26"], CASES["Q27"]]
    with pytest.raises(KeyboardInterrupt):
        start(tmp_path, cases, say("ראשונה"), StopNow(), say("לא"))
    first = runner.answer_path(tmp_path, "vendor/big", "Q26")
    saved = first.read_text(encoding="utf-8")

    missing, printed, model = start(tmp_path, cases, say("אחרי ההמשך"))
    assert missing == 0
    assert len(model.sent) == 3
    assert first.read_text(encoding="utf-8") == saved
    assert "ראשונה" in saved
    assert not any(word in line for line in printed for word in ("pass", "fail", "review", "vendor"))


class StopNow:
    """A reply that acts like Ctrl+C."""

    @property
    def tool_calls(self) -> None:
        raise KeyboardInterrupt


def test_a_failed_attempt_is_logged_and_runs_again(tmp_path: Path) -> None:
    missing, _, _ = start(tmp_path, [CASES["Q26"]], timeout())
    assert missing == 2
    assert len((tmp_path / "unfinished.jsonl").read_text().splitlines()) == 2
    assert start(tmp_path, [CASES["Q26"]], say("לאיזה שבוע?"))[0] == 0


def test_the_run_stops_when_the_provider_is_down(tmp_path: Path) -> None:
    start(tmp_path, [CASES["Q26"], CASES["Q27"]], timeout())
    lines = (tmp_path / "unfinished.jsonl").read_text().splitlines()
    assert len(lines) == runner.MAX_UNFINISHED_IN_A_ROW


def test_changed_code_cannot_continue_the_same_experiment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(tmp_path, [], say(""))
    monkeypatch.setattr(runner, "fingerprint", lambda: "other")
    with pytest.raises(runner.StopRun, match="fingerprint"):
        start(tmp_path, [], say(""))


def test_fingerprint_ignores_windows_line_endings(tmp_path: Path) -> None:
    (tmp_path / "agent").mkdir()
    file = tmp_path / "agent" / "a.py"
    file.write_bytes(b"a\nb\n")
    unix = runner.fingerprint(tmp_path)
    file.write_bytes(b"a\r\nb\r\n")
    assert runner.fingerprint(tmp_path) == unix
    file.write_bytes(b"a\nc\n")
    assert runner.fingerprint(tmp_path) != unix


# Review and summary


@pytest.mark.parametrize("successes, runs, low, high", [
    (10, 10, 0.722, 1.0), (0, 10, 0.0, 0.278), (17, 34, 0.341, 0.659),
])
def test_wilson(successes: int, runs: int, low: float, high: float) -> None:
    assert report.wilson(successes, runs) == pytest.approx((low, high), abs=0.001)


def test_points_follow_the_table_of_the_report() -> None:
    assert [report.points(s, report.TIME_LIMITS) for s in (15, 15.1, 45, 60, 61)] == [5, 4, 3, 2, 1]
    assert [report.points(r, report.REQUEST_LIMITS) for r in (3, 4, 5, 6, 6.1)] == [5, 4, 3, 2, 1]


def saved_experiment(folder: Path, status: Any) -> list[dict[str, Any]]:
    """Synthetic records, only to check the arithmetic."""
    cases = list(CASES.values())
    runner.write_json(folder / "experiment.json", {"models": list(CONFIG.models)})
    for model in CONFIG.models:
        for case in cases:
            runner.write_json(runner.answer_path(folder, model, case["id"]), {
                "seconds": 10 if model == "vendor/big" else 20, "requests": 3,
                "provider_failures": [], "automatic": {
                    "status": status(model, case["id"]), "structural_errors": [],
                    "text_reason": "r"},
                "turns": [{"question": case["question"], "model_text": "</script><b>x",
                           "replaced": False, "steps": []}]})
    return cases


def review(folder: Path, verdict: Any) -> None:
    key = runner.read_json(folder / "review_key.json")
    runner.write_json(folder / "reviews.json", [
        {"id": i, "correct": verdict(*pair), "reason": "r", "reviewer": "t"}
        for i, pair in key.items()])


MAPPING = {"regular": "regular", "edge": "edge", "infeasible": "edge",
           "clarification": "no_answer", "no_answer": "no_answer"}


def test_the_review_page_is_blind_and_keeps_its_order(tmp_path: Path) -> None:
    cases = saved_experiment(tmp_path, lambda m, q: "fail")
    page = report.write_review(tmp_path, cases).read_text(encoding="utf-8")
    assert "vendor" not in page
    assert '"fail"' not in page
    assert "</script><b>" not in page
    key = runner.read_json(tmp_path / "review_key.json")
    assert len({tuple(pair) for pair in key.values()}) == 68
    assert list(key.values()) != sorted(key.values())
    report.write_review(tmp_path, cases)
    assert runner.read_json(tmp_path / "review_key.json") == key


def test_a_manual_verdict_decides_only_a_review(tmp_path: Path) -> None:
    # big: Q01 fails by the code. small: every answer needs a review, and only Q01 is accepted
    cases = saved_experiment(tmp_path, lambda m, q: "review" if m == "vendor/small" else
                             "fail" if q == "Q01" else "pass")
    report.write_review(tmp_path, cases)
    review(tmp_path, lambda model, q: q == "Q01")
    summary = report.summarize(tmp_path, cases, MAPPING)
    big, small = (summary["models"][m] for m in CONFIG.models)
    assert (big["successes"], small["successes"]) == (33, 1)
    assert len(big["disagreements"]) == 34
    assert small["disagreements"] == []
    assert [c["runs"] for c in big["categories"].values()] == [13, 15, 6]
    assert summary["choice"] == {"overlap": False, "model": "vendor/big"}
    assert big["weighted"] == pytest.approx(0.8 * 5 * 33 / 34 + 0.1 * 5 + 0.1 * 5)
    assert summary["manual_only"]["choice_would_change"] is False  # 1/34 each, big is faster
    assert "33/34" in report.as_markdown(summary)


def test_the_audit_shows_when_the_choice_would_change(tmp_path: Path) -> None:
    cases = saved_experiment(tmp_path, lambda m, q: "pass")
    report.write_review(tmp_path, cases)
    review(tmp_path, lambda model, q: model == "vendor/small")
    summary = report.summarize(tmp_path, cases, MAPPING)
    assert summary["choice"] == {"overlap": True, "model": "vendor/big"}
    assert summary["manual_only"]["choice"] == {"overlap": False, "model": "vendor/small"}
    assert summary["manual_only"]["choice_would_change"] is True


def test_an_overlap_is_decided_by_the_other_criteria(tmp_path: Path) -> None:
    cases = saved_experiment(tmp_path, lambda m, q: "fail" if (m, q) == ("vendor/big", "Q01")
                             else "pass")
    report.write_review(tmp_path, cases)
    review(tmp_path, lambda model, q: True)
    choice = report.summarize(tmp_path, cases, MAPPING)["choice"]
    assert choice == {"overlap": True, "model": "vendor/big"}  # one success less, but faster


def test_no_summary_before_everything_is_done(tmp_path: Path) -> None:
    cases = saved_experiment(tmp_path, lambda m, q: "pass")
    with pytest.raises(report.NotReady):
        report.summarize(tmp_path, cases, MAPPING)
    report.write_review(tmp_path, cases)
    review(tmp_path, lambda model, q: None if q == "Q05" else True)
    with pytest.raises(report.NotReady, match="2 answers"):
        report.summarize(tmp_path, cases, MAPPING)
    runner.answer_path(tmp_path, "vendor/big", "Q01").unlink()
    with pytest.raises(report.NotReady, match="1 answers"):
        report.write_review(tmp_path, cases)
