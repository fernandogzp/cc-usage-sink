# Notes for coding agents

A loopback sink and a report for the usage events Claude Code exports.

## Layout

- `cc-usage-sink`: the server
- `cc-usage-report`: the report
- `test_cc_usage_sink.py`: starts the real sink on a free port
- `README.md`: every command block in it is the real output of a real run.
- `.github/workflows/ci.yml`: runs the lint and the tests below on every push.

## Check your work

Run these before you say a change is done. CI runs the same commands.

```
ruff check --select E9,F63,F7,F82 cc-usage-sink cc-usage-report test_cc_usage_sink.py
python3 test_cc_usage_sink.py
```

## Rules

- Keep it small: no new dependencies, no new files unless the change needs them.
- A change in behaviour needs a test that fails without it.
- Never write an output into the README by hand. Run the command and paste what it printed. If a number in the
  README changes, run it again.
- Say what you did not test.
- Do not change `LICENSE`.
