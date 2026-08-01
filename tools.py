"""
Tool implementations exposed to the agent.

Every tool is sandboxed to operate only inside REPO_ROOT so the agent
cannot read or write files outside the target repository.
"""
import os
import subprocess
from pathlib import Path

IGNORED_DIRS = {".git", "node_modules", "__pycache__", ".venv", "dist", "build"}

# A small allowlist of read-only / verification commands. This keeps the
# agent from running anything destructive or reaching outside the repo.
ALLOWED_COMMAND_PREFIXES = [
    "git status",
    "git diff",
    "git log",
    "node --check",
    "node -c",
    "npm list",
    "npm ls",
    "ls",
    "find . -maxdepth",
]


def _resolve(repo_root: str, rel_path: str) -> Path:
    """Resolve a path the agent gives us and guarantee it stays in the repo."""
    root = Path(repo_root).resolve()
    target = (root / rel_path).resolve()
    if not str(target).startswith(str(root)):
        raise ValueError(f"Refusing to access path outside repo root: {rel_path}")
    return target


def list_directory(repo_root: str, path: str = ".", max_depth: int = 3) -> str:
    root = _resolve(repo_root, path)
    lines = []
    base_depth = str(root).count(os.sep)

    for current_root, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        depth = str(current_root).count(os.sep) - base_depth
        if depth >= max_depth:
            dirs[:] = []
            continue
        rel = os.path.relpath(current_root, root)
        prefix = "" if rel == "." else rel + "/"
        for f in sorted(files):
            lines.append(prefix + f)

    return "\n".join(sorted(lines)) if lines else "(empty directory)"


def read_file(repo_root: str, path: str) -> str:
    target = _resolve(repo_root, path)
    if not target.exists():
        return f"ERROR: file not found: {path}"
    if not target.is_file():
        return f"ERROR: not a file: {path}"
    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return f"ERROR: binary file, cannot read as text: {path}"
    numbered = "\n".join(f"{i+1:>4}  {line}" for i, line in enumerate(content.splitlines()))
    return numbered or "(empty file)"


def write_file(repo_root: str, path: str, content: str) -> str:
    target = _resolve(repo_root, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    existed = target.exists()
    target.write_text(content, encoding="utf-8")
    return f"{'Updated' if existed else 'Created'} {path} ({len(content.splitlines())} lines)"


def search_code(repo_root: str, query: str) -> str:
    root = Path(repo_root).resolve()
    try:
        result = subprocess.run(
            ["grep", "-rn", "--include=*.*", query, str(root)],
            capture_output=True, text=True, timeout=10,
        )
    except Exception as e:
        return f"ERROR running search: {e}"

    lines = []
    for line in result.stdout.splitlines():
        if any(f"/{d}/" in line for d in IGNORED_DIRS):
            continue
        lines.append(line.replace(str(root) + "/", ""))
    return "\n".join(lines[:100]) if lines else "No matches found."


def run_command(repo_root: str, command: str) -> str:
    if not any(command.strip().startswith(p) for p in ALLOWED_COMMAND_PREFIXES):
        return (f"ERROR: command not permitted. Allowed prefixes: "
                f"{ALLOWED_COMMAND_PREFIXES}")
    try:
        result = subprocess.run(
            command, shell=True, cwd=repo_root,
            capture_output=True, text=True, timeout=30,
        )
        output = result.stdout + result.stderr
        return output.strip() or "(no output, command succeeded)"
    except Exception as e:
        return f"ERROR running command: {e}"


# Tool schemas in Anthropic's "input_schema" shape. GEMINI_TOOLS below
# derives from this, so there's a single source of truth for the tool
# definitions regardless of which provider's agent.py is used.
TOOL_SCHEMAS = [
    {
        "name": "list_directory",
        "description": "List files in the repository under a given path, recursively (skips .git/node_modules). Use this first to understand the project layout.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path from repo root. Use '.' for the root."},
            },
            "required": [],
        },
    },
    {
        "name": "read_file",
        "description": "Read the full contents of a file (with line numbers) at a path relative to the repo root.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Create a new file or overwrite an existing file with the given full content, relative to repo root. Always write the complete intended file contents, not a diff.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "search_code",
        "description": "Search the repository for a text/regex pattern (like grep -rn). Useful for finding where something is defined or used.",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "run_command",
        "description": "Run a read-only verification command (git status, git diff, node --check <file>, npm list, ls, find). Used to sanity-check syntax and view your own diff before finishing. Cannot run arbitrary or destructive commands.",
        "input_schema": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
    },
]

DISPATCH = {
    "list_directory": list_directory,
    "read_file": read_file,
    "write_file": write_file,
    "search_code": search_code,
    "run_command": run_command,
}

# Gemini's function-calling schema uses "parameters" instead of Anthropic's
# "input_schema" -- otherwise it's the same JSON-schema shape, so this is a
# straight field rename.
GEMINI_TOOLS = [
    {
        "name": t["name"],
        "description": t["description"],
        "parameters": t["input_schema"],
    }
    for t in TOOL_SCHEMAS
]
