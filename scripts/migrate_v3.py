#!/usr/bin/env python3
"""Explicit, offline V3 inventory/backfill. Never import app.db or app.main.

The default is a read-only JSON report on stdout. --apply first makes an
exclusive SQLite backup, then checks compatibility and applies one transaction.
See docs/v3-migration.md for the deliberately conservative legacy policy.
"""

from __future__ import annotations

import sys

# Reporting must not create model/package __pycache__ files either.
sys.dont_write_bytecode = True

import argparse
import copy
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


VERSION = "v3-legacy-content-and-manual-protection-v1"
SCHEMA_VERSION = "v3-m0-additive-schema"
PART_NAMESPACE = uuid.UUID("9861e710-4d09-53e1-9d14-a631418cdf28")
KNOWN_STATUSES = {"confirmed", "pending", "draft", "approved"}
NEW_TABLES = {
    "ai_operation", "ai_pricing", "job_run", "answer_recognition",
    "answer_evidence", "answer_verification", "migration_version", "audit_event",
}
# Names mirror M0; SQL types, nullability and defaults come only from models.py.
# Older-than-V2 missing baseline columns are reported, not silently guessed.
ADDITIVE_COLUMNS = {
    "document": {
        "publication_status", "revision", "created_by", "published_at", "withdrawn_at",
        "updated_at", "original_file_path", "source_ingest_job_id",
    },
    "page": {"cleaned_image_path"},
    "problem": {
        "source_key", "order_index", "content_json", "revision", "content_revision",
        "confirmed_content_revision", "field_meta_json", "updated_at", "deleted_at",
        "deleted_by", "merged_into_id",
    },
    "problem_image": {"sort_order"},
    "job": {
        "operation_id", "current_run_id", "problem_id", "retry_of_job_id", "queued_at",
        "started_at", "finished_at", "heartbeat_at", "stage_started_at", "work_unit_type",
        "work_units_total", "work_units_succeeded", "work_units_failed", "work_units_skipped",
    },
    "job_log": {"operation_id", "run_id", "event_type", "data_json"},
    "ai_usage_log": {
        "operation_id", "call_id", "run_id", "problem_id", "attempt_no", "request_started_at",
        "request_finished_at", "status", "http_status", "provider_request_id", "response_id",
        "record_kind", "usage_known", "usage_json", "pricing_snapshot", "billing_policy",
        "cost_currency", "estimated_cost", "debug_path", "parse_status", "application_status",
        "business_status", "operation_started_at", "operation_kind", "document_name",
        "problem_number", "prompt_version", "prompt_hash", "request_snapshot_json",
        "response_snapshot_json",
    },
}
ANSWER_FIELDS = ("answer", "steps", "thinking", "methods", "mistakes", "difficulty", "confidence")
PART_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class MigrationError(Exception):
    def __init__(self, code: str, detail: str, report: dict | None = None):
        super().__init__(detail)
        self.code = code
        self.report = report or {}


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def checksum() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _nonfinite(value: str) -> None:
    raise ValueError("non-finite JSON number")


def read_json(raw: Any) -> tuple[Any, str | None]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, None
    try:
        return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_nonfinite), None
    except (TypeError, ValueError, RecursionError):
        return None, "invalid, duplicate-key or non-finite JSON; original retained"


def is_empty(raw: Any, parsed: Any, error: str | None) -> bool:
    return error is None and (parsed is None or parsed == {})


def blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _model_metadata():
    # models is pure declarations. In particular, importing db would create its
    # configured data directory and register WAL/key-migration behavior.
    api = str(Path(__file__).resolve().parents[1] / "apps" / "api")
    if api not in sys.path:
        sys.path.insert(0, api)
    from app.models import Base

    return Base.metadata


def _affinity(declared: str) -> str:
    value = declared.upper()
    if "INT" in value:
        return "INTEGER"
    if any(part in value for part in ("CHAR", "CLOB", "TEXT")):
        return "TEXT"
    if "BLOB" in value or not value:
        return "BLOB"
    if any(part in value for part in ("REAL", "FLOA", "DOUB")):
        return "REAL"
    return "NUMERIC"


@dataclass
class Snapshot:
    objects: dict[tuple[str, str], tuple]
    columns: dict[str, list[tuple]]
    foreign_keys: dict[str, list[tuple]]
    rows: dict[str, list[tuple]]
    pragmas: dict[str, int]

    def records(self, table: str) -> list[dict]:
        names = [column[1] for column in self.columns.get(table, [])]
        return [dict(zip(names, row)) for row in self.rows.get(table, [])]


def _row_key(row: tuple) -> str:
    # Typed encoding avoids conflating SQL NULL / text / BLOB / numeric values.
    return json_text([
        [type(value).__name__, value.hex() if isinstance(value, bytes) else value]
        for value in row
    ])


def _rows_digest(rows: list[tuple]) -> str:
    digest = hashlib.sha256()
    for value in sorted(_row_key(row) for row in rows):
        digest.update(value.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def snapshot(conn: sqlite3.Connection) -> Snapshot:
    objects = {
        (row[0], row[1]): tuple(row)
        for row in conn.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_schema "
            "WHERE name NOT LIKE 'sqlite_%' OR "
            "(type='table' AND name IN ('sqlite_sequence','sqlite_stat1','sqlite_stat4')) "
            "ORDER BY type, name"
        )
    }
    columns, foreign_keys, rows = {}, {}, {}
    for kind, name in objects:
        if kind != "table":
            continue
        columns[name] = [tuple(row) for row in conn.execute(f"PRAGMA table_info({q(name)})")]
        foreign_keys[name] = [tuple(row) for row in conn.execute(f"PRAGMA foreign_key_list({q(name)})")]
        names = ", ".join(q(column[1]) for column in columns[name])
        rows[name] = [tuple(row) for row in conn.execute(f"SELECT {names} FROM {q(name)}")]
    pragmas = {name: conn.execute(f"PRAGMA {name}").fetchone()[0] for name in ("user_version", "application_id")}
    return Snapshot(objects, columns, foreign_keys, rows, pragmas)


