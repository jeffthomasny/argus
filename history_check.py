"""Verify and recover a local approval archive without rerunning an expired review."""

import argparse
from contextlib import closing
import csv
import io
import json
from pathlib import Path
import sqlite3

from approvals import digest


def inspect(db):
    if (db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or
            db.execute("PRAGMA foreign_key_check").fetchone()):
        raise ValueError("The approval database failed an integrity check.")
    counts = dict(db.execute("SELECT state,count(*) FROM reviews GROUP BY state"))
    expected = counts.get("approved", 0) + counts.get("publishing", 0)
    if not expected or counts.get("publishing", 0) > 1:
        raise ValueError("No approved history or ambiguous delivery state.")
    latest = None
    seen = 0
    for rid, details, checksum, raw, context, state, reviewed in db.execute(
        "SELECT a.id,a.details,a.checksum,a.content,r.context,r.state,r.reviewed "
        "FROM receipts a JOIN reviews r ON r.id=a.id ORDER BY a.rowid"
    ):
        result = json.loads(details)
        if (state not in ("approved", "publishing") or reviewed is None or
                digest(details.encode()) != checksum or result["id"] != rid or
                result["reviewed_at"] != reviewed or result["status"] != "Paused" or
                result["context"] != json.loads(context) or result["sha256"] != digest(raw)):
            raise ValueError("The receipt, evidence or approved bytes changed.")
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
        if ([r["Campaign status"] for r in rows if r["Campaign type"]] != ["Paused"] or
                {r["Campaign"] for r in rows} != {result["campaign"]}):
            raise ValueError("The approved file does not describe one paused campaign.")
        latest = result, raw, state
        seen += 1
    if seen != expected or (counts.get("publishing") and latest[2] != "publishing"):
        raise ValueError("An approval is missing its file or is out of sequence.")
    return latest, counts


def verify(path, destination=None):
    """Read a consistent snapshot. Restore into an entirely new directory only."""
    path = Path(path)
    if not path.is_file() or path.is_symlink() or not path.name.endswith(".approvals.sqlite3"):
        raise ValueError("Choose an existing approval database.")
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as source:
        with closing(sqlite3.connect(":memory:")) as snapshot:
            source.backup(snapshot)
            (receipt, raw, state), counts = inspect(snapshot)
            csv_path = path.with_suffix("").with_suffix(".csv")
            if csv_path.name != receipt["filename"]:
                raise ValueError("The archive does not match the original filename.")
            matches = (not csv_path.is_symlink() and csv_path.is_file()
                       and csv_path.stat().st_size == len(raw) and csv_path.read_bytes() == raw)
            if destination is None:
                if not matches or state != "approved":
                    raise ValueError("Delivery is incomplete or the file changed. Inspect a separate recovery copy.")
            else:
                destination = Path(destination)
                destination.mkdir(mode=0o700, exist_ok=False)
                copy = destination / path.name
                copy.touch(mode=0o600, exist_ok=False)
                with closing(sqlite3.connect(copy)) as target:
                    snapshot.backup(target)
                    with target:
                        target.execute("UPDATE reviews SET state='expired',campaign=NULL "
                                       "WHERE state IN ('pending','running')")
                        target.execute("UPDATE reviews SET state='approved' WHERE state='publishing'")
                    recovered = destination / csv_path.name
                    with recovered.open("xb") as handle:
                        handle.write(raw)
                    recovered.chmod(0o600)
                return verify(copy)
    return {"approved": counts["approved"], "held": counts.get("held", 0),
            "failed": counts.get("failed", 0), "declined": counts.get("declined", 0),
            "latest_sha256": receipt["sha256"], "verified": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--snapshot", type=Path, help="Create a verified private archive in a new folder.")
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.database, args.snapshot), sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, csv.Error) as exc:
        parser.exit(1, f"Could not verify the archive. Preserve the original. {exc}\n")


if __name__ == "__main__":
    main()
