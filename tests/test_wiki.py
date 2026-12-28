import json
import tempfile
import threading
import unittest
from pathlib import Path

from scripts.raycastify_capabilities import (
    CapabilityCatalog,
    CapabilityWiki,
    CatalogError,
    resolve_storage_paths,
)
from tests.test_capabilities import write_manifest


class CapabilityWikiTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.base = Path(self.tempdir.name)
        self.extensions = self.base / "extensions"
        self.cache = self.base / "cache" / "capabilities.json"
        self.wiki_root = self.base / "wiki"
        self.extensions.mkdir()

    def test_refresh_preserves_existing_cache_directory_permissions(self):
        self.cache.parent.mkdir()
        self.cache.parent.chmod(0o750)
        self.catalog().refresh()
        self.assertEqual(self.cache.parent.stat().st_mode & 0o777, 0o750)

    def test_removed_function_symlink_does_not_delete_user_note(self):
        manifest = write_manifest(self.extensions, "mail")
        wiki = CapabilityWiki(self.catalog(), self.wiki_root)
        index = wiki.refresh(self.catalog().refresh())
        page = self.wiki_root / index["routes"][0]["page"]
        note = self.wiki_root / "notes.md"
        note.write_text("keep me")
        page.unlink()
        page.symlink_to(note)
        manifest.unlink()
        wiki.refresh(self.catalog().refresh())
        self.assertEqual(note.read_text(), "keep me")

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

    def test_macos_storage_defaults_are_shared_and_independent_of_install_location(self):
        home = self.base / "person"

        first = resolve_storage_paths(platform_name="darwin", home=home, env={})
        second = resolve_storage_paths(platform_name="darwin", home=home, env={}, package_root=self.base / "other-install")

        self.assertEqual(first.wiki_root, home / "Library" / "Application Support" / "Raycastify" / "Wiki")
        self.assertEqual(first.cache_root, home / "Library" / "Caches" / "Raycastify")
        self.assertEqual(first.wiki_root, second.wiki_root)
        self.assertEqual(first.cache_root, second.cache_root)

    def test_linux_storage_uses_absolute_xdg_roots_and_rejects_relative_values(self):
        home = self.base / "person"
        paths = resolve_storage_paths(
            platform_name="linux",
            home=home,
            env={"XDG_DATA_HOME": str(self.base / "xdg-data"), "XDG_CACHE_HOME": str(self.base / "xdg-cache")},
        )

        self.assertEqual(paths.wiki_root, self.base / "xdg-data" / "raycastify" / "Wiki")
        self.assertEqual(paths.cache_root, self.base / "xdg-cache" / "raycastify")
        with self.assertRaisesRegex(CatalogError, "XDG_DATA_HOME must be an absolute path"):
            resolve_storage_paths(platform_name="linux", home=home, env={"XDG_DATA_HOME": "relative"})

    def test_setup_copies_legacy_generated_wiki_and_evidence_without_overwriting_or_deleting_originals(self):
        write_manifest(self.extensions, "one")
        legacy_wiki = self.base / "legacy-install" / "Wiki"
        legacy_cache = self.base / "legacy-cache"
        legacy_wiki.mkdir(parents=True)
        legacy_cache.mkdir(parents=True)
        (legacy_wiki / "user-notes.md").write_text("legacy note", encoding="utf-8")
        evidence = {"schema_version": 1, "records": {}}
        (legacy_cache / "evidence.json").write_text(json.dumps(evidence), encoding="utf-8")
        catalog = CapabilityCatalog(self.extensions, self.cache)
        wiki = CapabilityWiki(
            catalog,
            self.wiki_root,
            legacy_wiki_roots=[legacy_wiki],
            legacy_cache_roots=[legacy_cache],
        )

        result = wiki.setup()

        self.assertTrue(result["initialized"])
        self.assertEqual((self.wiki_root / "user-notes.md").read_text(), "legacy note")
        self.assertTrue((legacy_wiki / "user-notes.md").is_file())
        migrated_evidence = json.loads(catalog.evidence_path.read_text())
        self.assertEqual(migrated_evidence["records"], evidence["records"])
        self.assertEqual(migrated_evidence["schema_version"], 2)
        self.assertEqual(migrated_evidence["source_root_id"], catalog.source_root_id)
        self.assertEqual(json.loads((legacy_cache / "evidence.json").read_text()), evidence)
        self.assertTrue((legacy_cache / "evidence.json").is_file())
        self.assertTrue(any(event["stage"] == "migration" for event in result["events"]))

    def test_existing_shared_file_wins_and_conflict_is_reported(self):
        write_manifest(self.extensions, "one")
        legacy_wiki = self.base / "legacy-install" / "Wiki"
        legacy_wiki.mkdir(parents=True)
        self.wiki_root.mkdir(parents=True)
        (legacy_wiki / "notes.md").write_text("legacy", encoding="utf-8")
        (self.wiki_root / "notes.md").write_text("shared", encoding="utf-8")
        wiki = CapabilityWiki(self.catalog(), self.wiki_root, legacy_wiki_roots=[legacy_wiki])

        result = wiki.setup()

        self.assertEqual((self.wiki_root / "notes.md").read_text(), "shared")
        migration = next(event for event in result["events"] if event["stage"] == "migration")
        self.assertEqual(migration["conflict_count"], 1)

    def test_incompatible_legacy_evidence_is_reported_and_not_mixed(self):
        write_manifest(self.extensions, "one")
        legacy_cache = self.base / "legacy-cache"
        legacy_cache.mkdir()
        incompatible = {"schema_version": 2, "source_root_id": "another-source", "records": {"unsafe": {}}}
        (legacy_cache / "evidence.json").write_text(json.dumps(incompatible), encoding="utf-8")
        catalog = self.catalog()
        wiki = CapabilityWiki(catalog, self.wiki_root, legacy_cache_roots=[legacy_cache])

        result = wiki.setup()

        migration = next(event for event in result["events"] if event["stage"] == "migration")
        self.assertEqual(migration["conflict_count"], 1)
        self.assertFalse(catalog.evidence_path.exists())

    def test_concurrent_shared_refreshes_leave_readable_complete_index(self):
        write_manifest(self.extensions, "one")
        errors = []

        def refresh(now):
            try:
                catalog = self.catalog(now=now)
                CapabilityWiki(catalog, self.wiki_root).refresh(catalog.refresh())
            except Exception as error:  # pragma: no cover - asserted below
                errors.append(error)

        workers = [threading.Thread(target=refresh, args=(100 + number,)) for number in range(6)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()

        self.assertEqual(errors, [])
        index = json.loads((self.wiki_root / ".index.json").read_text())
        self.assertEqual(index["extension_count"], 1)
        self.assertEqual(index["function_count"], 1)

    def test_cache_from_another_source_root_is_never_reused(self):
        write_manifest(self.extensions, "one", title="First source")
        first = self.catalog(now=100)
        first.refresh()
        other = self.base / "other-extensions"
        other.mkdir()
        write_manifest(other, "two", title="Second source")

        result = CapabilityCatalog(other, self.cache, now=lambda: 101).use(ttl_seconds=100)

        self.assertEqual(result["extensions"][0]["title"], "Second source")


if __name__ == "__main__":
    unittest.main()