def snapshot_digest(value: Snapshot) -> str:
    return hashlib.sha256(json_text({
        "objects": sorted(value.objects.values()),
        "columns": value.columns,
        "foreign_keys": value.foreign_keys,
        "rows": {name: _rows_digest(rows) for name, rows in value.rows.items()},
        "pragmas": value.pragmas,
    }).encode("utf-8")).hexdigest()


def identity_inventory(value: Snapshot) -> dict:
    result = {}
    for name, columns in value.columns.items():
        indices = [i for i, column in sorted(enumerate(columns), key=lambda pair: pair[1][5]) if column[5]]
        result[name] = {
            "count": len(value.rows[name]),
            "primary_key_columns": [columns[index][1] for index in indices],
            "primary_key_sha256": _rows_digest([tuple(row[index] for index in indices) for row in value.rows[name]]),
        }
    return result


@dataclass
class Change:
    table: str
    row_id: str
    values: dict


@dataclass
class Plan:
    report: dict
    ddl: list[str] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    preimages: dict = field(default_factory=lambda: {"analysis": {}, "problem_status": {}, "document_publication": {}})


def schema_plan(value: Snapshot) -> tuple[dict, list[str]]:
    from sqlalchemy import JSON
    from sqlalchemy.dialects.sqlite import dialect
    from sqlalchemy.schema import CreateColumn, CreateIndex, CreateTable

    metadata = _model_metadata()
    bind = dialect()
    errors, ddl, tables, columns, indices = [], [], [], {}, []
    if value.rows and not {"document", "problem"}.issubset(value.rows):
        errors.append("Not a supported V2/M0 database: document and problem tables are required.")
    for table in metadata.sorted_tables:
        if table.name not in value.columns:
            tables.append(table.name)
            ddl.append(str(CreateTable(table).compile(dialect=bind)))
            existing = set(table.c.keys())
        else:
            actual = {column[1]: column for column in value.columns[table.name]}
            existing = set(actual)
            actual_pk = [column[1] for column in sorted(actual.values(), key=lambda item: item[5]) if column[5]]
            if actual_pk != [column.name for column in table.primary_key]:
                errors.append(f"{table.name}: primary key differs from M0; no rebuild attempted.")
            for column in table.c:
                if column.name in actual:
                    expected = str(column.type.compile(dialect=bind))
                    actual_affinity = _affinity(actual[column.name][2])
                    compatible_json = isinstance(column.type, JSON) and actual_affinity in {"TEXT", "NUMERIC"}
                    if actual_affinity != _affinity(expected) and not compatible_json:
                        errors.append(f"{table.name}.{column.name}: incompatible SQLite type affinity.")
                elif column.name in ADDITIVE_COLUMNS.get(table.name, set()):
                    columns.setdefault(table.name, []).append(column.name)
                    ddl.append(f"ALTER TABLE {q(table.name)} ADD COLUMN " + str(CreateColumn(column).compile(dialect=bind)))
                    existing.add(column.name)
                else:
                    errors.append(f"{table.name}.{column.name}: missing baseline column; upgrade requires separate review.")
        for index in sorted(table.indexes, key=lambda item: item.name):
            prior = value.objects.get(("index", index.name))
            if prior:
                if prior[2] != table.name:
                    errors.append(f"Index {index.name} belongs to a different table.")
                continue  # Existing user indexes are never replaced.
            if all(column.name in existing for column in index.columns):
                indices.append(index.name)
                ddl.append(str(CreateIndex(index).compile(dialect=bind)))
    job = {column[1]: column for column in value.columns.get("job", [])}
    not_null = bool(job.get("document_id", (None, None, None, 0))[3])
    return {
        "compatible": not errors, "errors": errors, "add_tables": tables,
        "add_columns": columns, "add_indexes": indices,
        "legacy_job_document_id_not_null": not_null,
        "job_foreign_keys": value.foreign_keys.get("job", []),
        "job_rebuild": False,
        "job_compatibility_note": (
            "Legacy NOT NULL/FK retained. This round's worker creates/associates a Document "
            "before a Job; genuinely document-less Jobs require a separately verified migration."
            if not_null else "Job.document_id is nullable; existing values/FKs are retained."
        ),
    }, ddl


def _number_key(number: Any) -> str | None:
    if isinstance(number, bool) or not isinstance(number, (str, int)):
        return None
    text = str(number).strip()
    if not text:
        return None
    # Only an exact decimal label's common printed brackets are equivalent.
    match = re.fullmatch(r"[（(]([0-9]+)[)）]", text)
    return match[1] if match else text


def _part_id(problem_id: str, number: str) -> str:
    return "legacy_" + uuid.uuid5(PART_NAMESPACE, problem_id + "\0" + number).hex


def _review(report: dict, code: str, **detail) -> None:
    report["manual_review"].append({"code": code, **detail})


def identify_parts(parts: Any, problem_id: str, report: dict, location: str, known: list[dict] | None = None) -> tuple[Any, bool]:
    """Add identities only to unambiguous explicit records, never by position."""
    if parts == []:
        return parts, True
    reason = None
    if not isinstance(parts, list) or any(not isinstance(part, dict) for part in parts):
        reason = "parts must be an explicit list of objects"
    else:
        numbers = [_number_key(part.get("number")) for part in parts]
        ids = [part.get("part_id") for part in parts if "part_id" in part]
        if any(not isinstance(part_id, str) or not PART_ID_RE.fullmatch(part_id) for part_id in ids):
            reason = "invalid existing part_id (retained)"
        elif len(set(ids)) != len(ids):
            reason = "duplicate part_id"
        elif len(set(number for number in numbers if number is not None)) != sum(number is not None for number in numbers):
            reason = "duplicate printed part number"
        elif any("part_id" not in part and number is None for part, number in zip(parts, numbers)):
            reason = "missing part_id and printed number; array position is not identity"
    if reason:
        _review(report, "ambiguous_parts", problem_id=problem_id, location=location, reason=reason)
        return copy.deepcopy(parts), False
    result = copy.deepcopy(parts)
    lookup: dict[str, list[str]] = defaultdict(list)
    if known is not None:
        for part in known:
            number = _number_key(part.get("number"))
            if number is not None and isinstance(part.get("part_id"), str):
                lookup[number].append(part["part_id"])
    for part in result:
        if "part_id" in part:
            continue
        number = _number_key(part.get("number"))
        if known is not None and len(lookup.get(number, [])) != 1:
            _review(report, "unmatched_analysis_part", problem_id=problem_id, location=location, number=part.get("number"))
            return copy.deepcopy(parts), False
        part["part_id"] = lookup[number][0] if known is not None else _part_id(problem_id, number)
    if len({part["part_id"] for part in result}) != len(result):
        _review(report, "ambiguous_parts", problem_id=problem_id, location=location, reason="assigned identity conflicts with an existing part_id; original retained")
        return copy.deepcopy(parts), False
    # Existing IDs win, but they cannot justify linking to a different content ID.
    if known is not None:
        content_ids = {part.get("part_id") for part in known}
        if any(part["part_id"] not in content_ids for part in result):
            _review(report, "unmatched_analysis_part", problem_id=problem_id, location=location, reason="existing ID not in content; retained")
            return copy.deepcopy(parts), False
    return result, True


