import json
import io
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from scripts.raycastify_capabilities import CapabilityCatalog, CatalogError, main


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

    def test_catalog_preserves_full_declared_command_and_tool_hierarchy(self):
        write_manifest(
            self.extensions,
            "one",
            access="fullDiskAccess",
            platforms=["macOS"],
            categories=["Productivity"],
            preferences=[{"name": "scope", "label": "Scope", "type": "textfield", "required": True}],
            commands=[
                {
                    "name": "search",
                    "title": "Search",
                    "subtitle": "Local",
                    "description": "Search local items",
                    "mode": "view",
                    "keywords": ["find"],
                    "disabledByDefault": True,
                    "interval": "5m",
                    "arguments": [
                        {
                            "name": "query",
                            "title": "Query",
                            "description": "Text to find",
                            "type": "text",
                            "required": True,
                            "placeholder": "Search",
                            "data": [{"title": "Recent", "value": "recent"}],
                        }
                    ],
                    "preferences": [
                        {"name": "limit", "title": "Limit", "type": "textfield", "default": "10"}
                    ],
                }
            ],
            tools=[
                {
                    "name": "lookup",
                    "title": "Lookup",
                    "description": "Look up one item",
                    "instructions": "Return a concise result",
                    "confirmation": False,
                    "input": {"type": "object", "properties": {"id": {"type": "string"}}},
                    "parameters": [{"name": "fallback", "type": "string"}],
                }
            ],
        )

        extension = self.catalog().refresh()["extensions"][0]

        self.assertEqual(extension["metadata"]["platforms"], ["macOS"])
        self.assertEqual(extension["inputs"]["preferences"][0]["name"], "scope")
        self.assertEqual(extension["inputs"]["preferences"][0]["label"], "Scope")
        self.assertEqual(
            [(node["kind"], node["name"]) for node in extension["capabilities"]],
            [("command", "search"), ("tool", "lookup")],
        )
        command, tool = extension["capabilities"]
        self.assertEqual(command["mode"], "view")
        self.assertEqual(command["inputs"]["arguments"][0]["data"][0]["value"], "recent")
        self.assertEqual(command["inputs"]["preferences"][0]["default"], "10")
        self.assertEqual(tool["inputs"]["schema"]["properties"]["id"]["type"], "string")
        self.assertEqual(tool["inputs"]["parameters"][0]["name"], "fallback")
        self.assertEqual(command["execution"]["state"], "not_inspected")
        self.assertEqual(command["verification"]["state"], "not_verified")

    def test_unavailable_optional_metadata_is_explicit_not_invented(self):
        write_manifest(self.extensions, "one", version=None)

        extension = self.catalog().refresh()["extensions"][0]

        self.assertEqual(extension["source"]["version"], {"state": "unavailable"})
        self.assertEqual(extension["inputs"]["preferences"], [])
        self.assertNotIn("shortcut", json.dumps(extension).casefold())

    def test_route_uses_cached_function_index_and_revalidates_only_selected_extension(self):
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
        write_manifest(
            self.extensions,
            "other-dir",
            name="other",
            title="Original Other",
            commands=[{"name": "unrelated", "title": "Unrelated", "mode": "view"}],
        )
        catalog = self.catalog(now=100)
        built = catalog.refresh()
        self.assertEqual(built["routes"][0]["evidence_state"], "metadata_only")

        write_manifest(
            self.extensions,
            "other-dir",
            name="other",
            title="Changed Other",
            commands=[{"name": "unrelated", "title": "Unrelated", "mode": "view"}],
        )
        matches = self.catalog(now=101).route("configured mail accounts", ttl_seconds=100)

        self.assertEqual(matches[0]["extension_name"], "mail")
        self.assertEqual(matches[0]["capability_name"], "see-mail-accounts")
        cached = json.loads(self.cache.read_text())
        other = next(item for item in cached["extensions"] if item["name"] == "other")
        self.assertEqual(other["title"], "Original Other")

    def test_source_evidence_and_execution_verification_are_provenanced_and_persist(self):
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
        source = self.extensions / "mail-dir" / "see-mail-accounts.js"
        source.write_text("runAppleScript('accounts')", encoding="utf-8")
        catalog = self.catalog(now=100)
        catalog.refresh()

        recorded = catalog.record_evidence(
            extension_name="mail",
            capability_kind="command",
            capability_name="see-mail-accounts",
            classification="independent_mechanism",
            mechanism="AppleScript via osascript",
            source_files=["see-mail-accounts.js"],
            verification={
                "state": "executed_verified",
                "checked_at": "2026-09-09T12:00:00+00:00",
                "summary": "Returned an integer account count",
            },
        )

        capability = recorded["extensions"][0]["capabilities"][0]
        self.assertEqual(capability["execution"]["state"], "source_inspected")
        self.assertEqual(capability["execution"]["classification"], "independent_mechanism")
        self.assertEqual(capability["verification"]["state"], "executed_verified")
        self.assertEqual(capability["evidence"]["manifest_sha256"], recorded["extensions"][0]["manifest"]["sha256"])
        self.assertEqual(capability["evidence"]["source_files"][0]["path"], "see-mail-accounts.js")
        self.assertNotIn(str(self.extensions), json.dumps(recorded))
        self.assertEqual(recorded["routes"][0]["evidence_state"], "execution_verified")

        refreshed = self.catalog(now=101).refresh()
        self.assertEqual(refreshed["extensions"][0]["capabilities"][0]["verification"]["state"], "executed_verified")

    def test_changed_source_marks_recorded_evidence_stale(self):
        write_manifest(
            self.extensions,
            "mail-dir",
            name="mail",
            commands=[{"name": "see-mail-accounts", "title": "Accounts", "mode": "view"}],
        )
        source = self.extensions / "mail-dir" / "see-mail-accounts.js"
        source.write_text("version one", encoding="utf-8")
        catalog = self.catalog(now=100)
        catalog.refresh()
        catalog.record_evidence(
            extension_name="mail",
            capability_kind="command",
            capability_name="see-mail-accounts",
            classification="independent_mechanism",
            mechanism="AppleScript via osascript",
            source_files=["see-mail-accounts.js"],
            verification={"state": "code_inspected"},
        )
        source.write_text("version two", encoding="utf-8")

        matches = self.catalog(now=101).route("Accounts", ttl_seconds=100)
        capability = json.loads(self.cache.read_text())["extensions"][0]["capabilities"][0]

        self.assertEqual(matches[0]["evidence_state"], "stale")
        self.assertEqual(capability["execution"]["state"], "stale")
        self.assertEqual(capability["verification"]["state"], "stale")

    def test_record_evidence_cli_accepts_a_portable_local_json_record(self):
        write_manifest(
            self.extensions,
            "mail-dir",
            name="mail",
            commands=[{"name": "accounts", "title": "Accounts", "mode": "view"}],
        )
        (self.extensions / "mail-dir" / "accounts.js").write_text("source", encoding="utf-8")
        self.catalog().refresh()
        request = self.base / "record.json"
        request.write_text(json.dumps({
            "extension_name": "mail",
            "capability_kind": "command",
            "capability_name": "accounts",
            "classification": "independent_mechanism",
            "mechanism": "AppleScript via osascript",
            "source_files": ["accounts.js"],
            "verification": {"state": "code_inspected"},
        }), encoding="utf-8")
        output = io.StringIO()

        with redirect_stdout(output):
            exit_code = main([
                "--extensions-dir", str(self.extensions),
                "--cache-file", str(self.cache),
                "record-evidence", str(request),
            ])

        self.assertEqual(exit_code, 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["routes"][0]["evidence_state"], "source_inspected")


if __name__ == "__main__":
    unittest.main()
