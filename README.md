# Coding Agent

A small autonomous coding agent that explores an unfamiliar repository,
plans a change, implements it, verifies it, and summarizes what it did —
given nothing but a one-line product request.

Built for the target repo: [node-easy-notes-app](https://github.com/callicoder/node-easy-notes-app)
(Express + MongoDB REST API), task: *"Improve the application so users can
better organise and search their notes."*

Uses the **Gemini API** (`google-genai` SDK) via its native function-calling
support -- Google's free tier is sufficient to run this end to end with no
billing setup required.

## Architecture

```
agent/
  agent.py     # the ReAct-style tool-use loop (the "agent" itself)
  tools.py     # sandboxed tool implementations + their JSON schemas
  prompts.py   # system prompt defining the workflow/rules the agent follows
```

The agent is a thin loop around the Gemini API's native function-calling
support (`google-genai` SDK, `client.models.generate_content`):

1. Send the system prompt + task to the model with a fixed set of tools.
2. The model replies with text and/or `tool_use` blocks.
3. Each tool call is executed locally (sandboxed to the repo path) and the
   result is fed back as a `tool_result`.
4. Repeat until the model stops requesting tools (it has produced its final
   summary) or a hard iteration cap is hit (safety net against infinite loops).

There is deliberately **no hardcoded pipeline** for "add tags" or "add
search" — the model decides what to build from first principles based on
what it reads in the repo. The only structure imposed externally is the
five tools available and the five-phase workflow described in the system
prompt (explore → plan → implement → verify → summarize), which exists to
keep the output legible to a human reviewer, not to constrain *what* gets
built.

## Tools given to the agent

| Tool | Purpose |
|---|---|
| `list_directory` | Recursive file listing (skips `.git`, `node_modules`, etc.) — first thing the agent calls to orient itself |
| `read_file` | Read a file's full contents with line numbers |
| `search_code` | `grep -rn` across the repo — used to trace how a symbol/route is used before touching it |
| `write_file` | Create or overwrite a file with full contents (no partial diffs — simpler and more reliable for a repo this size) |
| `run_command` | An **allowlisted** set of read-only/verification commands (`git diff`, `git status`, `node --check`, `npm list`, `ls`, `find`) so the agent can sanity-check its own syntax and review its diff before finishing |

All file tools resolve paths against the repo root and reject anything that
would escape it, so the agent can't read or write outside the target
repository. `run_command` is allowlisted rather than open, so the agent can
verify its own work but can't run arbitrary or destructive shell commands.

## How the repository is explored

The agent isn't told anything about the repo's structure or stack up front.
The system prompt instructs it to:

1. List the repo root, then relevant subfolders, to find the entry point
   and layout.
2. Read `package.json` (or equivalent manifest) to identify the language,
   framework, and dependencies.
3. Read the files that make up the core domain model (in this repo:
   `note.model.js`, `note.controller.js`, `note.routes.js`) to learn the
   existing conventions — response shape, error handling style, naming —
   *before* writing anything, so its changes look native to the codebase
   rather than bolted on.
4. Use `search_code` opportunistically if it needs to confirm where
   something is referenced (e.g. where routes are registered) rather than
   reading every file blindly.

This mirrors how an engineer actually approaches an unfamiliar codebase:
skim structure → read the core files → confirm assumptions with search →
only then write code.

## Running it

```bash
pip install -r requirements.txt

# Get a free key at https://aistudio.google.com/apikey
export GEMINI_API_KEY=...

git clone https://github.com/callicoder/node-easy-notes-app.git target-repo

python agent/agent.py \
  --repo ./target-repo \
  --task "Improve the application so users can better organise and search their notes."
```

The full turn-by-turn transcript (model reasoning, every tool call and
result) is written to `agent_transcript.log` and also streamed to stdout —
this is what the screen recording captures.

After the run, inspect the actual change with:

```bash
cd target-repo && git diff
```

## Assumptions & trade-offs

- **No test suite exists in the target repo**, so "preserve existing
  functionality" is verified by (a) the agent only adding new fields/routes
  rather than changing existing ones, and (b) `node --check` / `git diff`
  review as a syntax/scope sanity check, not full integration testing.
- **`write_file` overwrites whole files** rather than applying line-level
  diffs. For a repo this small that's simpler and less error-prone than a
  patch/diff tool, but it doesn't scale well to large files — a production
  version would add a `str_replace`-style edit tool for bigger codebases.
- **`run_command` is allowlisted, not sandboxed in a container.** Fine for
  an interview exercise; for anything beyond that I'd run the agent's
  actions inside a disposable container or VM instead of trusting an
  allowlist alone.
- **No automatic dependency install / server boot.** The agent can modify
  `package.json` if a feature needs a new dependency, but it doesn't run
  `npm install` or start MongoDB — that's left as a manual step, called out
  in the agent's own summary at the end of the run.
- **Ambiguity in the request is resolved by the agent, not by asking.**
  Per the assignment, no follow-up questions are available, so the system
  prompt explicitly tells the model to state its interpretation/assumption
  in the "Plan" phase and proceed, rather than stalling.

## Generalizing to new tasks

Nothing in `agent.py` or `tools.py` is specific to this repo or to this
feature request — the repo path and task are both runtime arguments, and
the exploration strategy is generic (manifest → core files → search).
Trying it against a new request on the same repo, or a different repo
entirely, requires no code changes, only a different `--task` / `--repo`.