def _add_legacy_aliases(payload: dict) -> dict:
    result = copy.deepcopy(payload)
    for old, new in (("thinking_path", "thinking"), ("common_mistakes", "mistakes")):
        if old in result and new not in result:
            expected = str if old == "thinking_path" else list
            if isinstance(result[old], expected):
                result[new] = copy.deepcopy(result[old])
    if "knowledge" not in result and isinstance(result.get("knowledge_points"), list):
        if all(isinstance(point, str) for point in result["knowledge_points"]):
            result["knowledge"] = {"direct": copy.deepcopy(result["knowledge_points"])}
    return result


def _answer_paths(payload: dict, prefix: str = "") -> set[str]:
    paths = {prefix + name for name in ANSWER_FIELDS if name in payload and (not prefix or name != "confidence")}
    knowledge = payload.get("knowledge")
    if isinstance(knowledge, dict):
        paths.update(prefix + "knowledge." + name for name in ("direct", "prerequisites") if name in knowledge)
    if "knowledge_points" in payload:
        paths.add(prefix + "knowledge.direct")
    if "thinking_path" in payload:
        paths.add(prefix + "thinking")
    if "common_mistakes" in payload:
        paths.add(prefix + "mistakes")
    return paths


def _unlocked_descendants(meta: dict, path: str) -> list[str]:
    if path.startswith("parts/"):
        return []
    return [
        child for child, item in meta.items()
        if child.startswith("parts/") and child.split("/", 2)[-1] == path
        and (item.get("locked") if isinstance(item, dict) else item) is not True
    ]


def _has_metadata_ancestor(meta: dict, path: str) -> bool:
    # Any existing entry is explicit, including false and partially populated
    # metadata. A module-level unlock must not become a new nested legacy lock.
    module = path.split("/", 2)[-1] if path.startswith("parts/") else path
    candidates = {path, module, module.split(".")[0]}
    if path.startswith("parts/"):
        candidates.add(path.rsplit("/", 1)[0])
    return any(candidate in meta for candidate in candidates) or bool(_unlocked_descendants(meta, path))


def _legacy_manual(problem: dict, content: Any, content_error: str | None, columns: set[str]) -> bool:
    if problem.get("analysis_source") != "manual" or content_error:
        return False
    if "content_revision" not in columns:
        return True  # A pre-M0 schema cannot contain a conforming V3 edit.
    source = problem.get("source_key")
    # Positive V3 evidence is never reclassified merely because source=manual.
    if not blank(source) and not str(source).startswith("legacy:"):
        return False
    revisions = [problem.get(name) for name in ("revision", "content_revision")]
    if any(value is not None and (not isinstance(value, int) or isinstance(value, bool) or value != 1) for value in revisions) or problem.get("confirmed_content_revision") is not None:
        return False
    legacy = content.get("legacy_snapshot") if isinstance(content, dict) else None
    return content in (None, {}) or (isinstance(legacy, dict) and legacy.get("migration_version") == VERSION)


def _foreign_key_violations(conn: sqlite3.Connection) -> list[list]:
    return sorted([list(row) for row in conn.execute("PRAGMA foreign_key_check")], key=json_text)


