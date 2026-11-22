# Eval runner

`run_eval.py` is a standalone CLI, not part of the unit suite. It sends every
question in `eval_questions.json` to a **live** `/chat` endpoint and scores the
answers with an LLM judge.

```bash
python tests/eval/run_eval.py --base-url http://127.0.0.1:8000 --limit 5
python tests/eval/run_eval.py --help
```

It lived in `tests/unit/` as `test_Q.py`, where the `test_*.py` name made pytest
import it during every run. It defines no tests, so it contributed nothing — but
importing it calls `load_dotenv()`, which loaded the developer's real `.env` into
`os.environ` for the whole session. That made unrelated tests pass or fail based
on a gitignored file. Renaming it out of the `test_*` pattern is what keeps the
unit suite hermetic; don't name it `test_*` again.
