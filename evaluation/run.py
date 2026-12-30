"""Run the frozen questions on two models and save every answer.

    python -m evaluation.run --check   one short request to each model
    python -m evaluation.run           run what is still missing, safe to stop and start again

Scores are saved but not printed, so the manual review can stay blind.
"""

import argparse
import hashlib
import json
import logging
import re
import sys
import time
from collections.abc import Callable
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any

from dotenv import load_dotenv
from openai import APIConnectionError, APIError

from agent.config import Config, load_config
from agent.loop import Agent, Step, Turn, make_client
from agent.plant import Assignment, load_plant
from agent.solver import solve
from agent.tools import Toolbox
from evaluation.is_correct import (
    ApprovalEvent,
    EvaluationResult,
    combine_results,
    evaluate,
    snapshot,
    turn_cases,
)

ROOT = Path(__file__).parent.parent
RESULTS = Path(__file__).parent / "results" / "official"
FIRST_WEEK = "2027-01-03"
SECONDS_BETWEEN_REQUESTS = 2.0  # 30 a minute, the provider allows 40
RETRY_WAITS = (5, 20, 60, 60)
BAD_REQUEST = (400, 422)
TEMPORARY = (408, 409, 429)
MAX_UNFINISHED_IN_A_ROW = 3
# A change in any of these would mix two different experiments
FROZEN = ("agent/*.py", "data/*.csv", "evaluation/questions.json", "evaluation/is_correct.py",
          "evaluation/answer_rules.py", "evaluation/fact_checks.py")

log = logging.getLogger("evaluation")
Record = dict[str, Any]


class StopRun(Exception):
    """Nothing can continue: a wrong key, a wrong model name or a changed experiment."""


class Unfinished(Exception):
    """The provider or this computer failed. This is not an answer of the model."""