def build_plan(conn: sqlite3.Connection, before: Snapshot, db: Path, *, mode: str) -> Plan:
    schema, ddl = schema_plan(before)
    documents = {row["id"]: row for row in before.records("document") if "id" in row}
    problems = [row for row in before.records("problem") if "id" in row]
    solutions = defaultdict(list)
    for row in before.records("solution"):
        solutions[row.get("problem_id")].append(row)
    versions = {row["version"]: row for row in before.records("migration_version") if "version" in row}
    existing_version = versions.get(VERSION)
    statuses = Counter(row.get("status") for row in problems)
    report = {
        "migration_version": VERSION, "mode": mode, "database": str(db),
        "already_applied": existing_version is not None,
        "policy": {
            "publication_authority": "explicit Document.publication_status only",
            "ambiguous_legacy_publication": "draft; teacher review required",
            "not_publication_evidence": ["age/24h", "confirmed", "approved", "analysis_source", "review_status", "Job done/review"],
            "part_identity": "existing ID or unique explicit printed label; never array position",
            "key_migration": False, "job_rebuild": False,
        },
        "schema": schema, "counts_before": {name: len(rows) for name, rows in before.rows.items()},
        "identity_before": identity_inventory(before),
        "legacy_problem_status_counts": {name: statuses.get(name, 0) for name in sorted(KNOWN_STATUSES)},
        "ambiguous_old_confirmed_problem_ids": [row["id"] for row in problems if row.get("status") == "confirmed" and documents.get(row.get("document_id"), {}).get("publication_status") != "published"],
        "confirmed_with_explicit_v3_publication_count": sum(row.get("status") == "confirmed" and documents.get(row.get("document_id"), {}).get("publication_status") == "published" for row in problems),
        "tag_status_counts": dict(Counter(row.get("status") for row in before.records("tag"))),
        "other_problem_status_counts": {str(name): count for name, count in statuses.items() if name not in KNOWN_STATUSES},
        "publication": {"explicit_published": [], "unknown_publication_basis": [], "draft_document_ids": []},
        "inventory": {"locks": [], "assets": {}, "associations": {}, "duplicate_numbers": [], "duplicate_source_keys": []},
        "manual_review": [],
        "planned_changes": {"document_draft_defaults": [], "problem_status_mirrors": [], "source_keys": [], "content_json": [], "analysis_solutions": [], "historical_locks": []},
        "backup": None,
    }
    plan = Plan(report, ddl)
    if existing_version and existing_version.get("checksum") != checksum():
        schema["errors"].append("Applied data version has a different/unknown checksum; do not rerun an altered migration.")
        schema["compatible"] = False
    if existing_version and (schema["add_tables"] or schema["add_columns"]):
        schema["errors"].append("Applied data version exists but required schema is missing; manual review required.")
        schema["compatible"] = False
    if not schema["compatible"]:
        report.update(planned_row_updates=0, planned_schema_statements=0, planned_audit_versions=[])
        _review(report, "incompatible_schema", reason="Inventory/backfill stopped before interpreting unsupported rows.")
        return plan
    jobs_by_doc, problems_by_doc, events_by_doc = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in before.records("job"):
        jobs_by_doc[row.get("document_id")].append({"id": row["id"], "kind": row.get("job_kind"), "status": row.get("status")})
    for row in problems:
        problems_by_doc[row.get("document_id")].append(row)
    for row in before.records("audit_event"):
        if row.get("action") in {"document.publish", "workflow.publish"}:
            events_by_doc[row.get("document_id")].append(row["id"])
    for document_id, document in documents.items():
        status = document.get("publication_status")
        if status == "published":
            report["publication"]["explicit_published"].append({
                "document_id": document_id, "basis": "existing V3 publication_status=published",
                "published_at": document.get("published_at"), "audit_event_ids": events_by_doc[document_id],
            })
        else:
            report["publication"]["draft_document_ids"].append(document_id)
            old = [row for row in problems_by_doc[document_id] if row.get("status") in {"confirmed", "approved"}]
            if old or status not in (None, "", "draft"):
                entry = {"document_id": document_id, "problem_ids": [row["id"] for row in old], "old_statuses": sorted({row["status"] for row in old}), "source_jobs": jobs_by_doc[document_id], "existing_document_status": status, "reason": "No current explicit V3 published fact; old status/job/age is not evidence."}
                report["publication"]["unknown_publication_basis"].append(entry)
                _review(report, "unknown_publication_basis", **entry)
            if status not in (None, "", "draft"):
                _review(report, "invalid_document_publication_status", document_id=document_id, value=status)
            if status != "draft" and not existing_version:
                plan.changes.append(Change("document", document_id, {"publication_status": "draft"}))
                plan.preimages["document_publication"][document_id] = status
                report["planned_changes"]["document_draft_defaults"].append(document_id)

    duplicate_numbers, duplicate_sources = defaultdict(list), defaultdict(list)
    invalid_analysis, conflicting_analysis, legacy_ai_ids = [], [], []
    for problem in problems:
        problem_id = problem["id"]
        number = _number_key(problem.get("number"))
        if number is not None:
            duplicate_numbers[(problem.get("document_id"), problem.get("section"), number)].append(problem_id)
        if problem.get("source_key"):
            duplicate_sources[(problem.get("document_id"), problem["source_key"])].append(problem_id)
        changes = {}
        content, content_error = read_json(problem.get("content_json"))
        meta, meta_error = read_json(problem.get("field_meta_json"))
        legacy_manual = _legacy_manual(problem, content, content_error, {column[1] for column in before.columns["problem"]})
        lock_info = {"problem_id": problem_id, "legacy_manual_candidate": legacy_manual, "locked_paths": [], "explicit_unlocked_paths": [], "planned_history_locks": []}
        if isinstance(meta, dict):
            for path, item in meta.items():
                locked = item.get("locked") if isinstance(item, dict) else item
                if locked is True:
                    lock_info["locked_paths"].append(path)
                elif locked is False:
                    lock_info["explicit_unlocked_paths"].append(path)
        report["inventory"]["locks"].append(lock_info)
        if problem.get("analysis_source") == "manual" and not legacy_manual and (meta is None or meta == {}):
            _review(report, "manual_without_metadata_not_auto_locked", problem_id=problem_id, reason="V3/uncertain provenance: not reclassified as historical manual. Teacher should review explicit locks.")
        for error, location in ((content_error, "content_json"), (meta_error, "field_meta_json")):
            if error:
                _review(report, "invalid_json", problem_id=problem_id, location=location, reason=error)
        if content is not None and not isinstance(content, dict) and not content_error:
            _review(report, "invalid_content_shape", problem_id=problem_id, reason="non-object content retained")
        if meta is not None and not isinstance(meta, dict) and not meta_error:
            _review(report, "invalid_field_meta_shape", problem_id=problem_id, reason="non-object metadata retained; no locks added")
        analysis_rows = [row for row in solutions[problem_id] if row.get("kind") == "analysis"]
        legacy_ai_ids.extend(row["id"] for row in solutions[problem_id] if row.get("kind") == "ai")
        payloads = []
        for row in analysis_rows:
            payload, error = read_json(row.get("latex"))
            if error or not isinstance(payload, dict):
                entry = {"problem_id": problem_id, "solution_id": row["id"], "reason": error or "analysis is not a JSON object"}
                invalid_analysis.append(entry)
                _review(report, "invalid_analysis_json", **entry)
            else:
                payloads.append((row, payload))
        if len(analysis_rows) > 1:
            entry = {"problem_id": problem_id, "solution_ids": [row["id"] for row in analysis_rows]}
            conflicting_analysis.append(entry)
            _review(report, "multiple_analysis_records", **entry, reason="No canonical winner selected; all rows/parts retained.")

        new_content = copy.deepcopy(content) if isinstance(content, dict) else None
        if is_empty(problem.get("content_json"), content, content_error):
            raw_latex, raw_text = problem.get("stem_latex"), problem.get("stem_text")
            explicit_mode = problem.get("text_mode")
            mode_value = explicit_mode if explicit_mode in {"latex", "plain"} else "plain" if problem.get("subject") == "english" else "latex"
            # Legacy rendering/generation consumed stem_latex even for English;
            # stem_text may be a shortened/normalized search derivative.
            stem = raw_latex if raw_latex else raw_text or ""
            new_content = {
                "schema_version": 1, "stem": stem, "text_mode": mode_value,
                "legacy_snapshot": {"migration_version": VERSION, "stem_latex": raw_latex, "stem_text": raw_text},
            }
            if explicit_mode not in (None, "", "latex", "plain"):
                new_content["legacy_snapshot"]["text_mode"] = explicit_mode
                _review(report, "unknown_text_mode", problem_id=problem_id, value=explicit_mode)
            if not stem or (isinstance(stem, str) and not stem.strip()):
                _review(report, "missing_stem", problem_id=problem_id, reason="No stem fabricated or confirmation inferred.")
        content_parts = None
        content_parts_ok = True
        if new_content is not None:
            # sub_questions is a known old explicit extraction shape. Keep the
            # original key and every unknown part attribute as well as the alias.
            old_parts = new_content.get("parts", new_content.get("sub_questions"))
            if "parts" in new_content or "sub_questions" in new_content:
                content_parts, content_parts_ok = identify_parts(old_parts, problem_id, report, "content.parts")
                if content_parts_ok:
                    new_content["parts"] = content_parts
        if len(analysis_rows) == 1 and len(payloads) == 1:
            row, payload = payloads[0]
            updated = _add_legacy_aliases(payload) if legacy_manual or blank(problem.get("source_key")) else copy.deepcopy(payload)
            if "parts" in payload:
                parts, parts_ok = identify_parts(payload["parts"], problem_id, report, f"solution/{row['id']}/parts", content_parts if content_parts is not None and content_parts_ok else None)
                if not content_parts_ok:
                    parts_ok = False
                if parts_ok:
                    updated["parts"] = [_add_legacy_aliases(part) for part in parts] if isinstance(parts, list) and (legacy_manual or blank(problem.get("source_key"))) else parts
                    if content_parts is None and new_content is not None and isinstance(parts, list):
                        # Numbered solution parts identify historical answer
                        # blocks, NOT missing question text. Only copy explicit
                        # content fields; missing stems remain missing and flagged.
                        new_content["parts"] = []
                        for part in parts:
                            content_part = {key: copy.deepcopy(part[key]) for key in ("part_id", "number", "stem", "options", "title") if key in part}
                            if not part.get("stem"):
                                _review(report, "missing_part_stem", problem_id=problem_id, part_id=part["part_id"], reason="Historical solution label is not question text; teacher verification required.")
                            new_content["parts"].append(content_part)
                else:
                    # Even additive aliases must not normalize an ambiguous
                    # analysis record and imply it was resolved.
                    updated = payload
            if updated != payload and not existing_version:
                plan.changes.append(Change("solution", row["id"], {"latex": json_text(updated)}))
                plan.preimages["analysis"][row["id"]] = row["latex"]
                report["planned_changes"]["analysis_solutions"].append(row["id"])
            payloads = [(row, updated)]
        if new_content is not None and new_content != content and not existing_version:
            changes["content_json"] = json_text(new_content)
            report["planned_changes"]["content_json"].append(problem_id)
        if blank(problem.get("source_key")) and not existing_version:
            changes["source_key"] = "legacy:" + problem_id
            report["planned_changes"]["source_keys"].append(problem_id)
        document = documents.get(problem.get("document_id"), {})
        expected_status = "confirmed" if document.get("publication_status") == "published" else "draft"
        if problem.get("status") in KNOWN_STATUSES and problem["status"] != expected_status and not existing_version:
            changes["status"] = expected_status
            plan.preimages["problem_status"][problem_id] = problem["status"]
            report["planned_changes"]["problem_status_mirrors"].append({"problem_id": problem_id, "from": problem["status"], "to": expected_status})
        if legacy_manual and not meta_error and (meta is None or isinstance(meta, dict)) and not existing_version:
            updated_meta = copy.deepcopy(meta) if meta else {}
            paths = set()
            protection_payloads = list(payloads)
            for old_ai in (row for row in solutions[problem_id] if row.get("kind") == "ai"):
                old_payload, error = read_json(old_ai.get("latex"))
                if error or not isinstance(old_payload, dict):
                    _review(report, "legacy_ai_requires_review", problem_id=problem_id, solution_id=old_ai["id"], reason="Read-only legacy AI payload cannot be interpreted safely; no data replaced.")
                else:
                    protection_payloads.append((old_ai, old_payload))
                    if old_payload.get("parts"):
                        _review(report, "legacy_ai_parts_read_only", problem_id=problem_id, solution_id=old_ai["id"], reason="Historical fields protected where identifiable; old AI parts are retained, not promoted into a canonical analysis.")
            for _row, payload in protection_payloads:
                paths.update(_answer_paths(payload))
                parts = payload.get("parts")
                if isinstance(parts, list):
                    for part in parts:
                        if isinstance(part, dict) and isinstance(part.get("part_id"), str) and PART_ID_RE.fullmatch(part["part_id"]):
                            paths.update(_answer_paths(part, "parts/" + part["part_id"] + "/"))
                        elif isinstance(part, dict):
                            # A root module lock covers unidentified historical
                            # parts without manufacturing an identity for them.
                            paths.update(_answer_paths(part))
            if any(row.get("kind") == "reference" and row.get("latex") for row in solutions[problem_id]):
                paths.add("answer")
            for path in sorted(paths):
                if _has_metadata_ancestor(meta or {}, path):
                    descendants = _unlocked_descendants(meta or {}, path)
                    if descendants:
                        _review(report, "history_module_lock_not_added", problem_id=problem_id, path=path, existing_descendant_paths=descendants, reason="A new module lock would indirectly override an existing small-question unlock/metadata; teacher review required.")
                    continue
                updated_meta[path] = {"version": 0, "source": "legacy_manual", "locked": True, "locked_at": utc_iso(), "locked_by": "migration:" + VERSION, "legacy_manual_protection": True}
                lock_info["planned_history_locks"].append(path)
            if updated_meta != (meta or {}):
                changes["field_meta_json"] = json_text(updated_meta)
                report["planned_changes"]["historical_locks"].append({"problem_id": problem_id, "paths": lock_info["planned_history_locks"]})
        if changes:
            plan.changes.append(Change("problem", problem_id, changes))
        if problem.get("status") not in KNOWN_STATUSES:
            _review(report, "unknown_problem_status", problem_id=problem_id, value=problem.get("status"), reason="Unknown/deletion status retained; visibility remains Document-authoritative.")

    for (document_id, section, number), ids in duplicate_numbers.items():
        if len(ids) > 1:
            entry = {"document_id": document_id, "section": section, "number": number, "problem_ids": ids}
            report["inventory"]["duplicate_numbers"].append(entry)
            _review(report, "duplicate_problem_number", **entry)
    for (document_id, source_key), ids in duplicate_sources.items():
        if len(ids) > 1:
            entry = {"document_id": document_id, "source_key": source_key, "problem_ids": ids}
            report["inventory"]["duplicate_source_keys"].append(entry)
            _review(report, "duplicate_source_key", **entry)
    report["inventory"]["solutions"] = {
        "kind_counts": dict(Counter(row.get("kind") for row in before.records("solution"))),
        "invalid_analysis": invalid_analysis, "multiple_analysis": conflicting_analysis,
        "legacy_ai_ids_read_only": legacy_ai_ids,
        "references_preserved": [row["id"] for row in before.records("solution") if row.get("kind") == "reference"],
    }
    report["inventory"]["assets"] = {
        "original_files": [{"document_id": row["id"], "original_file_path": row.get("original_file_path"), "source_ingest_job_id": row.get("source_ingest_job_id"), "source_name_is_not_path_evidence": True} for row in documents.values()],
        "missing_original_document_ids": [row["id"] for row in documents.values() if blank(row.get("original_file_path"))],
        "pages": [{key: row.get(key) for key in ("id", "document_id", "image_path", "cleaned_image_path")} for row in before.records("page")],
        "problem_images": [{key: row.get(key) for key in ("id", "problem_id", "region_id", "image_path", "sort_order")} for row in before.records("problem_image")],
        "answer_evidence": [{key: row.get(key) for key in ("id", "document_id", "problem_id", "image_path")} for row in before.records("answer_evidence")],
        "filesystem_checked": False, "note": "Recorded paths only. No media read/move/repair; missing historical originals need a separate file inventory and access-control review.",
    }
    ids_by_table = {name: {row.get("id") for row in before.records(name)} for name in before.rows}
    dangling = []
    # Also check application relationships which deliberately have no DB FK.
    logical_refs = {
        "problem": {"document_id": "document", "merged_into_id": "problem"},
        "page": {"document_id": "document"}, "problem_image": {"problem_id": "problem", "region_id": "region"},
        "user_wrong_problem": {"user_id": "user", "problem_id": "problem"},
        "solution": {"problem_id": "problem"}, "review": {"problem_id": "problem"},
        "region": {"document_id": "document", "page_id": "page", "problem_id": "problem"},
        "mark": {"problem_id": "problem", "solution_id": "solution", "region_id": "region"},
        "job": {"document_id": "document", "problem_id": "problem", "parent_job_id": "job", "operation_id": "ai_operation", "current_run_id": "job_run"},
    }
    for table, references in logical_refs.items():
        for row in before.records(table):
            for column, target in references.items():
                reference = row.get(column)
                if reference is not None and reference not in ids_by_table.get(target, set()):
                    dangling.append({"table": table, "id": row["id"], "column": column, "value": reference, "target": target})
    report["inventory"]["associations"] = {
        "wrong_problem_links": [{"id": row["id"], "user_id": row.get("user_id"), "problem_id": row.get("problem_id"), "has_note": bool(row.get("note"))} for row in before.records("user_wrong_problem")],
        "notes_count": sum(bool(row.get("note")) for row in before.records("user_wrong_problem")),
        "problem_tag_links": [{key: row.get(key) for key in ("problem_id", "tag_id")} for row in before.records("problem_tag")],
        "relation_counts": {name: len(before.rows.get(name, [])) for name in ("user_wrong_problem", "problem_tag", "solution", "review", "region", "mark")},
        "foreign_key_violations": _foreign_key_violations(conn), "logical_dangling_refs": dangling,
        "deleted_problem_ids": [row["id"] for row in problems if row.get("deleted_at")],
        "merged_problem_ids": [{"id": row["id"], "merged_into_id": row["merged_into_id"]} for row in problems if row.get("merged_into_id")],
    }
    if dangling or report["inventory"]["associations"]["foreign_key_violations"]:
        _review(report, "dangling_references", reason="Reported only; no IDs/references deleted or repaired.")
    report["planned_row_updates"] = len(plan.changes)
    report["planned_schema_statements"] = 0 if existing_version else len(ddl)
    report["planned_audit_versions"] = [] if existing_version else ([SCHEMA_VERSION] if SCHEMA_VERSION not in versions else []) + [VERSION]
    return plan


