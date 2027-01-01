# Shift scheduling agent

An LLM agent that builds a weekly shift schedule for the production manager of a
fictional plastics plant, and updates it when something changes. One agent, one task, four tools:
`get_availability`, `update_availability`, `solve_schedule`, `validate_schedule`.

## Stack
Python 3.12+, Streamlit, an OpenAI-compatible API, PuLP, pandas, openpyxl, pytest, ruff.

## Structure
- `agent/`: configuration, tools, the agent loop, `view.py` (Hebrew text and the tables),
  `excel.py` (the same tables as an Excel file) and `shortage.py` (where a shortage can be handled,
  for the screen only)
- `data/`: `generate.py` (fixed seed) and the CSV files
- `evaluation/`: questions, success rule, `run.py` (runs both models), `report.py` (blind review and
  summary) and `results/` (every answer, created by the run)
- `tests/`: automated tests
- `app.py`: Streamlit interface, with its design in `style.css`

## How it works
1. The manager writes in Hebrew, and the model picks a tool (`agent/loop.py`).
2. The code runs the tool and returns the result, up to 8 model calls for one request.
3. A change to availability stops the loop until the manager approves or rejects it.
4. The solver builds the schedule and the validator checks it. The model only explains the result.
5. If the model did not validate a new schedule, the loop does it before the answer is shown. The
   step is marked `automatic`, so the evaluation does not credit the model for it.
6. An approved availability change cancels an earlier validation. If the current schedule is no
   longer valid, the code replaces the answer (`replaced`) and offers to rebuild. It never rebuilds
   by itself: that is the model's job.
7. When there is no solution, the answer is written by the code from the solver's result, so it
   cannot contradict it. The model's own answer is kept in `model_text` for the evaluation.
8. `get_availability` also returns the current schedule, so a question never needs a new one. A
   rebuild that gives the same approved schedule keeps it approved.
9. "Only update the availability" does not build a schedule. Any other change does.
10. A week without a schedule is built when the manager opens it, without the model. If it cannot be
    covered, the screen shows where the shortage can be handled and who could be asked. When
    a shift is chosen, each candidate is checked with the solver and marked, never hidden. The
    manager approves who agreed to come, and only then the week is built.
11. The same schedule has three tables: by shift, by employee (coloured by shift) and by role
    (coloured by the role in each shift). A partial or outdated invalid schedule is never shown.
    If a change makes the current schedule invalid, the interface hides its tables, options and
    Excel export, and keeps the violations and rebuild guidance visible until a valid schedule exists.
12. Each replacement option also lists who else moves (`more_changes` in `view.py`), from the
    difference between the schedules. An answer that built a schedule carries a fixed line saying it
    is a proposal, until the manager approves it, because a model may write that it was approved.

## Commands
- Install: `pip install -r requirements-dev.txt`
- Create the data again: `python data/generate.py`
- Run the app: `streamlit run app.py`
- Test: `pytest`
- Evaluate: `python -m evaluation.run --check`, then `python -m evaluation.run`
- Review and summary: `python -m evaluation.report review`, then `python -m evaluation.report summary`

## Scheduling rules
1. Every shift has exactly 1 shift manager, 2 machine operators and 1 quality inspector.
2. Employees work only in roles they are qualified for, and only when they are available.
3. At most one shift a day, and never more than `max_shifts_per_week`.
4. No morning shift right after a night shift, also between weeks.
5. When a schedule already exists, change it as little as possible. The approved schedule is the
   baseline. Before anything is approved, the latest one is.
6. Then share night shifts fairly inside each role, among the people who can work nights.
7. A shift manager may work as an operator only when there is no other way (`backup_skills`).
   An operator never replaces a manager.

When someone has to be replaced, `solve_schedule` returns up to three valid options. The swap
history is shown to the manager and never affects the order.

## Conventions
- Type hints on every function. Short comments, only where the code is not obvious.
- Code and file names in English. User-facing text in Hebrew, right to left.
- Tools return JSON-serializable dicts. On failure return `{"error": "<reason>"}`, never raise to the agent.
- Dates are `YYYY-MM-DD`. A week starts on Sunday.
- Identify employees by `employee_id`. Two of them are named יוסי לוי on purpose.
- The same input must always give the same schedule.
- All calculation happens in tools, never in the model.
- Shared helpers live in one place. Search for an existing function before writing a new one.

## Do
- Validate every schedule before showing it.
- Wait for user approval before any write.
- Update this file in the same commit as a change that affects it.
- Use synthetic data only. Never add real employees, companies or procedures.

## Don't
- Don't add tools beyond the four above.
- Don't let the model approve its own change. Approval happens only in the interface.
- Don't share code between the validator and the solver. One must catch the other's mistakes.
- Don't send data anywhere except the configured model provider.
- Don't write to `data/` while the app runs. Changes go to a working copy.
- Don't show technical errors to the user. Show a short message in Hebrew.
- Don't delete, skip or weaken a test to make it pass.

## Tests
- Run `pytest` and `ruff check --extend-select S agent app.py` before every commit.
- Expected values come from the scheduling rules, not from the code.
- Automated tests never call the real model.
- After changing the prompt or a tool description, also try it with both configured models.

## Evaluation
- Write each question and its correct answer before running it, and don't change them afterwards.
- Decide success in code, from the tool log and the data, not from what the model says it did.
- Compare models with the same questions, prompt and tools. Only the model changes.
- Save every run, including failures, with the model name and the date.
- A provider failure or a slow computer is logged and runs again. It is never an answer of the model.
- A run that stopped continues from the saved answers. It refuses to continue if the agent, the data,
  the questions or the scoring changed.
- Nobody sees scores or model names before the manual review is finished.
- The free API quota is small. Ask before running the full set.

## Lessons learned
- A model that retyped the schedule got names wrong. Show the schedule in a table from the data.
- A model translated a Hebrew name to English and the tool did not find it. The tool description
  now asks for the name exactly as the user wrote it.
- Several schedules can be equally good, and another solver version may pick another one. Keep
  `highspy` pinned. After a change to the solver or the data, check that the examples still fit.
- On a slow computer the solver reached its time limit and the app did not open. The first
  schedule is now built once and kept.
- Both models closed only the shift an employee works when the user said a whole day. The prompt now
  says that a day without a shift means all of it.
- A model wrote a wrong date for a change. Each change and replacement now carries its day in Hebrew.
  This does not
  guarantee the text, so trust the table.
- The small model sometimes reads "only at night" wrongly. Two longer prompts did not help, so the
  short one stayed. Repeat a sentence several times before deciding that a prompt helped.
- A model described a change without making it. Check the log to see which tools really ran.

## Git
- Never commit to `main`. One branch per task, merged through a reviewed Pull Request.
- Commit messages say what changed and why.
- Keep Pull Requests small enough for a teammate to review, and list the checks that were run.

## Working with the team
- Explain changes in plain Hebrew. The team must be able to present every part.
- If a request is unclear or changes the scheduling rules, ask before writing code.
- Say what was tested and what was not.

## Security
- Read secrets only from environment variables (os.environ). Never write a key or password in code.
- Never use eval or exec. Never call subprocess with shell=True.
- Do not add a dependency without asking; name the package and its PyPI page.
