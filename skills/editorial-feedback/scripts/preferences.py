"""Project-scoped editorial rubrics and append-only assessments."""

import json
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS preference_rules (
    id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    approved_version INTEGER,
    approval TEXT,
    retired_version INTEGER,
    retirement TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS current_rule_text
    ON preference_rules(text) WHERE retired_version IS NULL;
CREATE TABLE IF NOT EXISTS preference_evidence (
    rule_id INTEGER NOT NULL REFERENCES preference_rules(id),
    revision_id INTEGER REFERENCES revisions(id),
    request_id INTEGER REFERENCES requests(id),
    CHECK(revision_id IS NOT NULL OR request_id IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS distinct_rule_evidence
    ON preference_evidence(rule_id, ifnull(revision_id,0), ifnull(request_id,0));
CREATE TABLE IF NOT EXISTS assessments (
    id INTEGER PRIMARY KEY,
    revision_id INTEGER NOT NULL REFERENCES revisions(id),
    rubric INTEGER NOT NULL,
    request_id INTEGER REFERENCES requests(id),
    ratings TEXT NOT NULL,
    score REAL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS distinct_assessments
    ON assessments(revision_id,rubric,ifnull(request_id,0),ratings);
"""


def latest_version(db):
    row = db.execute("""
        SELECT max(ifnull(retired_version,approved_version)) FROM preference_rules
    """).fetchone()
    return row[0] or 0


def resolve_version(db, requested):
    current = latest_version(db)
    if requested is None:
        return current
    if not 0 <= requested <= current:
        raise ValueError(f"Unknown rubric {requested}. Latest version: {current}")
    return requested


def active_rules(db, version):
    return db.execute("""
        SELECT * FROM preference_rules WHERE approved_version <= ?
          AND (retired_version IS NULL OR retired_version > ?) ORDER BY id
    """, (version, version)).fetchall()


def require_row(db, table, row_id):
    # Table names come only from fixed call sites.
    row = db.execute(f"SELECT * FROM {table} WHERE id=?", (row_id,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown {table} id: {row_id}")
    return row


def required_text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be nonempty text")
    return value.strip()


def rule_record(db, row):
    evidence = db.execute("""
        SELECT e.revision_id, e.request_id, coalesce(r.article,q.article) AS article
        FROM preference_evidence e
        LEFT JOIN revisions r ON r.id=e.revision_id
        LEFT JOIN requests q ON q.id=e.request_id
        WHERE e.rule_id=? ORDER BY e.rowid
    """, (row["id"],)).fetchall()
    return {**dict(row), "evidence": [dict(entry) for entry in evidence]}


def profile(db, args):
    version = resolve_version(db, args.rubric)
    active = [rule_record(db, row) for row in active_rules(db, version)]
    candidates = db.execute("""
        SELECT * FROM preference_rules WHERE approved_version IS NULL ORDER BY id
    """).fetchall()
    return {"rubric": version, "active": active,
            "current_candidates": [rule_record(db, row) for row in candidates]}


def propose(db, args):
    text = required_text(args.rule, "rule")
    if args.revision is None and args.request is None:
        raise ValueError("Provide the source with --revision or --request")
    revision = None
    if args.revision is not None:
        revision = require_row(db, "revisions", args.revision)
        if args.request is None and revision["kind"] != "user-edit":
            raise ValueError("Learning from text alone requires a user-edit; link the user's request otherwise")
    if args.request is not None:
        request = require_row(db, "requests", args.request)
        if revision is not None and revision["article"] != request["article"]:
            raise ValueError("The evidence revision and request belong to different articles")
    db.execute("INSERT OR IGNORE INTO preference_rules(text) VALUES(?)", (text,))
    row = db.execute("""
        SELECT * FROM preference_rules WHERE text=? AND retired_version IS NULL
    """, (text,)).fetchone()
    db.execute("""
        INSERT OR IGNORE INTO preference_evidence(rule_id, revision_id, request_id)
        VALUES(?,?,?)
    """, (row["id"], args.revision, args.request))
    return rule_record(db, row)


def set_rule_status(db, args):
    approval = required_text(args.confirmation, "confirmation")
    rule = require_row(db, "preference_rules", args.rule_id)
    if args.activate:
        if rule["retired_version"] is not None:
            raise ValueError("This rule was retired. Propose it again with current evidence.")
        if rule["approved_version"] is None:
            db.execute("UPDATE preference_rules SET approved_version=?, approval=? WHERE id=?",
                       (latest_version(db) + 1, approval, args.rule_id))
    else:
        if rule["approved_version"] is None:
            raise ValueError("Only an active rule can be retired")
        if rule["retired_version"] is None:
            db.execute("UPDATE preference_rules SET retired_version=?, retirement=? WHERE id=?",
                       (latest_version(db) + 1, approval, args.rule_id))
    return rule_record(db, require_row(db, "preference_rules", args.rule_id))


def read_ratings(path, rules):
    if path is None:
        data = []
    else:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, list):
        raise ValueError("Ratings must be a JSON list")
    expected = {row["id"] for row in rules}
    entries = {}
    for item in data:
        if not isinstance(item, dict) or set(item) != {"rule_id", "points", "evidence"}:
            raise ValueError("Each rating needs rule_id, points and evidence")
        key, points = item["rule_id"], item["points"]
        if type(key) is not int or key not in expected or key in entries:
            raise ValueError(f"Invalid or duplicate rule id: {key!r}")
        if points is not None and (type(points) is not int or points not in (0, 1, 2)):
            raise ValueError("Points must be 0, 1, 2 or null for an inapplicable rule")
        evidence = required_text(item["evidence"], "evidence")
        entries[key] = {"rule_id": key, "points": points, "evidence": evidence}
    missing = sorted(expected - entries.keys())
    if missing:
        raise ValueError(f"Ratings required for rules {missing}. Supply --ratings FILE.")
    return [entries[k] for k in sorted(entries)]


def assessment_record(row):
    record = dict(row)
    record["ratings"] = json.loads(row["ratings"])
    return record


def score(db, args):
    require_row(db, "revisions", args.revision_id)
    version = resolve_version(db, args.rubric)
    if args.request is not None:
        request = require_row(db, "requests", args.request)
        if request["revision_id"] != args.revision_id:
            raise ValueError("The request must target the revision being scored")
    ratings = read_ratings(args.ratings, active_rules(db, version))
    points = [r["points"] for r in ratings if r["points"] is not None]
    value = round(100 * sum(points) / (2 * len(points)), 1) if points else None
    serialized = json.dumps(ratings, ensure_ascii=False, separators=(",", ":"))
    identity = (args.revision_id, version, args.request, serialized)
    db.execute("""
        INSERT OR IGNORE INTO assessments (revision_id, rubric, request_id, ratings, score)
        VALUES(?,?,?,?,?)
    """, (*identity, value))
    row = db.execute("""
        SELECT * FROM assessments WHERE revision_id=? AND rubric=? AND request_id IS ?
        AND ratings=?
    """, identity).fetchone()
    return assessment_record(row)


def scores(db, args):
    require_row(db, "revisions", args.revision_id)
    if args.rubric is not None:
        resolve_version(db, args.rubric)
    records = db.execute("""
        SELECT a.*, q.reason AS request_reason, q.extent AS request_extent
        FROM assessments a LEFT JOIN requests q ON a.request_id=q.id
        WHERE a.revision_id=? AND (? IS NULL OR a.rubric=?) ORDER BY a.id
    """, (args.revision_id, args.rubric, args.rubric)).fetchall()
    return [assessment_record(row) for row in records]


def register(subparsers):
    parser = subparsers.add_parser("profile", help="Show rules active at a rubric version and pending candidates")
    parser.add_argument("--rubric", type=int)
    parser.set_defaults(handler=profile)

    parser = subparsers.add_parser("propose", help="Collect evidence for a preference")
    parser.add_argument("--rule", required=True)
    parser.add_argument("--revision", type=int)
    parser.add_argument("--request", type=int)
    parser.set_defaults(handler=propose)

    for cmd in ("approve", "retire"):
        parser = subparsers.add_parser(cmd, help=f"{cmd.capitalize()} a rule with the author's confirmation")
        parser.add_argument("rule_id", type=int)
        parser.add_argument("--confirmation", required=True)
        parser.set_defaults(handler=set_rule_status, activate=cmd == "approve")

    parser = subparsers.add_parser("score", help="Record a grounded assessment")
    parser.add_argument("revision_id", type=int)
    parser.add_argument("--rubric", type=int)
    parser.add_argument("--ratings", type=Path)
    parser.add_argument("--request", type=int, help="Reassess the targeted revision after this request")
    parser.set_defaults(handler=score)

    parser = subparsers.add_parser("scores", help="Read assessments without changing them")
    parser.add_argument("revision_id", type=int)
    parser.add_argument("--rubric", type=int)
    parser.set_defaults(handler=scores)