def resolve_database(path: Path) -> Path:
    try:
        resolved = path.expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise MigrationError("database_not_found", "--db must name an existing SQLite file; no database is created.") from error
    if not resolved.is_file():
        raise MigrationError("invalid_database_path", "--db must name a regular SQLite file.")
    return resolved


def readonly_connection(db: Path, *, strict_no_files: bool, timeout: float = 5) -> sqlite3.Connection:
    uri = db.as_uri() + "?mode=ro"
    if strict_no_files:
        # A normal WAL reader may write read marks to -shm, even with mode=ro.
        # immutable ignores WAL, so it is safe ONLY if no WAL frames exist.
        with db.open("rb") as source:
            header = source.read(100)
        wal = Path(str(db) + "-wal")
        journal = Path(str(db) + "-journal")
        if wal.exists() and wal.stat().st_size > 0:
            raise MigrationError("readonly_wal_checkpoint_required", "Dry-run refuses a nonempty WAL to avoid writing -shm or ignoring committed frames. Stop API/workers and ask the database owner to checkpoint, then retry; --apply backups include WAL.")
        if journal.exists() and journal.stat().st_size > 0:
            raise MigrationError("readonly_journal_recovery_required", "Dry-run cannot recover a pending rollback journal. Database owner must verify/recover it first.")
        if len(header) > 19 and header[18:20] == b"\x02\x02":
            uri += "&immutable=1"
    conn = sqlite3.connect(uri, uri=True, timeout=timeout, isolation_level=None)
    conn.execute("PRAGMA query_only=ON")
    return conn


