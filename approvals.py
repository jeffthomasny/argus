"""Local approval history. A CSV alone never proves that a reviewer approved it."""

import hashlib
import json
import os
import secrets
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from google_ads import export_campaign, selected_campaign

REVIEW_SECONDS = 3600


class Expired(Exception):
    """The review was superseded, expired or already decided."""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()


class Approvals:
    """Use a private database per output. Only the latest verified file is offered."""

    def __init__(self, path, account_scope="demo", planner_customer=None, expected_campaign_id=None):
        self.customer = planner_customer
        self.comparison = expected_campaign_id
        self.scope = digest(account_scope.encode())
        self.output = Path(path).absolute()
        if self.output.suffix.lower() != ".csv" or self.output.is_symlink():
            raise ValueError("Use a regular CSV path in a private directory.")
        self.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = self.output.with_suffix(".approvals.sqlite3")
        if self.db.is_symlink():
            raise ValueError("Choose a private directory for the approval history.")
        self.db.touch(mode=0o600, exist_ok=True)
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS reviews (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL,
                    token_hash TEXT UNIQUE NOT NULL, state TEXT NOT NULL,
                    created REAL NOT NULL, context TEXT NOT NULL, campaign TEXT, reviewed REAL
                );
                CREATE TABLE IF NOT EXISTS receipts (
                    id TEXT PRIMARY KEY REFERENCES reviews(id),
                    details TEXT NOT NULL, checksum TEXT NOT NULL, content BLOB NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS one_pending
                    ON reviews(workspace) WHERE state = 'pending';
            """)

        with self.transaction() as db:
            # A new server cannot vouch for old credentials, settings or pending sessions.
            db.execute("UPDATE reviews SET state='expired',campaign=NULL "
                       "WHERE state IN ('pending','running')")
            self._publish(db)

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.db, timeout=10)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def begin(self, workspace):
        """Reserve a review before slow analysis so a late response cannot replace a newer run."""
        review_id = secrets.token_hex(16)
        with self.transaction() as db:
            db.execute("UPDATE reviews SET state='expired',campaign=NULL "
                       "WHERE state IN ('running','pending') AND created < ?", (time.time() - REVIEW_SECONDS,))
            db.execute("UPDATE reviews SET state='superseded',campaign=NULL "
                       "WHERE workspace=? AND state IN ('pending','running')", (workspace,))
            db.execute("INSERT INTO reviews VALUES (?,?,?,'running',?,'{}',NULL,NULL)",
                       (review_id, workspace, review_id, time.time()))
        return review_id

    def abandon(self, review_id):
        with self.transaction() as db:
            db.execute("UPDATE reviews SET state='failed' WHERE id=? AND state='running'", (review_id,))

    def finish(self, review_id, campaign, run, evidence):
        token = secrets.token_urlsafe(32) if campaign else None
        context = {
            "scenario": run["scenario"], "as_of": run["as_of"], "model": run["model"],
            "advertiser": run["advertiser"]["name"], "incident": run["incident_name"],
            "sample": bool(campaign and campaign["sample"]),
            "source": run["cases"][0].get("coverage_source", "simulated"),
            "evidence_hash": digest(canonical([run["cases"], evidence])),
            "inventory": (evidence or {}).get("keyword_pull", {}).get("origin"),
            "comparison_campaign_id": self.comparison,
            "account_last_four": self.customer[-4:] if self.customer else None,
            "assessment": run["cases"][0].get("assessment_source"),
            "checked_at": (evidence or {}).get("mining", {}).get("planner_checked_at"),
            "campaign_hash": digest(canonical(campaign)), "scope": self.scope,
            "account_mode": "sample" if (campaign or {}).get("sample") else "observed",
            "load_id": (campaign or {}).get("load_id"),
            "demand_checked_at": (campaign or {}).get("checked_at"),
        }
        with self.transaction() as db:
            changed = db.execute(
                "UPDATE reviews SET state=?,token_hash=?,context=?,campaign=? WHERE id=? AND state='running'",
                ("pending" if token else "held", digest(token.encode()) if token else review_id,
                 canonical(context).decode(), json.dumps(campaign, allow_nan=False) if token else None, review_id))
            if not changed.rowcount:
                raise Expired
        return token

    def _publish(self, db):
        """Complete a committed approval. A crash on either side of replace is recoverable."""
        row = db.execute("SELECT r.id,r.details,r.checksum,r.content,v.context FROM receipts r "
                         "JOIN reviews v ON v.id=r.id WHERE v.state='publishing'").fetchone()
        if not row:
            return
        review_id, details, checksum, raw, context = row
        receipt = json.loads(details)
        if (digest(details.encode()) != checksum or digest(raw) != receipt["sha256"]
                or receipt["context"] != json.loads(context) or receipt["id"] != review_id
                or receipt["context"]["scope"] != self.scope):
            raise ValueError("The pending file cannot be verified. Use its original account and output folder.")
        if self.output.is_symlink():
            raise ValueError("Select a regular file in a private folder.")
        exists = self.output.exists()
        if not exists or self.output.read_bytes() != raw:
            if exists and not self._read(db):
                raise ValueError("An unrecognized file is present. Preserve it and use a fresh output location.")
            with tempfile.TemporaryDirectory(dir=self.output.parent) as staging:
                tmp = Path(staging) / "approved"
                with tmp.open("xb") as f:
                    f.write(raw)
                    f.flush()
                    os.fsync(f.fileno())
                tmp.chmod(0o600)
                os.replace(tmp, self.output)
        db.execute("UPDATE reviews SET state='approved' WHERE id=?", (review_id,))

    def _read(self, db):
        latest = db.execute(
            "SELECT r.id,r.details,r.checksum,r.content,v.context,v.state "
            "FROM receipts r JOIN reviews v ON v.id=r.id WHERE v.state='approved' ORDER BY r.rowid DESC LIMIT 1"
        ).fetchone()
        if self.output.is_symlink() or not self.output.is_file():
            return None
        if not latest:
            return None
        review_id, details, checksum, content, context, state = latest
        if state != "approved" or digest(details.encode()) != checksum:
            return None
        receipt = json.loads(details)
        if (review_id != receipt["id"] or receipt["context"] != json.loads(context)
                or receipt["context"]["scope"] != self.scope
                or digest(content) != receipt["sha256"] or self.output.stat().st_size != len(content)
                or self.output.read_bytes() != content):
            return None
        return receipt, content

    def read(self, version=None):
        with self.transaction() as db:
            self._publish(db)
            verified = self._read(db)
            if version is not None and (not verified or version != verified[0]["id"]):
                raise Expired
            return verified

    def reviewed(self, workspace, token):
        if not isinstance(token, str) or not token:
            raise Expired
        with self.transaction() as db:
            changed = db.execute(
                "UPDATE reviews SET reviewed=COALESCE(reviewed,?) WHERE workspace=? AND token_hash=? "
                "AND state='pending' AND created >= ?",
                (time.time(), workspace, digest(token.encode()), time.time() - REVIEW_SECONDS))
            if not changed.rowcount:
                raise Expired

    def decide(self, workspace, token, approve, terms=None, budget=None):
        if not isinstance(token, str) or not token or len(token) > 128:
            raise Expired
        with self.transaction() as db:
            self._publish(db)
            row = db.execute(
                "SELECT id,context,campaign,reviewed FROM reviews WHERE workspace=? AND token_hash=? "
                "AND state='pending' AND created >= ?",
                (workspace, digest(token.encode()), time.time() - REVIEW_SECONDS)).fetchone()
            if not row:
                raise Expired
            review_id, context, frozen, reviewed = row
            if not approve:
                db.execute("UPDATE reviews SET state='declined',campaign=NULL WHERE id=?", (review_id,))
                return None
            if not reviewed:
                raise ValueError("Continue from Evidence and audience before approving.")
            if not isinstance(terms, list) or budget is None:
                raise ValueError("Confirm the selected keywords and daily budget before approving.")
            context = json.loads(context)
            if digest(canonical(json.loads(frozen))) != context["campaign_hash"] or context["scope"] != self.scope:
                raise Expired
            selected = selected_campaign(json.loads(frozen), terms, budget,
                                         planner_customer=self.customer, expected_campaign_id=self.comparison)
            if self.output.is_symlink() or (self.output.exists() and not self._read(db)):
                raise ValueError("This folder contains an unverified file. Start with a new output path to preserve it.")
            with tempfile.TemporaryDirectory(dir=self.output.parent) as staging:
                tmp = Path(staging) / "campaign.csv"
                export_campaign(tmp, selected)
                raw = tmp.read_bytes()
                receipt = {
                    "id": review_id, "context": context, "reviewed_at": reviewed,
                    "filename": self.output.name, "download": "/export?id=" + review_id,
                    "saved_at": datetime.now(timezone.utc).isoformat(),
                    "campaign": selected["name"], "status": "Paused",
                    "daily_budget": selected["daily_budget"], "currency": selected["currency"],
                    "groups": [{"name": g["name"], "keywords": g["keywords"]} for g in selected["groups"]],
                    "sha256": digest(raw),
                }
                record = canonical(receipt)
                db.execute("INSERT INTO receipts VALUES (?,?,?,?)",
                           (review_id, record.decode(), digest(record), raw))
                db.execute("UPDATE reviews SET state='publishing',campaign=NULL WHERE id=?", (review_id,))
        # The receipt and bytes are durable before the disk copy is made. A second
        # writer completes any earlier approved delivery before starting its own.
        with self.transaction() as db:
            self._publish(db)
        return receipt
