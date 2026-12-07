"""Keep original Markdown bytes and the user's revision requests in the scope ledger."""

import difflib
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS revisions (
    id INTEGER PRIMARY KEY,
    article TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('ai-draft','baseline','user-edit','ai-rewrite')),
    parent_id INTEGER REFERENCES revisions(id),
    request_id INTEGER REFERENCES requests(id),
    body BLOB NOT NULL,
    sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS one_original_per_article ON revisions(article)
    WHERE parent_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS revision_identity ON revisions(
    article, kind, ifnull(parent_id,0), ifnull(request_id,0), sha256
);
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY,
    article TEXT NOT NULL,
    revision_id INTEGER NOT NULL REFERENCES revisions(id),
    extent TEXT NOT NULL CHECK(extent IN ('partial','major','full')),
    reason TEXT NOT NULL,
    event_key TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(article, event_key)
);
CREATE TABLE IF NOT EXISTS request_notes (
    id INTEGER PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES requests(id),
    note TEXT NOT NULL,
    UNIQUE(request_id, note)
);
"""

REVISION_FIELDS = "id,article,kind,parent_id,request_id,sha256,created_at"
REQUEST_FIELDS = "id,article,revision_id,extent,reason,event_key,created_at"


def validate_article(article):
    if not re.fullmatch(r"[a-z0-9가-힣][a-z0-9가-힣_-]{0,99}", article):
        raise ValueError("article must be a lowercase slug of up to 100 characters")
    if re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[0-9]", article):
        raise ValueError("reserved article name")


def revision(db, article, revision_id):
    row = db.execute(
        "SELECT * FROM revisions WHERE article=? AND id=?", (article, revision_id)
    ).fetchone()
    if row is None:
        raise ValueError(f"revision {revision_id} does not belong to {article}")
    return row


def snapshot_path(row):
    return Path("articles", row["article"], f"{row['id']:06d}-{row['kind']}.md")


def revision_info(row):
    return {**dict(row), "snapshot": snapshot_path(row).as_posix()}


def capture(db, args):
    validate_article(args.article)
    content = Path(args.file).read_bytes()
    content.decode("utf-8-sig")  # Validate without normalizing the stored bytes.
    digest = hashlib.sha256(content).hexdigest()
    if args.kind in ("ai-draft", "baseline"):
        if args.parent is not None or args.request is not None:
            raise ValueError("a starting snapshot cannot have a parent or request")
        original = db.execute(
            "SELECT sha256,kind FROM revisions WHERE article=? AND parent_id IS NULL",
            (args.article,),
        ).fetchone()
        if original and (original["sha256"], original["kind"]) != (digest, args.kind):
            raise ValueError("this article has a starting snapshot; record the next version with a parent")
    else:
        if args.parent is None:
            raise ValueError("user-edit and ai-rewrite require --parent")
        parent = revision(db, args.article, args.parent)
        if args.kind == "user-edit" and parent["sha256"] == digest:
            raise ValueError("identical to the parent; there is no direct edit to record")
        if args.kind == "user-edit" and args.request is not None:
            raise ValueError("record the user's own edits without --request")
        if args.kind == "ai-rewrite":
            request = db.execute(
                "SELECT revision_id FROM requests WHERE article=? AND id=?",
                (args.article, args.request),
            ).fetchone()
            if request is None:
                raise ValueError("ai-rewrite requires --request from this article")
            if request["revision_id"] != args.parent and parent["request_id"] != args.request:
                raise ValueError("the parent must be the request target or a rewrite of that request")

    keys = (args.article, args.kind, args.parent, args.request, digest)
    row = db.execute(
        f"SELECT {REVISION_FIELDS} FROM revisions WHERE article=? AND kind=? "
        "AND parent_id IS ? AND request_id IS ? AND sha256=?", keys,
    ).fetchone()
    if row is None:
        row = db.execute(
            "INSERT INTO revisions(article,kind,parent_id,request_id,sha256,body) "
            f"VALUES(?,?,?,?,?,?) RETURNING {REVISION_FIELDS}", (*keys, content),
        ).fetchone()
    return revision_info(row)


def record_request(db, args):
    validate_article(args.article)
    revision(db, args.article, args.on)
    if not args.reason.strip():
        raise ValueError("include the user's actual request, even when their reason is unknown")
    if args.key is None:
        raw = json.dumps([args.on, args.extent, args.reason], ensure_ascii=False)
        key = "auto:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()
    elif args.key.strip():
        key = "user:" + args.key
    else:
        raise ValueError("an explicit request key cannot be blank")
    row = db.execute(
        f"SELECT {REQUEST_FIELDS} FROM requests WHERE article=? AND event_key=?",
        (args.article, key),
    ).fetchone()
    if row is not None:
        if (row["revision_id"], row["extent"], row["reason"]) != (args.on, args.extent, args.reason):
            raise ValueError("request key already belongs to different feedback")
        return dict(row)
    return dict(db.execute(
        "INSERT INTO requests(article,revision_id,extent,reason,event_key) "
        f"VALUES(?,?,?,?,?) RETURNING {REQUEST_FIELDS}",
        (args.article, args.on, args.extent, args.reason, key),
    ).fetchone())


def clarify(db, args):
    validate_article(args.article)
    target = db.execute("SELECT id FROM requests WHERE id=? AND article=?",
                        (args.request, args.article)).fetchone()
    if not target or not args.note.strip():
        raise ValueError("choose a request from this article and include the user's clarification")
    db.execute("INSERT OR IGNORE INTO request_notes(request_id,note) VALUES(?,?)",
               (args.request, args.note))
    return {"request_id": args.request, "note": args.note}


def history(db, args):
    validate_article(args.article)
    versions = db.execute(
        f"SELECT {REVISION_FIELDS} FROM revisions WHERE article=? ORDER BY id", (args.article,)
    )
    events = db.execute(
        f"SELECT {REQUEST_FIELDS} FROM requests WHERE article=? ORDER BY id", (args.article,)
    )
    requests = []
    for event in events:
        notes = db.execute("SELECT note FROM request_notes WHERE request_id=? ORDER BY id", (event["id"],))
        requests.append({**dict(event), "clarifications": [row["note"] for row in notes]})
    return {"revisions": [revision_info(r) for r in versions], "requests": requests}


def diff(db, args):
    validate_article(args.article)
    before, after = (revision(db, args.article, n) for n in (args.before, args.after))
    left, right = (row["body"].decode("utf-8-sig").splitlines() for row in (before, after))
    lines = list(difflib.unified_diff(
        left, right, fromfile=snapshot_path(before).as_posix(),
        tofile=snapshot_path(after).as_posix(), lineterm="",
    ))
    if not lines and before["body"] != after["body"]:
        return "Text matches; BOM or line endings differ. See the original Markdown snapshots."
    return "\n".join(lines)


def materialize(db, scope_dir, article):
    """Project committed database bytes to Markdown; repeat safely after interruption."""
    validate_article(article)
    root = Path(scope_dir).resolve()
    folder = root / "articles" / article
    for directory in (folder.parent, folder):
        if directory.resolve() != directory:
            raise ValueError(f"snapshot directory resolves elsewhere: {directory}")
        directory.mkdir(exist_ok=True)
    rows = db.execute("SELECT id,article,kind,body FROM revisions WHERE article=?", (article,))
    for row in rows:
        target = root / snapshot_path(row)
        if not os.path.lexists(target):
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
                temporary = Path(temp.name)
                try:
                    temp.write(row["body"])
                    temp.flush()
                    os.fsync(temp.fileno())
                except BaseException:
                    temp.close()
                    temporary.unlink(missing_ok=True)
                    raise
            try:
                # Publish a complete file exclusively, including when another capture is materializing.
                if os.name == "nt":
                    os.rename(temporary, target)
                else:
                    os.link(temporary, target)
            except FileExistsError:
                pass
            finally:
                temporary.unlink(missing_ok=True)
        if target.is_symlink() or not target.is_file() or target.read_bytes() != row["body"]:
            raise ValueError(f"snapshot has been changed outside the ledger; preserve it before retry: {target}")


def register(subparsers):
    cap = subparsers.add_parser("capture", help="preserve an immutable Markdown revision")
    cap.add_argument("article")
    cap.add_argument("--kind", choices=("ai-draft", "baseline", "user-edit", "ai-rewrite"), required=True)
    cap.add_argument("--file", type=Path, required=True)
    cap.add_argument("--parent", type=int)
    cap.add_argument("--request", type=int)
    cap.set_defaults(handler=capture)

    req = subparsers.add_parser("request", help="record an actual rewrite request before acting on it")
    req.add_argument("article")
    req.add_argument("--on", type=int, required=True)
    req.add_argument("--extent", choices=("partial", "major", "full"), required=True)
    req.add_argument("--reason", required=True)
    req.add_argument("--key", help="stable message ID; distinguishes repeated identical requests")
    req.set_defaults(handler=record_request)

    note = subparsers.add_parser("clarify", help="attach later clarification to the same revision request")
    note.add_argument("article")
    note.add_argument("--request", type=int, required=True)
    note.add_argument("--note", required=True)
    note.set_defaults(handler=clarify)

    hist = subparsers.add_parser("history", help="list versions and requests for an article")
    hist.add_argument("article")
    hist.set_defaults(handler=history)

    compare = subparsers.add_parser("diff", help="show Markdown changes between two preserved versions")
    compare.add_argument("article")
    compare.add_argument("before", type=int)
    compare.add_argument("after", type=int)
    compare.set_defaults(handler=diff)