def inventory(db: Path, timeout: float = 5) -> dict:
    conn = readonly_connection(db, strict_no_files=True, timeout=timeout)
    try:
        conn.execute("BEGIN")
        before = snapshot(conn)
        report = build_plan(conn, before, db, mode="dry-run").report
        report["status"] = "already_applied" if report["already_applied"] else "preview"
        return report
    finally:
        conn.close()


def make_backup(db: Path, destination: Path | None, timeout: float) -> dict:
    if destination is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        destination = db.with_name(db.name + f".v3-{stamp}-{uuid.uuid4().hex[:8]}.backup.sqlite")
    destination = destination.expanduser().absolute()
    try:
        destination = destination.parent.resolve(strict=True) / destination.name
    except OSError as error:
        raise MigrationError("backup_path_unavailable", "Backup parent must already exist; no directories are created.") from error
    if destination == db or destination in {Path(str(db) + suffix) for suffix in ("-wal", "-shm", "-journal")}:
        raise MigrationError("unsafe_backup_path", "Backup must not be the source database or a SQLite sidecar.")
    if any(os.path.lexists(str(destination) + suffix) for suffix in ("-wal", "-shm", "-journal")):
        raise MigrationError("backup_sidecar_exists", "Backup destination has existing SQLite sidecars; no files are overwritten.")
    try:
        descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as error:
        raise MigrationError("backup_exists", "Backup path already exists (including symlinks); nothing is overwritten.") from error
    except OSError as error:
        raise MigrationError("backup_path_unavailable", "Backup parent must already exist and be writable; no directories are created.") from error
    created_stat = os.fstat(descriptor)
    os.close(descriptor)
    source = target = None
    try:
        source = readonly_connection(db, strict_no_files=False, timeout=timeout)
        target = sqlite3.connect(destination, isolation_level=None)
        deadline = time.monotonic() + timeout

        def progress(_status: int, _remaining: int, _total: int) -> None:
            if time.monotonic() > deadline:
                raise MigrationError("backup_timeout", "Consistent backup timed out; source data was not migrated.")

        source.backup(target, pages=256, progress=progress, sleep=0.01)
        checks = [row[0] for row in target.execute("PRAGMA quick_check")]
        if checks != ["ok"]:
            raise MigrationError("backup_integrity_failed", "Backup failed SQLite quick_check; source data was not migrated.")
        target.close()
        target = None
        # An exclusive pathname cannot follow an existing symlink/hardlink.
        current = destination.lstat()
        if (current.st_dev, current.st_ino) != (created_stat.st_dev, created_stat.st_ino):
            raise MigrationError("backup_path_changed", "Backup pathname changed during backup; source data was not migrated.")
        digest = hashlib.sha256()
        with destination.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return {"path": str(destination), "sha256": digest.hexdigest(), "method": "sqlite3.Connection.backup", "quick_check": "ok", "created_at": utc_iso()}
    except BaseException:
        if target is not None:
            target.close()
            target = None
        # Remove only the incomplete file this invocation exclusively created.
        if os.path.lexists(destination):
            current = destination.lstat()
            if (current.st_dev, current.st_ino) == (created_stat.st_dev, created_stat.st_ino):
                destination.unlink()
        raise
    finally:
        if target is not None:
            target.close()
        if source is not None:
            source.close()


