"""
A small autonomous coding agent, powered by the Gemini API.

Usage:
    python agent/agent.py --repo /path/to/repo --task "Improve the app so users can better organise and search their notes."

Requires:
    pip install -r requirements.txt
    export GEMINI_API_KEY=...   (get a free key at https://aistudio.google.com/apikey)
"""
import argparse
import os
import re
import sys
import time
from datetime import datetime

from google import genai
from google.genai import types
from google.genai import errors as genai_errors

from prompts import SYSTEM_PROMPT
from tools import GEMINI_TOOLS, DISPATCH

MODEL = os.environ.get("AGENT_MODEL", "gemini-3.5-flash-lite")
MAX_ITERATIONS = 40
MAX_RETRIES = 6
PACING_DELAY_SECONDS = 13  # be gentle with free-tier rate limits between calls


def log(transcript_file, text):
    print(text)
    transcript_file.write(text + "\n")
    transcript_file.flush()


def _extract_retry_delay(error: Exception, default: float = 20.0) -> float:
    """Pull the server-suggested retry delay (in seconds) out of a 429 error."""
    match = re.search(r"retryDelay['\"]?:\s*['\"]?(\d+)", str(error))
    if match:
        return float(match.group(1)) + 2  # small buffer
    return default


def generate_with_retry(client, model, contents, config, tf):
    for attempt in range(MAX_RETRIES):
        try:
            return client.models.generate_content(model=model, contents=contents, config=config)
        except genai_errors.ClientError as e:
            if "RESOURCE_EXHAUSTED" in str(e) or "429" in str(e):
                delay = _extract_retry_delay(e)
                log(tf, f"\n[rate limited] waiting {delay:.0f}s before retry "
                        f"({attempt + 1}/{MAX_RETRIES})...")
                time.sleep(delay)
                continue
            raise
    return None  # signal: gave up after repeated rate limiting, don't crash


def run_agent(repo_root: str, task: str, transcript_path: str):
    client = genai.Client()  # reads GEMINI_API_KEY from the environment
    repo_root = os.path.abspath(repo_root)

    tool = types.Tool(function_declarations=GEMINI_TOOLS)
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        tools=[tool],
        # We drive the tool-execution loop ourselves so we can log every
        # step for the transcript / screen recording, instead of letting
        # the SDK call our functions automatically and hide the detail.
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )

    contents = [
        types.Content(
            role="user",
            parts=[types.Part.from_text(text=(
                f"Repository path: {repo_root}\n"
                f"User request: {task}\n\n"
                "Begin by exploring the repository."
            ))],
        )
    ]

    with open(transcript_path, "w", encoding="utf-8") as tf:
        log(tf, f"=== Agent run started {datetime.now().isoformat()} ===")
        log(tf, f"Repo: {repo_root}")
        log(tf, f"Task: {task}\n")

        for i in range(MAX_ITERATIONS):
            if i > 0:
                time.sleep(PACING_DELAY_SECONDS)

            response = generate_with_retry(client, MODEL, contents, config, tf)

            if response is None:
                log(tf, "\n=== Stopped: persistent rate limiting from the API. "
                        "Changes made so far are already saved to disk -- "
                        "see the [tool result] write_file lines above and "
                        "`git diff` in the target repo. Wait a few minutes "
                        "(or switch AGENT_MODEL to a lighter model) and rerun "
                        "to let the agent finish verification and summary. ===")
                break

            candidate_content = response.candidates[0].content
            contents.append(candidate_content)

            for part in candidate_content.parts:
                if getattr(part, "text", None):
                    log(tf, f"\n--- agent (turn {i+1}) ---\n{part.text}")

            function_calls = response.function_calls
            if not function_calls:
                log(tf, f"\n=== Agent finished after {i+1} turns ===")
                break

            response_parts = []
            for fc in function_calls:
                args = dict(fc.args) if fc.args else {}
                log(tf, f"\n[tool call] {fc.name}({args})")
                fn = DISPATCH.get(fc.name)
                if fn is None:
                    result = f"ERROR: unknown tool {fc.name}"
                else:
                    try:
                        result = fn(repo_root, **args)
                    except Exception as e:
                        result = f"ERROR: {e}"
                log(tf, f"[tool result] {fc.name} -> {result[:400]}"
                        f"{'...' if len(result) > 400 else ''}")
                response_parts.append(
                    types.Part.from_function_response(
                        name=fc.name, response={"result": result},
                    )
                )

            contents.append(types.Content(role="user", parts=response_parts))
        else:
            log(tf, "\n=== Stopped: reached MAX_ITERATIONS ===")

    print(f"\nFull transcript saved to {transcript_path}")


def main():
    parser = argparse.ArgumentParser(description="Autonomous coding agent (Gemini)")
    parser.add_argument("--repo", required=True, help="Path to target repository")
    parser.add_argument("--task", required=True, help="Product request for the agent to implement")
    parser.add_argument("--transcript", default="agent_transcript.log")
    args = parser.parse_args()

    if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        print("ERROR: set GEMINI_API_KEY in your environment "
              "(get a free key at https://aistudio.google.com/apikey).", file=sys.stderr)
        sys.exit(1)

    if not os.path.isdir(args.repo):
        print(f"ERROR: repo path not found: {args.repo}", file=sys.stderr)
        sys.exit(1)

    run_agent(args.repo, args.task, args.transcript)


if __name__ == "__main__":
    main()