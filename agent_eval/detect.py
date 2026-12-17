"""Static project discovery. Treat source as data, including package scripts."""

from __future__ import annotations

import ast
import json
import os
import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agent_eval.init import EXTRAS

_MODULES = {
    "pydantic_ai": "pydantic-ai",
    "langgraph": "langgraph",
    "agents": "openai-agents",
    "crewai": "crewai",
    "claude_agent_sdk": "claude-agent-sdk",
    "smolagents": "smolagents",
    "fastmcp": "mcp",
    "mcp.server": "mcp",
}
_PACKAGES = {"ai": "vercel-ai", "@mastra/core": "mastra", "@modelcontextprotocol/sdk": "mcp"}
_LANG = {
    ".py": "python",
    **{f".{s}": "typescript" for s in ("ts", "tsx", "mts", "cts")},
    **{f".{s}": "javascript" for s in ("js", "jsx", "mjs", "cjs")},
}
_SKIP = {".git", "node_modules", ".venv", "venv", "env", ".env", "__pycache__", ".tox"}
_LIMIT = 1_000_000
_MANIFESTS = {"package.json", ".mcp.json", "mcp.json"}
_BUILDERS = {
    "Agent",
    "StateGraph",
    "MessageGraph",
    "create_react_agent",
    "create_agent",
    "Crew",
    "ClaudeSDKClient",
    "ClaudeAgentOptions",
    "CodeAgent",
    "ToolCallingAgent",
    "FastMCP",
    "create_sdk_mcp_server",
    "InMemoryAgent",
}
_JS_TOOL = re.compile(
    r"""(?:\b([\w$]+)|['"]([\w.-]+)['"])\s*[:=]\s*(?:tool|createTool)\s*\("""
    r"""|\.(?:registerTool|tool)\(\s*['"]([\w.-]+)['"]"""
)


def _sources(root: Path) -> Iterator[tuple[str, str]]:
    if not root.is_dir():
        raise ValueError(f"not a project directory: {root}")
    for folder, dirs, files in os.walk(root, followlinks=False):
        if "pyvenv.cfg" in files:
            dirs.clear()
            continue
        dirs[:] = sorted(set(dirs) - _SKIP)
        for name in sorted(files):
            path = Path(folder) / name
            if path.suffix not in _LANG and name not in _MANIFESTS:
                continue
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_size > _LIMIT:
                    continue
                with path.open("rb") as stream:
                    yield path.relative_to(root).as_posix(), stream.read(_LIMIT).decode()
            except (OSError, UnicodeError):
                continue


def _effect(name: str) -> str:
    words = re.sub("([a-z])([A-Z])", r"\1_\2", name).lower()
    tokens = set(re.split("[^a-z]+", words))
    if tokens & {
        "write",
        "send",
        "delete",
        "pay",
        "exec",
        "execute",
        "publish",
        "transfer",
        "refund",
        "deploy",
    }:
        return "risky"
    return "read" if tokens & {"get", "list", "search", "read", "fetch", "lookup"} else "unknown"


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else ""


def _tool_name(call: ast.Call, default: str) -> str:
    values = [k.value for k in call.keywords if k.arg in {"name", "name_override"}]
    for value in values + call.args[:1]:
        if isinstance(value, ast.Constant) and isinstance(value.value, str) and value.value:
            return value.value
    return default