def assert_preserved(before: Snapshot, after: Snapshot, changes: list[Change], added_versions: list[str]) -> None:
    """Validate every old column/row, index, trigger and FK, not just row counts."""
    changes_by_table = defaultdict(dict)
    for change in changes:
        changes_by_table[change.table][change.row_id] = change.values
    if before.pragmas != after.pragmas:
        raise MigrationError("preservation_failed", "Database application/user version changed unexpectedly.")
    for key, value in before.objects.items():
        if key[0] in {"index", "trigger", "view"} and after.objects.get(key) != value:
            raise MigrationError("preservation_failed", "An existing index/trigger/view changed unexpectedly.")
    for table, columns in before.columns.items():
        actual = {column[1]: column for column in after.columns.get(table, [])}
        if any(actual.get(column[1]) != column for column in columns) or before.foreign_keys[table] != after.foreign_keys.get(table):
            raise MigrationError("preservation_failed", f"{table}: an existing column or FK changed unexpectedly.")
        names = [column[1] for column in columns]
        expected = []
        for row in before.records(table):
            row.update(changes_by_table[table].get(row.get("id"), {}))
            expected.append(tuple(row[name] for name in names))
        actual_rows = after.records(table)
        if table == "migration_version":
            actual_rows = [row for row in actual_rows if row["version"] not in added_versions]
        actual_values = [tuple(row[name] for name in names) for row in actual_rows]
        if _rows_digest(expected) != _rows_digest(actual_values):
            raise MigrationError("preservation_failed", f"{table}: unexpected row/value/association changes; transaction rolled back.")
    for table in set(after.rows) - set(before.rows) - {"migration_version"}:
        if after.rows[table]:
            raise MigrationError("preservation_failed", f"{table}: unexpected rows appeared in a new table.")
    expected_versions = {row["version"] for row in before.records("migration_version")} | set(added_versions)
    if {row["version"] for row in after.records("migration_version")} != expected_versions:
        raise MigrationError("preservation_failed", "Unexpected migration audit rows appeared.")
    for change in changes:
        matches = [row for row in after.records(change.table) if row.get("id") == change.row_id]
        if len(matches) != 1 or any(matches[0].get(key) != value for key, value in change.values.items()):
            raise MigrationError("preservation_failed", "A planned backfill was not applied exactly once.")


