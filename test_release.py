"""Check the exact release, independent of a contributor's global ignore settings."""

import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent
FILES = frozenset("""
.gitignore .github/workflows/test.yml README.md
approvals.py history_check.py argus.py article_terms.py dashboard.py google_ads.py keyword_planner.py
search_evidence.py signal_feed.py connected_case.py
test_account.py test_campaign.py test_dashboard.py test_incident.py test_release.py
test_connected_case.py test_current_review.py
dashboard/app.js dashboard/index.html dashboard/style.css dashboard/search-evidence.js
fixtures/articles.json fixtures/demo.json fixtures/incident_replays.json fixtures/mock_model.json
fixtures/search_campaign.json fixtures/search_evidence.json fixtures/search_evidence_okta.json
fixtures/sample_feed.json
docs/Argus.pdf docs/account.md docs/operations.md docs/signals.md
docs/queue.png docs/evidence.png docs/campaign.png docs/approved.png
checks/browser.cjs
""".split())
PRESENTATION = "14f1261dcc5d8367b7f79d4634f198ae2f08655394daacfc6317378a692d4adb"
PRIVATE = re.compile(
    r"mail[.]google[.]com|chatgpt[.]com/c/|chatgpt-conversation[:]|/[U]sers/[^/\s]+/"
    r"|[\w.+-]+(?:@|%40)[\w.-]+[.][a-z]{2,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|github_pat_[0-9a-z_]{30,}|gh[pousr]_[0-9a-z]{30,}"
    r"|sk-[a-z0-9_-]{25,}|AIza[A-Za-z0-9_-]{35}|ya29[.][\w-]{25,}|(?:ASIA|AKIA)\w{16}"
    r"|bearer [a-z0-9._~-]{15,}", re.I)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def staged_check():
    names = set(os.fsdecode(p) for p in git("ls-files", "-z").split(b"\0") if p)
    if names != FILES:
        raise SystemExit(f"Unlisted files {sorted(names - FILES)}. Missing files {sorted(FILES - names)}.")
    for name in sorted(names):
        if git("show", ":" + name) != (ROOT / name).read_bytes():
            raise SystemExit("Working file differs from staged file " + name)
    print(f"Verified the names and contents of {len(names)} staged files.")


class ReleaseTests(unittest.TestCase):
    def test_file_contract(self):
        allowed = set()
        for line in (ROOT / ".gitignore").read_text().splitlines():
            if line.startswith("!/") and not line.endswith("/"):
                allowed.add(line[2:])
        self.assertEqual(allowed, FILES)
        for name in FILES:
            file = ROOT / name
            self.assertEqual(file.resolve(), file)
            self.assertTrue(file.is_file() and file.stat().st_size, name)

    def test_document_links(self):
        for name in FILES:
            if not name.endswith(".md"):
                continue
            path = ROOT / name
            for link in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf8")):
                parts = urlsplit(link)
                if parts.scheme:
                    self.assertTrue(parts.scheme == "https" or
                                    (parts.scheme == "http" and parts.hostname == "127.0.0.1"), link)
                elif parts.path:
                    resolved = (path.parent / unquote(parts.path)).resolve()
                    self.assertIn(resolved.relative_to(ROOT).as_posix(), FILES)

    def test_reviewed_artifacts(self):
        self.assertEqual(hashlib.sha256((ROOT / "docs/Argus.pdf").read_bytes()).hexdigest(), PRESENTATION)
        for name in FILES:
            if name.endswith(".png"):
                self.assertTrue((ROOT / name).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

    def test_no_common_credentials_or_private_references(self):
        for name in FILES:
            if name.endswith((".pdf", ".png")):
                continue
            for i, line in enumerate((ROOT / name).read_text(encoding="utf8").splitlines(), start=1):
                self.assertFalse(PRIVATE.search(line), f"Review {name} line {i} for private information.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--tracked"]:
        staged_check()
        sys.argv.pop()
    unittest.main()