@dataclass
class _Scan:
    languages: set[str] = field(default_factory=set)
    frameworks: set[str] = field(default_factory=set)
    entries: set[str] = field(default_factory=set)
    tools: set[tuple[str, str, int]] = field(default_factory=set)
    configured: bool = False
    exporter: bool = False

    def python(self, file: str, source: str) -> None:
        tree = ast.parse(source)
        aliases = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.ImportFrom, ast.Import)):
                for item in node.names:
                    module = (node.module or "") if isinstance(node, ast.ImportFrom) else item.name
                    aliases[item.asname or item.name] = item.name
                    for prefix, framework in _MODULES.items():
                        if module == prefix or module.startswith(prefix + "."):
                            self.frameworks.add(framework)
        registered: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and any(_name(b) == "InMemoryAgent" for b in node.bases):
                self.entries.add(file)
            if isinstance(node, ast.If) and ast.unparse(node.test) in {
                "__name__ == '__main__'",
                "'__main__' == __name__",
            }:
                self.entries.add(file)
            if isinstance(node, ast.Call):
                name = aliases.get(_name(node.func), _name(node.func))
                if name in {"call_tool", "invoke_tool"} and (tool := _tool_name(node, "")):
                    self.tools.add((tool, file, node.lineno))
                if name in _BUILDERS:
                    self.entries.add(file)
                if name in {"FastMCP", "create_sdk_mcp_server"}:
                    self.frameworks.add("mcp")
                if name.endswith("SpanExporter") or name in {"configure_azure_monitor", "OTLPExporter"}:
                    self.exporter = True
                if name in {"set_tracer_provider", "TracerProvider", "add_span_processor"}:
                    self.configured = True
                for kw in node.keywords:
                    if kw.arg == "tools" and isinstance(kw.value, (ast.List, ast.Tuple)):
                        registered.update(_name(e) for e in kw.value.elts)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            name = node.name if node.name in registered else ""
            for dec in node.decorator_list:
                symbol = _name(dec.func if isinstance(dec, ast.Call) else dec)
                if aliases.get(symbol, symbol) in {"tool", "tool_plain", "function_tool"}:
                    name = _tool_name(dec, node.name) if isinstance(dec, ast.Call) else node.name
            if name:
                self.tools.add((name, file, node.lineno))

    def package(self, file: str, source: str) -> None:
        data = json.loads(source)
        if not isinstance(data, dict):
            return
        for section in ("dependencies", "devDependencies", "peerDependencies"):
            deps = data.get(section)
            if isinstance(deps, dict):
                self.frameworks.update(_PACKAGES[k] for k in deps.keys() & _PACKAGES.keys())
        scripts = data.get("scripts")
        if isinstance(scripts, dict):
            self.entries.update(f"{file}#scripts.{key}" for key in scripts)

    def javascript(self, file: str, source: str) -> None:
        for i, line in enumerate(source.splitlines(), 1):
            if line.lstrip().startswith(("//", "/*", "*")):
                continue
            if re.search(
                r"\b(?:new\s+(?:Agent|ToolLoopAgent|Mastra|McpServer)|generateText|streamText)\s*\(", line
            ):
                self.entries.add(file)
            if "new McpServer" in line or "@modelcontextprotocol/sdk/server" in line:
                self.frameworks.add("mcp")
            if re.search(r"\bnew\s+\w*(?:Trace|Span)Exporter\s*\(|\btraceExporter\s*:", line):
                self.exporter = True
            if re.search(r"\bnew\s+(?:NodeSDK|NodeTracerProvider|WebTracerProvider)\s*\(", line):
                self.configured = True
            for match in _JS_TOOL.finditer(line):
                self.tools.add((next(x for x in match.groups() if x), file, i))


def detect(root: Path) -> dict[str, Any]:
    """Return stable project-relative evidence and commands supported by this CLI."""
    scan = _Scan()
    package = False
    for file, source in _sources(root.resolve()):
        try:
            if Path(file).name in {"mcp.json", ".mcp.json"}:
                config = json.loads(source)
                if isinstance(config, dict) and (config.get("mcpServers") or config.get("servers")):
                    scan.frameworks.add("mcp")
                    scan.entries.add(file)
            elif Path(file).name == "package.json":
                scan.package(file, source)
                package = True
            else:
                scan.languages.add(_LANG[Path(file).suffix])
                if file.endswith(".py"):
                    scan.python(file, source)
                else:
                    scan.javascript(file, source)
        except (SyntaxError, ValueError, RecursionError):
            continue
    if package and not scan.languages.intersection({"typescript", "javascript"}):
        scan.languages.add("javascript")
    paths = []
    if scan.exporter:
        paths.append(
            {
                "path": "traces",
                "command": "agent-eval traces grade --from out/imported "
                "--fixtures fixtures --report out/baseline --judge none --json",
            }
        )
    for framework in [*sorted(scan.frameworks.intersection(EXTRAS)), "custom"]:
        paths.append(
            {"path": framework, "command": f'agent-eval init --framework {framework} "$(mktemp -d)"'}
        )
    return {
        "languages": sorted(scan.languages),
        "frameworks": sorted(scan.frameworks),
        "entrypoints": sorted(scan.entries),
        "tools": [
            {"name": n, "file": f, "line": i, "location": f"{f}:{i}", "side_effect": _effect(n)}
            for n, f, i in sorted(scan.tools)
        ],
        "opentelemetry": {"configured": scan.configured or scan.exporter, "exporter": scan.exporter},
        "recommendations": paths,
    }
