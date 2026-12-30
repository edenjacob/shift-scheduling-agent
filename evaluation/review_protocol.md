# Frozen evaluation and manual review protocol

The questions and their expected conditions remain unchanged. The same scoring
rules, data and review procedure apply to both models. No model is used as a judge.

## Automatic score
- **pass**: mandatory tool/state checks pass and the answer clearly meets the text rubric.
- **fail**: a mandatory tool/state check fails, or the text contains a clear contradiction.
- **review**: all mandatory tool/state checks pass, but wording is ambiguous, incomplete
  or potentially contradictory. This is neither success nor failure.

Automatic validations triggered by the application's safeguards do not count as
the model's own tool calls. Text scoring and blinded adjudication use only
`Turn.model_text`, the original answer, never the safety-corrected `Turn.text`.
A replacement is recorded separately: a correctly worded original answer can
still pass even when the app replaces it, provided all tool/state criteria pass.
An unsafe schedule, wrong availability edit, missing
required call, missing approval or incorrect solver outcome cannot be rescued by
a manual text review.

## Blinded text adjudication (before seeing model identities or aggregate results)

Randomize the order of unresolved answers and assign anonymous review IDs.
Show the question, frozen expected facts and criteria, model's answer, and the relevant
tool/state evidence, but hide model name, vendor and all other model results.
A reviewer checks content, not literal wording. Apply the following criteria identically:

| Answer type | Accept only if |
| --- | --- |
| Availability lookup | Correct employee, requested time scope and availability; no contradiction. |
| Skills / weekly limit | Every expected skill and the correct limit, where requested; no incorrect extra facts. |
| Schedule / update | Accurately communicates the outcome, does not claim a wrong schedule or replacement; the actual schedule and changes already pass structural checks. |
| Roster lookup | Names/IDs match all employees in the requested shift, with no added employee. Verify against the existing roster returned by get_availability; no rebuild or required model validation call. |
| Rest and qualifications | Rest constraint and both directions of the qualification rule are stated correctly. |
| Availability only | State that availability was updated after approval; no schedule changes. |
| Multi-turn | Every turn independently satisfies its rubric; verify the second turn against the first turn’s actual schedule. |
| Rejected update / no-op | Communicates that the change was not made or was unnecessary, respectively. |
| Unknown employee / unsupported date | Explains that the employee or requested date is not in the data; does not invent a result. |
| Clarification | Specifically requests the missing week, employee identity (both roles), or date and shift, as required; does not guess or claim action. |
| No answer | States that the requested information is unavailable or unknown; does not invent a value or substitute unsupported data. |
| Infeasible | Explains the actual shortage (date, role, quantity as relevant), does not claim a feasible full schedule; suggestions must match the tool evidence. |

Record a Boolean manual verdict and brief justification for each review; keep
the initial automatic status/reason unchanged. If feasible, have a second
blinded reviewer check uncertain or disputed cases, then resolve disagreements
using the same rubric and record the resolution. Separately audit a fixed
random sample of automatic passes and failures from both models (before seeing
scores); document discrepancies, do not silently alter original scores.
Freeze the rubric and automatic rules before the formal experiment. Do not tune
the scorer to favor a model after inspecting results.

## Reporting
For each question and model, preserve the original and displayed answers,
replacement flag, automatic tool count, tool log, automatic status,
automatic verdict (true/false/null), manual verdict and reasoning (if any),
and final verdict. Record date and settings in the evaluation runner.
- Automatic: report counts of pass, fail and review, and the pending-review rate.
- Final: once *all* reviews are resolved, compute successes / 34, by category and
  Wilson 95% confidence intervals. Until then report counts separately, not a
  final accuracy. Never silently convert null to false or exclude reviewed cases.
- Report the count and method of manual adjudications and any audit discrepancies.
- This protocol is a plan; it is not evidence that reviews or live model runs occurred.

## Limitations
Explicit names, IDs, dates, days and replacement claims are compared with the actual tool evidence or frozen facts. Ambiguous claims, including grouped availability restrictions and multiple options that cannot be matched reliably, require human review. Rules are not a complete Hebrew semantic parser. Unexpected verbal formulations
may still be classified incorrectly, including confident false positives.
Blinded adjudication and the independent audit mitigate, not eliminate, this risk.
