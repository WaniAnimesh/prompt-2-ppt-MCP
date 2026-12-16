from __future__ import annotations

import argparse
import json
from pathlib import Path

from .export import compile_file


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lectureforge", description="Compile editable lecture PowerPoints from JSON")
    sub = parser.add_subparsers(dest="command")
    compile_parser = sub.add_parser("compile", help="Compile a Presentation IR JSON file")
    compile_parser.add_argument("input", type=Path)
    compile_parser.add_argument("--output", type=Path, default=Path("output"))
    plan_parser = sub.add_parser("plan", help="Create a deterministic local lecture scaffold")
    plan_parser.add_argument("topic")
    plan_parser.add_argument("--audience", required=True)
    plan_parser.add_argument("--slides", type=int, default=10)
    plan_parser.add_argument("--output", type=Path, required=True)
    serve_parser = sub.add_parser("serve", help="Run the local browser application")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8080)
    mcp_parser = sub.add_parser("mcp", help="Run the model-independent MCP server")
    mcp_parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    mcp_parser.add_argument("--host", default="127.0.0.1")
    mcp_parser.add_argument("--port", type=int, default=8000)
    mcp_parser.add_argument("--data-dir", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "compile":
        manifest = compile_file(args.input, args.output)
        print(json.dumps(manifest, indent=2))
        return 0
    if args.command == "plan":
        from .planner import plan_lecture

        spec = plan_lecture(args.topic, args.audience, args.slides)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(spec.to_dict(), indent=2), encoding="utf-8")
        print(args.output.resolve())
        return 0
    if args.command == "serve":
        from .server import serve

        serve(args.host, args.port)
        return 0
    if args.command == "mcp":
        from .mcp_server import run_server

        run_server(transport=args.transport, host=args.host, port=args.port, data_dir=args.data_dir)
        return 0
    _parser().print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
