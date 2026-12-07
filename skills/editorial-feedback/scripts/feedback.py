"""Editorial feedback ledger. Run from the root of the content project."""

import argparse
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.dont_write_bytecode = True
import preferences
import revisions


def scope_name(value):
    # Keep the same directory identity on Windows and Unix.
    reserved = {"con", "prn", "aux", "nul"}
    reserved.update(f"{base}{i}" for base in ("com", "lpt") for i in range(1, 10))
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", value) or value in reserved:
        raise argparse.ArgumentTypeError("use a lowercase slug for the content type")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("editorial-feedback"),
                        help="feedback data directory in the content project")
    parser.add_argument("--scope", type=scope_name, required=True,
                        help="content type or series, e.g. ai-skills")
    commands = parser.add_subparsers(dest="command", required=True)
    revisions.register(commands)
    preferences.register(commands)
    args = parser.parse_args()
    root = args.root.resolve()
    args.scope_dir = root / args.scope
    if args.scope_dir.resolve().parent != root:
        parser.error("scope resolves outside the selected project")
    args.scope_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(args.scope_dir / "feedback.sqlite3", timeout=30, isolation_level=None)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript("BEGIN IMMEDIATE;\n" + revisions.SCHEMA + "\n" + preferences.SCHEMA)
        result = args.handler(db, args)
        db.commit()
        if args.command == "capture":
            revisions.materialize(db, args.scope_dir, args.article)
    finally:
        db.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        main()
    except (OSError, ValueError, sqlite3.Error) as exc:
        sys.exit(f"editorial-feedback: {exc}")