class Provider:
    """Passes requests on to the real client, keeps the pace and separates failures.

    A provider failure is retried and never counted as a mistake of the model.
    """

    def __init__(self, client: Any, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self._client, self._sleep, self._clock = client, sleep, clock
        self._last: float | None = None
        self.start_case()

    def start_case(self) -> None:
        self.waited = 0.0  # pacing, failed requests and the waits after them
        self.requests: list[Record] = []
        self.failures: list[Record] = []

    def _wait(self, seconds: float) -> None:
        if seconds > 0:
            self._sleep(seconds)
            self.waited += seconds

    def _create(self, **request: Any) -> Any:
        for wait in (*RETRY_WAITS, None):
            if self._last is not None:
                self._wait(SECONDS_BETWEEN_REQUESTS - (self._clock() - self._last))
            started = self._last = self._clock()
            try:
                response = self._client.chat.completions.create(**request)
            except APIError as error:
                seconds = self._clock() - started
                status = getattr(error, "status_code", None)
                # Only the type and the code: the text of an error may contain part of the key
                self.failures.append({"error": type(error).__name__, "http_status": status,
                                      "seconds": round(seconds, 2)})
                if status in BAD_REQUEST and self.requests:
                    raise  # caused by what the model wrote earlier, so it is its result
                if status and 400 <= status < 500 and status not in TEMPORARY:
                    raise StopRun(f"The provider refused the request (HTTP {status}). Check "
                                  "LLM_API_KEY, LLM_BASE_URL and LLM_MODELS in .env") from None
                self.waited += seconds
                if wait is None:
                    raise Unfinished(f"{type(error).__name__}, HTTP {status}") from None
                self._wait(wait)
                continue
            choice = response.choices[0] if response.choices else None
            self.requests.append({
                "seconds": round(self._clock() - started, 2),
                "finish_reason": getattr(choice, "finish_reason", None),
                "tokens": getattr(getattr(response, "usage", None), "total_tokens", None),
            })
            return response
        raise AssertionError("unreachable")


# Running one case


def _pending(box: Toolbox) -> dict[str, frozenset[tuple[str, str, str, bool]]]:
    return {i: frozenset((c.employee_id, c.date, s, c.available) for s in c.shifts)
            for i, c in box.pending.items()}


def _decide(case: Record, agent: Agent, box: Toolbox) -> tuple[ApprovalEvent, Turn]:
    """Play the manager: approve only what the question asked for, if it says to approve."""
    wanted = {(row["employee_id"], row["date"], shift, row["available"])
              for row in case["expected"].get("changes", []) for shift in row["shifts"]}
    pending = _pending(box)
    decisions = {i: case["approval"] == "approve" and changes <= wanted
                 for i, changes in pending.items()}
    event = ApprovalEvent(
        frozenset(box.plant.available),
        frozenset().union(*pending.values()),
        frozenset().union(*(changes for i, changes in pending.items() if decisions[i])),
    )
    return event, agent.decide(decisions)


def _is_object(text: str) -> bool:
    try:
        return isinstance(json.loads(text or "{}"), dict)
    except ValueError:
        return False


def _for_scoring(turn: Turn) -> Turn:
    """Copy of the turn in which arguments that are not a JSON object are empty.

    The tool already refused such a call. The scorer reads the arguments as an object.
    """
    steps = [s if _is_object(s.arguments) else Step(s.tool, "{}", s.result, s.automatic)
             for s in turn.steps]
    return Turn(turn.status, turn.text, steps, turn.requests, turn.replaced, turn.model_text)


def _play(part: Record, agent: Agent, box: Toolbox) -> tuple[Record, EvaluationResult]:
    """Send one message, answer the approval requests and score the result."""
    before = snapshot(box)
    approvals = []
    crash = None
    try:
        turn = agent.send(part["question"])
        while turn.status == "approval":
            event, turn = _decide(part, agent, box)
            approvals.append(event)
    except (StopRun, Unfinished):
        raise
    except Exception as error:  # the app shows an error here, so this is a failed run
        log.exception("The agent failed")
        crash = type(error).__name__
        turn = Turn("error")
    if any("solver stopped" in str(s.result.get("error")) for s in turn.steps):
        raise Unfinished("The solver ran out of time on this computer. Close other programs")
    result = evaluate(part, _for_scoring(turn), before, box, approvals)
    record = {
        "question": part["question"], "status": turn.status, "crash": crash,
        "model_text": turn.model_text, "displayed_text": turn.text, "replaced": turn.replaced,
        "requests": turn.requests,
        "automatic_tool_calls": sum(s.automatic for s in turn.steps),
        "approvals": [{"requested": sorted(e.requested), "approved": sorted(e.approved)}
                      for e in approvals],
        "steps": [{"tool": s.tool, "arguments": s.arguments, "result": s.result,
                   "automatic": s.automatic} for s in turn.steps],
    }
    return record, result


def run_case(case: Record, model: str, provider: Provider, baseline: list[Assignment],
             clock: Callable[[], float] = time.monotonic) -> Record:
    """Run one question in a new conversation, with its own copy of the data."""
    provider.start_case()
    began = datetime.now().astimezone().isoformat(timespec="seconds")
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        box = Toolbox(Path(folder))
        if case["initial_state"] == "week1_schedule":
            box.open_with(FIRST_WEEK, list(baseline))
        agent = Agent(provider, model, box)
        started = clock()
        turns, results = [], []
        parts = turn_cases(case)
        for part in parts:
            turn, result = _play(part, agent, box)
            turns.append(turn)
            results.append(result)
            if turn["crash"]:
                break  # the app would start a new conversation here
        seconds = clock() - started - provider.waited
    score = combine_results(case["id"], results, len(parts))
    return {
        "case_id": case["id"], "category": case["category"], "model": model, "started": began,
        "seconds": round(seconds, 2), "requests": sum(t["requests"] for t in turns),
        "provider_requests": provider.requests, "provider_failures": provider.failures,
        "turns": turns,
        "automatic": {"status": score.automatic_status, "correct": score.automatic_correct,
                      "structural_errors": list(score.structural_errors),
                      "text_reason": score.text_reason},
    }


# The whole experiment


def write_json(path: Path, content: Any) -> None:
    """Write in one step, so stopping in the middle cannot leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(content, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_cases() -> list[Record]:
    return read_json(Path(__file__).with_name("questions.json"))["cases"]


def answer_path(folder: Path, model: str, case_id: str) -> Path:
    return folder / "answers" / re.sub(r"[^\w.-]", "_", model) / f"{case_id}.json"


def fingerprint(root: Path = ROOT) -> str:
    """Hash of everything that affects the answers and the scores."""
    digest = hashlib.sha256()
    for path in sorted(p for pattern in FROZEN for p in root.glob(pattern)):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))  # Windows line endings
    return digest.hexdigest()


def open_experiment(folder: Path, config: Config, cases: list[Record]) -> list[Assignment]:
    """Start the experiment, or make sure that this is still the same one."""
    if len(config.models) != 2 or config.models[0] == config.models[1]:
        raise StopRun("LLM_MODELS in .env must name exactly two different models")
    settings = {"models": list(config.models), "base_url": config.base_url,
                "fingerprint": fingerprint(),
                "versions": {name: version(name) for name in ("openai", "PuLP", "highspy")}}
    path = folder / "experiment.json"
    if path.exists():
        saved = read_json(path)
        changed = [name for name, value in settings.items() if saved[name] != value]
        if changed:
            raise StopRun(f"Changed since the experiment started: {', '.join(changed)}. "
                          f"Restore it, or move {folder} away to start again")
        return [Assignment(*row) for row in saved["baseline"]]
    try:
        baseline = solve(load_plant(), FIRST_WEEK).schedule
    except RuntimeError as error:
        raise StopRun(f"{error}. Close other programs and try again") from None
    for case in cases:
        e = case["expected"]
        if e["kind"] == "schedule_lookup" and set(e["employee_ids"]) != {
            a.employee_id for a in baseline if (a.date, a.shift) == (e["date"], e["shift"])
        }:
            raise StopRun(f"The opening schedule does not match the frozen answer of {case['id']}")
    write_json(path, {**settings, "python": sys.version.split()[0], "temperature": 0,
                      "seconds_between_requests": SECONDS_BETWEEN_REQUESTS,
                      "started": datetime.now().astimezone().isoformat(timespec="seconds"),
                      "baseline": baseline})
    return baseline


def run_all(folder: Path, config: Config, provider: Provider, cases: list[Record],
            say: Callable[[str], None] = print) -> int:
    """Run what has no saved answer yet. Return how many answers are still missing."""
    baseline = open_experiment(folder, config, cases)
    # The models take turns, so a slow hour at the provider affects both
    jobs = [(case, model) for n, case in enumerate(cases)
            for model in (config.models if n % 2 == 0 else config.models[::-1])]
    todo = [(c, m) for c, m in jobs if not answer_path(folder, m, c["id"]).exists()]
    done, in_a_row = len(jobs) - len(todo), 0
    say(f"{done} of {len(jobs)} answers are already saved")
    for case, model in todo:
        try:
            record = run_case(case, model, provider, baseline)
        except Unfinished as problem:
            in_a_row += 1
            with (folder / "unfinished.jsonl").open("a", encoding="utf-8") as file:
                file.write(json.dumps({
                    "case_id": case["id"], "model": model, "reason": str(problem),
                    "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "provider_failures": provider.failures}) + "\n")
            say(f"{case['id']} was not finished and will run again next time: {problem}")
            if in_a_row == MAX_UNFINISHED_IN_A_ROW:
                say("Stopping: the provider does not answer. Wait a while and run again")
                break
            continue
        in_a_row = 0
        write_json(answer_path(folder, model, case["id"]), record)
        done += 1
        say(f"{done:>2}/{len(jobs)}  {case['id']} saved ({record['seconds']:.0f} seconds)")
    return len(jobs) - done


def check(config: Config, client: Any) -> None:
    """Make sure that the key and both names work, with one short request each."""
    for model in config.models:
        try:
            client.chat.completions.create(
                model=model, messages=[{"role": "user", "content": "Say OK"}], max_tokens=10)
        except APIConnectionError:
            raise StopRun("No answer from LLM_BASE_URL. Check the address and the network") from None
        except APIError as error:
            raise StopRun(f"{model}: the provider answered HTTP "
                          f"{getattr(error, 'status_code', None)}. Check .env") from None
        print(f"OK: {model}")


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="only test the key and the models")
    options = parser.parse_args(arguments)
    load_dotenv(ROOT / ".env")
    try:
        config = load_config()
        client = make_client(config)
        if options.check:
            check(config, client)
            return 0
        # Provider does the retries, so that they are counted and kept out of the times
        missing = run_all(RESULTS, config, Provider(client.with_options(max_retries=0)),
                          load_cases())
    except (StopRun, ValueError) as problem:
        print(f"STOPPED: {problem}")
        return 1
    except KeyboardInterrupt:
        print("Stopped. The saved answers are kept, run the same command to continue")
        return 1
    print("All the answers are saved. Next: python -m evaluation.report review" if not missing
          else f"{missing} answers are missing. Run the same command again")
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
