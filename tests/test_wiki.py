import json
import tempfile
import unittest
from pathlib import Path

from scripts.raycastify_capabilities import CapabilityCatalog, CapabilityWiki
from tests.test_capabilities import write_manifest


class CapabilityWikiTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.base = Path(self.tempdir.name)
        self.extensions = self.base / "extensions"
        self.cache = self.base / "cache" / "capabilities.json"
        self.wiki_root = self.base / "wiki"
        self.extensions.mkdir()

    def tearDown(self):
        self.tempdir.cleanup()

    def catalog(self, now=1_700_000_000):
        return CapabilityCatalog(self.extensions, self.cache, now=lambda: now)

    def test_initial_generation_creates_linked_human_readable_pages(self):
        write_manifest(
            self.extensions,
            "opaque-mail-dir",
            name="mail",
            title="Apple Mail",
            commands=[{
                "name": "see-mail-accounts",
                "title": "See Mail Accounts",
                "description": "See configured mail accounts",
                "mode": "view",
            }],
            tools=[{
                "name": "search-emails",
                "title": "Search Emails",
                "description": "Search local email",
                "input": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
            }],
        )
        catalog = self.catalog()
        wiki = CapabilityWiki(catalog, self.wiki_root)

        result = wiki.refresh(catalog.refresh())

        self.assertEqual(result["extension_count"], 1)
        self.assertEqual(result["function_count"], 2)
        index = (self.wiki_root / "index.md").read_text()
        extension_page = self.wiki_root / result["extensions"][0]["page"]
        extension_text = extension_page.read_text()
        function_pages = [self.wiki_root / item["page"] for item in result["routes"]]
        self.assertTrue(all(path.is_file() for path in function_pages))
        self.assertIn("[Apple Mail]", index)
        self.assertIn("[See Mail Accounts]", extension_text)
        function_text = function_pages[0].read_text()
        self.assertIn("## Purpose", function_text)
        self.assertIn("## Inputs", function_text)
        self.assertIn("Metadata only", function_text)
        self.assertIn("Not yet inspected", function_text)
        self.assertNotIn(str(self.base), "\n".join(path.read_text() for path in [extension_page, *function_pages]))
        self.assertNotIn("opaque-mail-dir", extension_text)

    def test_wiki_find_returns_selective_function_page_from_prebuilt_index(self):
        write_manifest(
            self.extensions,
            "mail-dir",
            name="mail",
            title="Apple Mail",
            commands=[{
                "name": "see-mail-accounts",
                "title": "See Mail Accounts",
                "description": "See configured mail accounts",
                "mode": "view",
            }],
        )
        catalog = self.catalog(now=100)
        wiki = CapabilityWiki(catalog, self.wiki_root)
        wiki.refresh(catalog.refresh())

        matches = CapabilityWiki(self.catalog(now=101), self.wiki_root).find(
            "configured mail accounts", ttl_seconds=100
        )

        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["extension_name"], "mail")
        self.assertEqual(matches[0]["capability_name"], "see-mail-accounts")
        self.assertTrue((self.wiki_root / matches[0]["page"]).is_file())

    def test_refresh_rewrites_changed_extension_only_and_removes_deleted_pages(self):
        mail = write_manifest(
            self.extensions,
            "mail-dir",
            name="mail",
            title="Apple Mail",
            commands=[{"name": "accounts", "title": "Accounts", "description": "List accounts", "mode": "view"}],
        )
        write_manifest(
            self.extensions,
            "things-dir",
            name="things",
            title="Things",
            commands=[{"name": "today", "title": "Today", "description": "List today todos", "mode": "view"}],
        )
        catalog = self.catalog(now=100)
        wiki = CapabilityWiki(catalog, self.wiki_root)
        first = wiki.refresh(catalog.refresh())
        things_page = self.wiki_root / next(item["page"] for item in first["extensions"] if item["name"] == "things")
        things_mtime = things_page.stat().st_mtime_ns
        mail_function = self.wiki_root / next(item["page"] for item in first["routes"] if item["extension_name"] == "mail")
        user_note = self.wiki_root / "extensions" / "user-note.md"
        user_note.write_text("keep me", encoding="utf-8")
        mail.write_text(mail.read_text().replace("List accounts", "List configured accounts"))

        changed = CapabilityWiki(self.catalog(now=101), self.wiki_root).refresh(self.catalog(now=101).refresh())

        self.assertEqual(things_page.stat().st_mtime_ns, things_mtime)
        self.assertIn("List configured accounts", mail_function.read_text())

        (self.extensions / "mail-dir" / "package.json").unlink()
        removed = CapabilityWiki(self.catalog(now=102), self.wiki_root).refresh(self.catalog(now=102).refresh())
        self.assertFalse(mail_function.exists())
        self.assertEqual(user_note.read_text(), "keep me")
        self.assertNotIn("Apple Mail", (self.wiki_root / "index.md").read_text())
        self.assertEqual(removed["extension_count"], 1)

    def test_source_evidence_renders_guidance_then_becomes_stale_when_source_changes(self):
        write_manifest(
            self.extensions,
            "mail-dir",
            name="mail",
            title="Apple Mail",
            commands=[{"name": "accounts", "title": "Accounts", "description": "List accounts", "mode": "view"}],
        )
        source = self.extensions / "mail-dir" / "accounts.js"
        source.write_text("version one", encoding="utf-8")
        catalog = self.catalog(now=100)
        wiki = CapabilityWiki(catalog, self.wiki_root)
        wiki.refresh(catalog.refresh())
        catalog.record_evidence(
            extension_name="mail",
            capability_kind="command",
            capability_name="accounts",
            classification="independent_mechanism",
            mechanism="AppleScript via osascript",
            source_files=["accounts.js"],
            verification={"state": "code_inspected", "summary": "Source was inspected; runtime was not executed."},
        )
        built = wiki.refresh(catalog.refresh())
        page = self.wiki_root / built["routes"][0]["page"]
        self.assertIn("Source inspected", page.read_text())
        self.assertIn("AppleScript via osascript", page.read_text())
        self.assertIn("runtime was not executed", page.read_text())

        source.write_text("version two", encoding="utf-8")
        CapabilityWiki(self.catalog(now=101), self.wiki_root).find("Accounts", ttl_seconds=100)

        self.assertIn("Stale", page.read_text())
        self.assertNotIn("Execution verified", page.read_text())

    def test_first_use_setup_reports_real_stages_and_returning_user_skips_generation(self):
        write_manifest(
            self.extensions,
            "one",
            name="things",
            title="Things",
            commands=[{"name": "today", "title": "Today", "mode": "view"}],
        )
        wiki = CapabilityWiki(self.catalog(now=100), self.wiki_root)

        first = wiki.setup()
        index_mtime = (self.wiki_root / "index.md").stat().st_mtime_ns
        returning = CapabilityWiki(self.catalog(now=101), self.wiki_root).setup()

        self.assertTrue(first["initialized"])
        self.assertEqual(
            [(event["stage"], event["status"]) for event in first["events"]],
            [("source", "located"), ("destination", "selected"), ("generation", "completed")],
        )
        self.assertEqual(first["events"][-1]["extension_count"], 1)
        self.assertEqual(first["events"][-1]["function_count"], 1)
        self.assertEqual(first["events"][-1]["warning_count"], 0)
        self.assertTrue(returning["initialized"])
        self.assertEqual(returning["events"][0]["status"], "already_initialized")
        self.assertEqual((self.wiki_root / "index.md").stat().st_mtime_ns, index_mtime)

    def test_setup_missing_source_returns_actionable_truthful_status(self):
        missing = self.base / "missing"
        wiki = CapabilityWiki(CapabilityCatalog(missing, self.cache), self.wiki_root)

        result = wiki.setup()

        self.assertFalse(result["initialized"])
        self.assertEqual(result["events"][0]["status"], "missing")
        self.assertIn("RAYCAST_EXTENSIONS_DIR", result["events"][0]["action"])
        self.assertFalse(self.wiki_root.exists())

    def test_setup_generation_failure_never_reports_completed(self):
        write_manifest(self.extensions, "one")
        self.wiki_root.write_text("not a directory", encoding="utf-8")
        wiki = CapabilityWiki(self.catalog(), self.wiki_root)

        result = wiki.setup()

        self.assertFalse(result["initialized"])
        self.assertEqual(result["events"][-1]["stage"], "generation")
        self.assertEqual(result["events"][-1]["status"], "failed")
        self.assertNotIn("completed", [event["status"] for event in result["events"]])


if __name__ == "__main__":
    unittest.main()
