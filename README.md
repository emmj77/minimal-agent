# Minimal Agent

A tiny shell-first agent harness (V0). Target: under 1000 lines total.

## Doctrine
- **One tool, one call per turn.** The agent's only action surface is the `shell`
  verb. There is no separate "press Enter".
- **PTY, reactive.** Commands run in a real pseudo-terminal; output is read with
  `select`, not a blind timer, and truncated before it reaches the model.
- **Orchestrator + workers, isolated mailboxes.** The orchestrator talks to the human
  and delegates. A worker sees only the mission it was given, never the human.
- **Safety is the harness's job, not the model's.** See `guard` and `sandbox` below.

## Config: everything in `ma_config.yaml`
No path, model name, timeout or rule is hardcoded. `config.py` is the single loader;
`MA_CONFIG` can point to another file.

## Safety layers (off by default, opt-in in config)
- `guard`: refuses forbidden verbs (`dd`, `mkfs`, `shutdown`…) and routes `rm` to
  `gio trash` so nothing is ever truly deleted.
- `sandbox`: wraps every command in **landrun** (Linux Landlock, kernel-level).
  Deny-by-default: only paths listed in `read_only` / `read_exec` / `read_write` are
  reachable. Anything else is `Permission denied` at the kernel, not text filtering.

## Run
```
cd ~/Documents/MINIMAL_AGENT
python3 -m minimal_agent "your request"
```
Provider/URL/model come from `ma_config.yaml` (`model:` section).

## Offline test (no network)
```
python3 test_offline.py
```
Drives the real orchestrator→worker→shell chain with a scripted fake model.
