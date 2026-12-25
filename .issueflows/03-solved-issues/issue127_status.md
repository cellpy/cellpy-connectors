# Status — Issue #127: Restart the capacity counter at named steps

- [x] Done

- `processing/counter_resets.py`: `CounterRule`, `parse_counter_rules`, `reset_cell`; `process --counter-resets`; `counter_resets` in the result JSON (only when rules were given).
- Each raw file is corrected before a cell-level merge. Checked: the other tests in the file are the same in every summary column.
- Tests run cellpy itself on made-up PEC exports (`tests/test_counter_resets.py`), also with chunked reads. The lock file moves to cellpy 2.3.1; the extra still allows 2.2.1, where rules give a clear error.
- Not done: memory on a multi-GB export (a corrected file is loaded whole, in a child process when it is read in chunks).
