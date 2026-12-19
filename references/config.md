# Your own configuration

consult ships its seats and rules in `seats.json` (in the skill folder). Do not edit that file:
an update replaces it. Put your changes in **your own config file**, which consult lays over
`seats.json` every time it runs.

## Where the file goes

| system | file |
|---|---|
| Windows | `%APPDATA%\consult\config.json` |
| macOS, Linux | `~/.config/consult/config.json` (or `$XDG_CONFIG_HOME/consult/config.json`) |
| any | the file named by the `CONSULT_CONFIG` environment variable (it must exist) |

`python "SKILL_DIR/scripts/consult.py" config` prints which files are in force, the state folder,
and the merged result. consult's own records (consent, seat health, events) live in the state
folder: `state/` next to your config file, or the folder named by `CONSULT_STATE`.

## How your file is merged

- An object merges key by key into the shipped one (so you can change one seat's `timeout_s`
  without repeating the seat).
- A list or a single value **replaces** the shipped one.
- `null` removes a key.
- A top-level key consult does not know is an error, so a typo never silently does nothing.

[`examples/strict.json`](../examples/strict.json) is a complete example.

## What you can set

| key | what it does |
|---|---|
| `caller_map` | for each calling model (`opus`, `sonnet`, `fable`, `haiku`, `sol`, `luna`, the families `claude`/`openai`, and `unknown`), the seats to use, in order. Tier 2 takes the first one whose tool is installed, tier 3 the first two. |
| `tiers` | what each tier means; `@other` and `@other2` stand for the first and second seat from `caller_map`. |
| `substitution` | each seat's fallback ladder, used when it is out of quota or crashed. A list may be reordered by recent seat health; `{"seats": [...], "order": "fixed"}` never is. |
| `named_only` | seats used only when asked for by name, never as a default or a fallback (shipped: `free`). |
| `forbidden` | rules that refuse a seat whose command line matches; a rule without `via` applies to every tool. |
| `policy.claude_auth` | `"any"` (shipped): any login of the `claude` tool counts. `"subscription"`: only a Claude subscription login counts; an API key, a gateway or a third-party provider makes the seat fail its check. |
| `env.allow` / `env.strip` | consult passes each tool only a short list of system variables plus the seat's own `pass_env`. `allow` adds names; `strip` removes names even if a seat lists them (use it to keep API keys away from every seat). |
| `consent.preapproved` | seats you agree may receive briefs without the first-run question. |
| `effort` | reasoning effort per seat, e.g. `{"sonnet": "high"}` or `{"*": "high"}` for every seat; `CONSULT_EFFORT=sonnet=xhigh,sol=high` overrides it for a run, and `--effort` overrides both. Levels: `low`, `medium`, `high`, `xhigh`, `max` (Claude and Codex, measured 2026-12-19), or `default` for the tool's own. A round, run or debate whose seat has no stated level is not started (exit 3). |
| `seats` | add a seat or change one (an object per seat, merged key by key). |

## Example: Claude seats on a subscription only, API keys never passed

```json
{
  "policy": {"claude_auth": "subscription"},
  "env": {"strip": ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
                    "OPENAI_API_KEY", "OPENAI_BASE_URL"]}
}
```

## Example: always use Opus as the second model, whoever calls

```json
{"caller_map": {"opus": ["sonnet"], "sonnet": ["opus"], "fable": ["opus"], "haiku": ["opus"],
                "claude": ["opus"], "sol": ["opus"], "luna": ["opus"], "openai": ["opus"],
                "unknown": ["opus"]}}
```
