import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from scripts.raycastify_capabilities import CapabilityCatalog, CatalogError


def write_manifest(root: Path, directory: str, **overrides) -> Path:
    extension = root / directory
    extension.mkdir(parents=True, exist_ok=True)
    manifest = {
        "name": "apple-mail",
        "title": "Apple Mail",
        "description": "Work with local mail",
        "version": "1.2.3",
        "commands": [
            {
                "name": "mail",
                "title": "Mail",
                "description": "Read mail",
                "mode": "view",
                "arguments": [
                    {"name": "query", "type": "text", "required": False}
                ],
            }
        ],
    }
    manifest.update(overrides)
    path = extension / "package.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


class CapabilityCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.base = Path(self.tempdir.name)
        self.extensions = self.base / "extensions"
        self.cache = self.base / "cache" / "capabilities.json"
        self.extensions.mkdir()

    def tearDown(self):
        self.tempdir.cleanup()

    def catalog(self, now=1_700_000_000):
        return CapabilityCatalog(self.extensions, self.cache, now=lambda: now)

    def test_refresh_builds_sanitized_catalog_and_private_atomic_cache(self):
        write_manifest(self.extensions, "opaque-uuid")

        result = self.catalog().refresh()

        self.assertEqual(result["extensions"][0]["name"], "apple-mail")
        self.assertEqual(result["extensions"][0]["commands"][0]["arguments"], [
            {"name": "query", "type": "text", "required": False}
        ])
        self.assertNotIn(str(self.extensions), self.cache.read_text())
        self.assertEqual(stat.S_IMODE(self.cache.stat().st_mode), 0o600)

    def test_use_reuses_fresh_cache_but_refreshes_after_ttl(self):
        write_manifest(self.extensions, "one", title="Original")
        self.catalog(now=100).refresh()
        write_manifest(self.extensions, "one", title="Changed")

        fresh = self.catalog(now=105).use(ttl_seconds=10)
        stale = self.catalog(now=111).use(ttl_seconds=10)

        self.assertEqual(fresh["extensions"][0]["title"], "Original")
        self.assertEqual(stale["extensions"][0]["title"], "Changed")

    def test_selected_extension_change_or_removal_forces_refresh(self):
        manifest = write_manifest(self.extensions, "one")
        write_manifest(self.extensions, "two", name="things", title="Things")
        self.catalog(now=100).refresh()
        manifest.write_text(manifest.read_text().replace("Apple Mail", "Mail Updated"))

        changed = self.catalog(now=101).use(ttl_seconds=100, selected="apple-mail")
        self.assertEqual(changed["extensions"][0]["title"], "Mail Updated")

        manifest.unlink()
        removed = self.catalog(now=102).use(ttl_seconds=100, selected="apple-mail")
        self.assertEqual([item["name"] for item in removed["extensions"]], ["things"])

    def test_malformed_manifest_is_reported_without_losing_valid_entries(self):
        write_manifest(self.extensions, "valid")
        broken = self.extensions / "broken"
        broken.mkdir()
        (broken / "package.json").write_text("{not json", encoding="utf-8")

        result = self.catalog().refresh()

        self.assertEqual(len(result["extensions"]), 1)
        self.assertEqual(result["warnings"][0]["kind"], "invalid_manifest")
        self.assertNotIn(str(self.extensions), json.dumps(result))

    def test_missing_extensions_root_has_clear_safe_error(self):
        missing = self.base / "missing"
        catalog = CapabilityCatalog(missing, self.cache)
        with self.assertRaisesRegex(CatalogError, "Raycast extensions directory not found"):
            catalog.refresh()

    def test_find_is_case_insensitive_and_does_not_match_unrelated_text(self):
        write_manifest(self.extensions, "one")
        catalog = self.catalog()
        catalog.refresh()

        self.assertEqual(catalog.find("MAIL")[0]["name"], "apple-mail")
        self.assertEqual(catalog.find("calendar"), [])


if __name__ == "__main__":
    unittest.main()
