---
name: check-agent-plan-usage
description: Query the user's personal Agent Plan (Volcengine Ark enterprise plan) quota and usage - remaining credit, percentage left, amount used, reset time and booster balance - and report it. Use when the user asks about their own Agent Plan usage, quota, remaining credit or when it resets, in any language (e.g. "我的 agent plan 用量", "还剩多少额度", "how much Agent Plan quota do I have left").
---

# Check Agent Plan Usage

## Run

Run the bundled script from this skill's directory:

```bash
python3 scripts/usage.py
```

It takes no arguments and needs no config file. It reads the quota through the locally installed, logged-in `bytedcli` and `byted-arkcli`, and prints one JSON object to stdout.

## Report

Report the printed `title` and `summary` to the user, plus the numeric fields:

- `remaining`, `rem_pct`: credit left and the percentage left.
- `used`, `quota`: credit used out of the total.
- `reset`: when the quota resets (Beijing time). Report it only when the field is present and is a time. It is absent for the `booster` pool and may be the string `未知` in other pools; in both cases tell the user the reset time was not returned. Never present the update time from `summary` as the reset time.
- `pool`: which pool the numbers describe - `base` (monthly quota), `booster` (paid add-on pack, used once the monthly quota is empty), `both_exhausted` or `no_booster`.
- `booster_remaining`: credit left in the booster pack, or `null` when there is none.
- `packages`: number of booster packs. Only printed for the booster-related pools (`booster`, `both_exhausted`). Report it only when it is a number; when it is `null`, say the pack count was not returned. Never report `null` as 0.

All amounts are in USD.

## Handle errors

On failure the script prints one JSON object to stderr and exits with code 1:

```json
{"ok": false, "error": "<code>", "message": "<details>"}
```

Report the `message` to the user. Common codes:

- `binary_missing`: read `message` first to see which binary failed. The code does not by itself mean the binary is not installed. The script locates the two binaries differently:
  - `bytedcli`: a `BYTEDCLI_BIN` that points to an existing file, then `PATH`, then `~/.local/bin/bytedcli`. A `BYTEDCLI_BIN` that is not an existing file is ignored and the search falls back. The skill's `scripts/bin/` is never searched for `bytedcli`.
  - `byted-arkcli`: `ARK_CLI_BIN` first. If it is set but unusable, the script stops immediately with `binary_missing`. Otherwise the skill's own `scripts/bin/byted-arkcli`, then `PATH`.

  Then, for the binary named in `message`:
  1. If `message` says the specified ark binary is unusable (`指定的 ark 二进制不可用`), point `ARK_CLI_BIN` at an executable file or unset it.
  2. Otherwise check that the binary is in one of the places listed for it above.
  3. Install the binary only if it is really absent.
- `jwt`: the ByteCloud JWT could not be obtained. Ask the user to run `bytedcli auth login`.
- `login_expired`: the Ark login is no longer valid. Ask the user to run `bytedcli auth login` again.
- `no_seat`: the seat ID was not returned. Tell the user the current account may have no Agent Plan seat (the script message says 可能没有席位); do not state it as certain.

For any other code, report the code and `message` as printed.