def apply(db: Path, destination: Path | None = None, applied_by: str = "explicit-cli", timeout: float = 5) -> dict:
    report = {"migration_version": VERSION, "mode": "apply", "database": str(db), "backup": None}
    try:
        backup = make_backup(db, destination, timeout)  # Must precede schema checks/DDL.
    except MigrationError as error:
        error.report = {**report, "status": "backup_failed_no_changes"}
        raise
    except (sqlite3.Error, OSError) as error:
        raise MigrationError("backup_failed", "Consistent SQLite backup failed; no schema/backfill attempted.", {**report, "status": "backup_failed_no_changes"}) from error
    report["backup"] = backup
    conn = None
    try:
        backup_conn = readonly_connection(Path(backup["path"]), strict_no_files=True, timeout=timeout)
        try:
            backed_up = snapshot(backup_conn)
        finally:
            backup_conn.close()
        conn = sqlite3.connect(db.as_uri() + "?mode=rw", uri=True, timeout=timeout, isolation_level=None)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        before = snapshot(conn)
        if snapshot_digest(before) != snapshot_digest(backed_up):
            raise MigrationError("source_changed_since_backup", "Source changed after backup. Stop all writers and rerun with a new backup.", report)
        plan = build_plan(conn, before, db, mode="apply")
        report = plan.report
        report["backup"] = backup
        if not report["schema"]["compatible"]:
            raise MigrationError("incompatible_schema", "Schema/version compatibility check failed; no source changes applied.", report)
        if report["already_applied"]:
            conn.rollback()
            report["status"] = "already_applied"
            report["counts_after"] = report["counts_before"]
            report["identity_after"] = report["identity_before"]
            return report
        violations_before = _foreign_key_violations(conn)
        for statement in plan.ddl:
            conn.execute(statement)
        for change in plan.changes:
            assignments = ", ".join(q(name) + " = ?" for name in change.values)
            result = conn.execute(f"UPDATE {q(change.table)} SET {assignments} WHERE id = ?", [*change.values.values(), change.row_id])
            if result.rowcount != 1:
                raise MigrationError("update_conflict", "Backfill did not match exactly one stable ID.", report)
        if _foreign_key_violations(conn) != violations_before:
            raise MigrationError("preservation_failed", "Backfill introduced/changed FK violations; transaction rolled back.", report)
        after_data = snapshot(conn)
        report["counts_after"] = {name: len(rows) for name, rows in after_data.rows.items()}
        report["identity_after"] = identity_inventory(after_data)
        report["problem_status_counts_after"] = dict(Counter(row.get("status") for row in after_data.records("problem")))
        report["status"] = "applied"
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")
        for version in report["planned_audit_versions"]:
            audit = (
                {"scope": "additive_schema_only", "data_backfill": False, "added_columns": report["schema"]["add_columns"], "legacy_job_requires_nullable_rebuild": report["schema"]["legacy_job_document_id_not_null"]}
                if version == SCHEMA_VERSION else {**report, "data_backfill": True, "legacy_preimages": plan.preimages}
            )
            conn.execute(
                "INSERT INTO migration_version(version, applied_at, applied_by, checksum, report_json) VALUES (?, ?, ?, ?, ?)",
                (version, now, applied_by, checksum(), json_text(audit)),
            )
        final = snapshot(conn)
        assert_preserved(before, final, plan.changes, report["planned_audit_versions"])
        report["counts_after"] = {name: len(rows) for name, rows in final.rows.items()}
        report["identity_after"] = identity_inventory(final)
        conn.execute("UPDATE migration_version SET report_json = ? WHERE version = ?", (json_text({**report, "data_backfill": True, "legacy_preimages": plan.preimages}), VERSION))
        assert_preserved(before, snapshot(conn), plan.changes, report["planned_audit_versions"])
        conn.commit()
        return report
    except BaseException as error:
        if conn is not None:
            conn.rollback()
        report["status"] = "failed_rolled_back" if conn is not None else "failed_no_changes"
        if isinstance(error, MigrationError):
            error.report = report
            raise
        if isinstance(error, (sqlite3.Error, OSError, ValueError, TypeError)):
            raise MigrationError("transaction_failed", "SQLite backfill failed; all schema/data/audit changes rolled back. Inspect the retained backup and schema/triggers.", report) from error
        raise
    finally:
        if conn is not None:
            conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="Explicit existing SQLite file; RB_DB_PATH is ignored.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Read-only JSON report (default); no schema/backup/report files written.")
    mode.add_argument("--apply", action="store_true", help="Explicitly back up, check compatibility and atomically backfill.")
    parser.add_argument("--backup", type=Path, help="Exclusive backup destination for --apply; default is a unique sibling file.")
    parser.add_argument("--applied-by", default="explicit-cli", help="MigrationVersion audit actor/maintenance label.")
    parser.add_argument("--timeout", type=float, default=5, help="SQLite lock/backup timeout in seconds (default: 5).")
    args = parser.parse_args(argv)
    if not 0 < args.timeout <= 3600:
        parser.error("--timeout must be positive and at most 3600 seconds")
    if not args.applied_by.strip() or len(args.applied_by) > 128:
        parser.error("--applied-by must be 1..128 characters")
    try:
        db = resolve_database(args.db)
        report = apply(db, args.backup, args.applied_by, args.timeout) if args.apply else inventory(db, args.timeout)
        print(json_text(report))
        return 0 if report["schema"]["compatible"] else 2
    except MigrationError as error:
        print(json_text({**error.report, "error": {"code": error.code, "detail": str(error)}}))
        return 2
    except (sqlite3.Error, OSError, ValueError, TypeError, RecursionError):
        print(json_text({"mode": "apply" if args.apply else "dry-run", "error": {"code": "sqlite_unavailable", "detail": "Cannot read a valid/available SQLite database; no backfill completed."}}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
