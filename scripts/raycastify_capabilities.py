#!/usr/bin/env python3
"""Build and maintain a small local catalog of installed Raycast extensions."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


DEFAULT_TTL_SECONDS = 6 * 60 * 60
SCHEMA_VERSION = 2
EVIDENCE_SCHEMA_VERSION = 2


class CatalogError(RuntimeError):
    """A user-actionable catalog failure."""


@dataclass(frozen=True)
class StoragePaths:
    wiki_root: Path
    cache_root: Path
    legacy_wiki_roots: tuple[Path, ...]
    legacy_cache_roots: tuple[Path, ...]


def _absolute_env_path(name: str, env: dict[str, str], default: Path) -> Path:
    raw = env.get(name)
    if not raw:
        return default
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise CatalogError(f"{name} must be an absolute path")
    return path


def resolve_storage_paths(
    *,
    platform_name: str | None = None,
    home: Path | None = None,
    env: dict[str, str] | None = None,
    package_root: Path | None = None,
) -> StoragePaths:
    """Resolve shared data/cache roots without coupling them to one skill install."""
    platform_name = platform_name or sys.platform
    home = Path(home or Path.home()).expanduser()
    env = dict(os.environ if env is None else env)
    package_root = Path(package_root or Path(__file__).resolve().parent.parent)
    legacy_wiki = package_root / "Wiki"
    legacy_cache = home / ".cache" / "raycastify"
    if platform_name == "darwin":
        return StoragePaths(
            home / "Library" / "Application Support" / "Raycastify" / "Wiki",
            home / "Library" / "Caches" / "Raycastify",
            (legacy_wiki,),
            (legacy_cache,),
        )
    data_home = _absolute_env_path("XDG_DATA_HOME", env, home / ".local" / "share")
    cache_home = _absolute_env_path("XDG_CACHE_HOME", env, home / ".cache")
    return StoragePaths(
        data_home / "raycastify" / "Wiki",
        cache_home / "raycastify",
        (legacy_wiki,),
        (() if cache_home / "raycastify" == legacy_cache else (legacy_cache,)),
    )


@contextmanager
def _storage_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def _write_private_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".json", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(data, output, indent=2, sort_keys=True)
            output.write("\n")
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def default_extensions_root() -> Path:
    configured = os.environ.get("RAYCAST_EXTENSIONS_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".config" / "raycast" / "extensions"


def default_cache_path() -> Path:
    configured = os.environ.get("RAYCASTIFY_CACHE_FILE")
    if configured:
        return Path(configured).expanduser()
    return resolve_storage_paths().cache_root / "capabilities.json"


def default_wiki_root() -> Path:
    return resolve_storage_paths().wiki_root


def configured_ttl() -> int:
    raw = os.environ.get("RAYCASTIFY_CACHE_TTL_SECONDS")
    if raw is None:
        return DEFAULT_TTL_SECONDS
    try:
        value = int(raw)
    except ValueError as error:
        raise CatalogError("RAYCASTIFY_CACHE_TTL_SECONDS must be an integer") from error
    if value < 0:
        raise CatalogError("cache TTL cannot be negative")
    return value


def _signature(path: Path) -> dict[str, Any]:
    content = path.read_bytes()
    stat_result = path.stat()
    return {
        "size": len(content),
        "mtime_ns": stat_result.st_mtime_ns,
        "sha256": hashlib.sha256(content).hexdigest(),
    }


def _fields(value: Any, allowed: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {key: value[key] for key in allowed if key in value and value[key] is not None}


def _input_fields(value: Any) -> dict[str, Any]:
    return _fields(
        value,
        ("name", "title", "label", "description", "type", "required", "placeholder", "default", "data", "keywords"),
    )


def _default_evidence() -> tuple[dict[str, str], dict[str, str]]:
    return ({"state": "not_inspected"}, {"state": "not_verified"})


def _sanitize_manifest(data: dict[str, Any], directory: str, signature: dict[str, Any]) -> dict[str, Any]:
    item = _fields(data, ("name", "title", "description", "version"))
    item["directory"] = directory
    item["manifest"] = signature
    item["source"] = {
        "version": {"state": "declared", "value": data["version"]}
        if data.get("version") is not None else {"state": "unavailable"},
        "manifest": {"file": "package.json", **signature},
    }
    item["metadata"] = _fields(
        data,
        ("access", "ai", "author", "categories", "contributors", "icon", "keywords", "license", "owner", "platforms"),
    )
    item["inputs"] = {
        "preferences": [_input_fields(preference) for preference in data.get("preferences", []) if isinstance(preference, dict)]
        if isinstance(data.get("preferences", []), list) else []
    }
    capabilities: list[dict[str, Any]] = []
    for command in data.get("commands", []) if isinstance(data.get("commands", []), list) else []:
        clean = _fields(
            command,
            ("name", "title", "subtitle", "description", "mode", "disabledByDefault", "interval", "keywords"),
        )
        clean["kind"] = "command"
        clean["purpose"] = command.get("description") or command.get("title") or command.get("name")
        arguments = command.get("arguments", []) if isinstance(command, dict) else []
        preferences = command.get("preferences", []) if isinstance(command, dict) else []
        clean["inputs"] = {
            "arguments": [_input_fields(argument) for argument in arguments if isinstance(argument, dict)]
            if isinstance(arguments, list) else [],
            "preferences": [_input_fields(preference) for preference in preferences if isinstance(preference, dict)]
            if isinstance(preferences, list) else [],
        }
        clean["arguments"] = clean["inputs"]["arguments"]
        clean["execution"], clean["verification"] = _default_evidence()
        capabilities.append(clean)
    tools = data.get("tools", data.get("aiTools", []))
    if isinstance(tools, list):
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            clean = _fields(tool, ("name", "title", "description", "instructions", "confirmation"))
            clean["kind"] = "tool"
            clean["purpose"] = tool.get("description") or tool.get("title") or tool.get("name")
            clean["inputs"] = {
                "schema": tool.get("input") if isinstance(tool.get("input"), dict) else {},
                "parameters": [_input_fields(parameter) for parameter in tool.get("parameters", []) if isinstance(parameter, dict)]
                if isinstance(tool.get("parameters", []), list) else [],
            }
            clean["execution"], clean["verification"] = _default_evidence()
            capabilities.append(clean)
    item["capabilities"] = capabilities
    # Compatibility views for callers written against schema v1.
    item["commands"] = [capability for capability in capabilities if capability["kind"] == "command"]
    item["tools"] = [capability for capability in capabilities if capability["kind"] == "tool"]
    return item


def _routes(extensions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    routes: list[dict[str, Any]] = []
    for extension in extensions:
        for capability in extension.get("capabilities", []):
            verification_state = capability.get("verification", {}).get("state")
            execution_state = capability.get("execution", {}).get("state")
            if verification_state == "executed_verified":
                evidence_state = "execution_verified"
            elif execution_state == "source_inspected":
                evidence_state = "source_inspected"
            elif execution_state == "stale":
                evidence_state = "stale"
            else:
                evidence_state = "metadata_only"
            routes.append({
                "extension_name": extension.get("name"),
                "extension_title": extension.get("title"),
                "capability_kind": capability.get("kind"),
                "capability_name": capability.get("name"),
                "title": capability.get("title"),
                "purpose": capability.get("purpose"),
                "mode": capability.get("mode"),
                "evidence_state": evidence_state,
            })
    return routes


class CapabilityCatalog:
    def __init__(
        self,
        extensions_root: Path | None = None,
        cache_path: Path | None = None,
        evidence_path: Path | None = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.extensions_root = Path(extensions_root or default_extensions_root())
        self.cache_path = Path(cache_path or default_cache_path())
        self.evidence_path = Path(evidence_path or self.cache_path.with_name("evidence.json"))
        self.lock_path = self.cache_path.parent / ".storage.lock"
        self.source_root_id = hashlib.sha256(str(self.extensions_root.resolve()).encode("utf-8")).hexdigest()
        self.now = now

    def refresh(self) -> dict[str, Any]:
        with _storage_lock(self.lock_path):
            return self._refresh_unlocked()

    def _refresh_unlocked(self) -> dict[str, Any]:
        if not self.extensions_root.is_dir():
            raise CatalogError(f"Raycast extensions directory not found: {self.extensions_root}")

        extensions: list[dict[str, Any]] = []
        warnings: list[dict[str, str]] = []
        for path in sorted(self.extensions_root.glob("*/package.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("manifest root is not an object")
                extensions.append(_sanitize_manifest(data, path.parent.name, _signature(path)))
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
                warnings.append({
                    "kind": "invalid_manifest",
                    "extension": path.parent.name,
                    "message": str(error),
                })

        extensions.sort(key=lambda item: (str(item.get("title", "")).casefold(), str(item.get("name", "")).casefold()))
        self._apply_evidence(extensions)
        timestamp = self.now()
        catalog = {
            "schema_version": SCHEMA_VERSION,
            "source_root_id": self.source_root_id,
            "generated_at": timestamp,
            "generated_at_iso": datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(),
            "extensions": extensions,
            "routes": _routes(extensions),
            "warnings": warnings,
        }
        self._write(catalog)
        return catalog

    def _write(self, catalog: dict[str, Any]) -> None:
        _write_private_json(self.cache_path, catalog)

    def _read_evidence(self) -> dict[str, Any]:
        try:
            data = json.loads(self.evidence_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
            return {"schema_version": EVIDENCE_SCHEMA_VERSION, "source_root_id": self.source_root_id, "records": {}}
        if (
            not isinstance(data, dict)
            or data.get("schema_version") != EVIDENCE_SCHEMA_VERSION
            or data.get("source_root_id") != self.source_root_id
            or not isinstance(data.get("records"), dict)
        ):
            return {"schema_version": EVIDENCE_SCHEMA_VERSION, "source_root_id": self.source_root_id, "records": {}}
        return data

    @staticmethod
    def _evidence_key(extension_name: str, capability_kind: str, capability_name: str) -> str:
        return json.dumps([extension_name, capability_kind, capability_name], separators=(",", ":"))

    def _apply_evidence(self, extensions: list[dict[str, Any]]) -> None:
        records = self._read_evidence()["records"]
        for extension in extensions:
            for capability in extension.get("capabilities", []):
                key = self._evidence_key(
                    str(extension.get("name", "")), str(capability.get("kind", "")), str(capability.get("name", ""))
                )
                record = records.get(key)
                if not isinstance(record, dict):
                    continue
                stale = record.get("manifest_sha256") != extension.get("manifest", {}).get("sha256")
                base = (self.extensions_root / str(extension.get("directory", ""))).resolve()
                for source in record.get("source_files", []):
                    try:
                        path = (base / str(source["path"])).resolve()
                        path.relative_to(base)
                        stale = stale or _signature(path) != source.get("signature")
                    except (OSError, KeyError, ValueError):
                        stale = True
                capability["evidence"] = {
                    "manifest_sha256": record.get("manifest_sha256"),
                    "source_files": [
                        {"path": source.get("path"), **source.get("signature", {})}
                        for source in record.get("source_files", []) if isinstance(source, dict)
                    ],
                    "recorded_at": record.get("recorded_at"),
                }
                if stale:
                    capability["execution"] = {"state": "stale"}
                    capability["verification"] = {"state": "stale"}
                else:
                    capability["execution"] = record["execution"]
                    capability["verification"] = record["verification"]

    def record_evidence(
        self,
        *,
        extension_name: str,
        capability_kind: str,
        capability_name: str,
        classification: str,
        mechanism: str,
        source_files: list[str],
        verification: dict[str, Any],
    ) -> dict[str, Any]:
        allowed_classifications = {"independent_mechanism", "raycast_runtime_only", "launch_only"}
        allowed_verifications = {"not_verified", "code_inspected", "executed_verified"}
        if classification not in allowed_classifications:
            raise CatalogError(f"unsupported execution classification: {classification}")
        if verification.get("state") not in allowed_verifications:
            raise CatalogError(f"unsupported verification state: {verification.get('state')}")
        catalog = self.use()
        extension = next((item for item in catalog["extensions"] if item.get("name") == extension_name), None)
        if extension is None:
            raise CatalogError(f"installed extension not found: {extension_name}")
        capability = next((item for item in extension["capabilities"] if
                           item.get("kind") == capability_kind and item.get("name") == capability_name), None)
        if capability is None:
            raise CatalogError(f"declared capability not found: {capability_kind}/{capability_name}")
        base = (self.extensions_root / str(extension["directory"])).resolve()
        sources = []
        for relative in source_files:
            path = (base / relative).resolve()
            try:
                path.relative_to(base)
            except ValueError as error:
                raise CatalogError(f"source file escapes extension directory: {relative}") from error
            if not path.is_file():
                raise CatalogError(f"source file not found in extension: {relative}")
            sources.append({"path": relative, "signature": _signature(path)})
        timestamp = self.now()
        record = {
            "manifest_sha256": extension["manifest"]["sha256"],
            "source_files": sources,
            "recorded_at": datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(),
            "execution": {
                "state": "source_inspected",
                "classification": classification,
                "mechanism": mechanism,
            },
            "verification": dict(verification),
        }
        with _storage_lock(self.lock_path):
            evidence = self._read_evidence()
            evidence["records"][self._evidence_key(extension_name, capability_kind, capability_name)] = record
            _write_private_json(self.evidence_path, evidence)
        return self.refresh()

    def _read(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None
        return data if (
            isinstance(data, dict)
            and data.get("schema_version") == SCHEMA_VERSION
            and data.get("source_root_id") == self.source_root_id
        ) else None

    @staticmethod
    def _matches(item: dict[str, Any], query: str) -> bool:
        needle = query.casefold()
        return any(needle in str(item.get(field, "")).casefold() for field in ("name", "title"))

    def _selected_changed(self, catalog: dict[str, Any], selected: str) -> bool:
        matches = [item for item in catalog.get("extensions", []) if self._matches(item, selected)]
        if not matches:
            return True
        for item in matches:
            path = self.extensions_root / str(item.get("directory", "")) / "package.json"
            if not path.is_file():
                return True
            try:
                if _signature(path) != item.get("manifest"):
                    return True
            except OSError:
                return True
            records = self._read_evidence()["records"]
            base = path.parent.resolve()
            for key, record in records.items():
                try:
                    identity = json.loads(key)
                except (TypeError, json.JSONDecodeError):
                    continue
                if not isinstance(identity, list) or not identity or identity[0] != item.get("name"):
                    continue
                if record.get("manifest_sha256") != item.get("manifest", {}).get("sha256"):
                    return True
                for source in record.get("source_files", []):
                    try:
                        source_path = (base / str(source["path"])).resolve()
                        source_path.relative_to(base)
                        if _signature(source_path) != source.get("signature"):
                            return True
                    except (OSError, KeyError, ValueError):
                        return True
        return False

    def use(self, ttl_seconds: int = DEFAULT_TTL_SECONDS, selected: str | None = None) -> dict[str, Any]:
        if ttl_seconds < 0:
            raise CatalogError("cache TTL cannot be negative")
        catalog = self._read()
        stale = catalog is None or self.now() - float(catalog.get("generated_at", 0)) >= ttl_seconds
        if stale or (selected and self._selected_changed(catalog, selected)):
            return self.refresh()
        return catalog

    def find(self, query: str, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> list[dict[str, Any]]:
        catalog = self.use(ttl_seconds=ttl_seconds, selected=query)
        return [item for item in catalog["extensions"] if self._matches(item, query)]

    @staticmethod
    def _route_matches(route: dict[str, Any], query: str) -> bool:
        terms = [term for term in query.casefold().split() if term]
        haystack = " ".join(str(route.get(field, "")) for field in (
            "extension_name", "extension_title", "capability_name", "title", "purpose"
        )).casefold()
        return bool(terms) and all(term in haystack for term in terms)

    def route(self, query: str, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> list[dict[str, Any]]:
        catalog = self.use(ttl_seconds=ttl_seconds)
        matches = [route for route in catalog["routes"] if self._route_matches(route, query)]
        if not matches:
            catalog = self.refresh()
            matches = [route for route in catalog["routes"] if self._route_matches(route, query)]
        if matches:
            selected = str(matches[0].get("extension_name", ""))
            if selected and self._selected_changed(catalog, selected):
                catalog = self.refresh()
                matches = [route for route in catalog["routes"] if self._route_matches(route, query)]
        return matches


def _slug(value: Any) -> str:
    clean = re.sub(r"[^a-z0-9]+", "-", str(value or "item").casefold()).strip("-") or "item"
    suffix = hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:8]
    return f"{clean[:64]}-{suffix}"


def _markdown(value: Any) -> str:
    return str(value if value is not None else "—").replace("|", "\\|").replace("\n", " ").strip()


def _write_private_text_if_changed(path: Path, text: str) -> bool:
    try:
        if path.read_text(encoding="utf-8") == text:
            return False
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=path.suffix, dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write(text)
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return True


class CapabilityWiki:
    """Generate and selectively read a human-oriented local capability wiki."""

    def __init__(
        self,
        catalog: CapabilityCatalog,
        wiki_root: Path | None = None,
        *,
        legacy_wiki_roots: list[Path] | tuple[Path, ...] | None = None,
        legacy_cache_roots: list[Path] | tuple[Path, ...] | None = None,
    ) -> None:
        paths = resolve_storage_paths()
        self.catalog = catalog
        self.wiki_root = Path(wiki_root or paths.wiki_root)
        self.index_path = self.wiki_root / ".index.json"
        self.lock_path = self.catalog.lock_path
        self.legacy_wiki_roots = tuple(
            legacy_wiki_roots if legacy_wiki_roots is not None else (paths.legacy_wiki_roots if wiki_root is None else ())
        )
        self.legacy_cache_roots = tuple(
            legacy_cache_roots
            if legacy_cache_roots is not None
            else (paths.legacy_cache_roots if wiki_root is None and catalog.cache_path == default_cache_path() else ())
        )

    @staticmethod
    def _copy_tree_without_overwrite(source: Path, destination: Path) -> tuple[int, int]:
        copied = 0
        conflicts = 0
        if not source.is_dir() or source.resolve() == destination.resolve():
            return copied, conflicts
        for item in sorted(source.rglob("*")):
            if not item.is_file() or item.is_symlink():
                continue
            relative = item.relative_to(source)
            target = destination / relative
            if target.exists():
                try:
                    conflicts += item.read_bytes() != target.read_bytes()
                except OSError:
                    conflicts += 1
                continue
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor, temporary = tempfile.mkstemp(prefix=f".{target.stem}-", suffix=target.suffix, dir=target.parent)
            try:
                os.fchmod(descriptor, 0o600)
                with os.fdopen(descriptor, "wb") as output, item.open("rb") as input_file:
                    shutil.copyfileobj(input_file, output)
                os.replace(temporary, target)
                os.chmod(target, 0o600)
                copied += 1
            except Exception:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
                raise
        return copied, conflicts

    def _migrate_legacy_storage(self) -> dict[str, Any] | None:
        copied = 0
        conflicts = 0
        sources = 0
        with _storage_lock(self.lock_path):
            for source in self.legacy_wiki_roots:
                if source.is_dir() and source.resolve() != self.wiki_root.resolve():
                    sources += 1
                    added, found = self._copy_tree_without_overwrite(source, self.wiki_root)
                    copied += added
                    conflicts += found
            for source in self.legacy_cache_roots:
                if not source.is_dir() or source.resolve() == self.catalog.cache_path.parent.resolve():
                    continue
                sources += 1
                for name in ("evidence.json",):
                    legacy_file = source / name
                    target = self.catalog.cache_path.parent / name
                    if not legacy_file.is_file():
                        continue
                    if target.exists():
                        try:
                            conflicts += legacy_file.read_bytes() != target.read_bytes()
                        except OSError:
                            conflicts += 1
                        continue
                    try:
                        payload = json.loads(legacy_file.read_text(encoding="utf-8"))
                    except (OSError, UnicodeError, json.JSONDecodeError):
                        conflicts += 1
                        continue
                    if not isinstance(payload, dict) or not isinstance(payload.get("records"), dict):
                        conflicts += 1
                        continue
                    if payload.get("schema_version") == 1:
                        payload = {
                            "schema_version": EVIDENCE_SCHEMA_VERSION,
                            "source_root_id": self.catalog.source_root_id,
                            "records": payload.get("records", {}),
                        }
                    elif (
                        payload.get("schema_version") != EVIDENCE_SCHEMA_VERSION
                        or payload.get("source_root_id") != self.catalog.source_root_id
                    ):
                        conflicts += 1
                        continue
                    _write_private_json(target, payload)
                    copied += 1
        if not sources:
            return None
        return {
            "stage": "migration",
            "status": "completed_with_conflicts" if conflicts else "completed",
            "copied_count": copied,
            "conflict_count": conflicts,
            "policy": "shared_existing_wins; legacy originals retained",
        }

    @staticmethod
    def _status(capability: dict[str, Any]) -> tuple[str, str]:
        execution = capability.get("execution", {}).get("state")
        verification = capability.get("verification", {}).get("state")
        if verification == "executed_verified":
            return "execution_verified", "Execution verified"
        if execution == "source_inspected":
            return "source_inspected", "Source inspected"
        if execution == "stale":
            return "stale", "Stale"
        return "metadata_only", "Metadata only"

    @staticmethod
    def _render_inputs(capability: dict[str, Any]) -> list[str]:
        inputs = capability.get("inputs", {})
        lines = ["## Inputs", ""]
        if capability.get("kind") == "command":
            entries = [("Argument", item) for item in inputs.get("arguments", [])]
            entries += [("Preference", item) for item in inputs.get("preferences", [])]
            if not entries:
                return lines + ["No inputs are declared in the manifest.", ""]
            lines += ["| Branch | Name | Type | Required | Description |", "| --- | --- | --- | --- | --- |"]
            for branch, item in entries:
                lines.append(
                    f"| {branch} | `{_markdown(item.get('name'))}` | {_markdown(item.get('type'))} | "
                    f"{_markdown(item.get('required', False))} | {_markdown(item.get('description') or item.get('title'))} |"
                )
            return lines + [""]
        schema = inputs.get("schema", {})
        parameters = inputs.get("parameters", [])
        if not schema and not parameters:
            return lines + ["No inputs are declared in the manifest.", ""]
        if schema:
            lines += ["Declared input schema:", "", "```json", json.dumps(schema, indent=2, sort_keys=True), "```", ""]
        if parameters:
            lines += ["Declared parameters:", ""]
            for item in parameters:
                lines.append(f"- `{_markdown(item.get('name'))}` ({_markdown(item.get('type'))})")
            lines.append("")
        return lines

    def _render_function(
        self,
        extension: dict[str, Any],
        capability: dict[str, Any],
        extension_page: str,
    ) -> str:
        state, label = self._status(capability)
        execution = capability.get("execution", {})
        verification = capability.get("verification", {})
        evidence = capability.get("evidence", {})
        lines = [
            f"# {_markdown(capability.get('title') or capability.get('name'))}",
            "",
            f"[← {_markdown(extension.get('title') or extension.get('name'))}](../../{extension_page}) · [Wiki index](../../index.md)",
            "",
            "| Field | Value |",
            "| --- | --- |",
            f"| Extension | {_markdown(extension.get('title') or extension.get('name'))} |",
            f"| Kind | {_markdown(capability.get('kind'))} |",
            f"| Function ID | `{_markdown(capability.get('name'))}` |",
            f"| Mode | {_markdown(capability.get('mode'))} |",
            f"| Knowledge status | **{label}** (`{state}`) |",
            "",
            "## Purpose",
            "",
            _markdown(capability.get("purpose") or "No purpose is declared."),
            "",
            *self._render_inputs(capability),
            "## Execution guidance",
            "",
        ]
        if state == "metadata_only":
            lines += ["Not yet inspected. The manifest declaration is routing metadata, not an executable recipe.", ""]
        elif state == "stale":
            lines += ["Stale: the manifest or inspected source changed. Reinspect before using this guidance.", ""]
        else:
            lines += [
                f"- Classification: `{_markdown(execution.get('classification'))}`",
                f"- Mechanism: {_markdown(execution.get('mechanism'))}",
                "- Prerequisites: verify the named local mechanism, permissions, application state, and authorization for the requested action.",
                "",
            ]
        lines += ["## Verification", "", f"- State: `{_markdown(verification.get('state', 'not_verified'))}`"]
        if verification.get("checked_at"):
            lines.append(f"- Checked at: {_markdown(verification['checked_at'])}")
        if verification.get("summary"):
            lines.append(f"- Evidence: {_markdown(verification['summary'])}")
        lines += ["", "## Source provenance", ""]
        lines.append(f"- Manifest SHA-256: `{_markdown(extension.get('manifest', {}).get('sha256'))}`")
        version = extension.get("source", {}).get("version", {})
        lines.append(
            f"- Declared version: {_markdown(version.get('value'))}"
            if version.get("state") == "declared" else "- Declared version: unavailable"
        )
        for source in evidence.get("source_files", []):
            lines.append(f"- `{_markdown(source.get('path'))}` SHA-256: `{_markdown(source.get('sha256'))}`")
        lines += ["", "Static declarations and source inspection never authorize execution or prove runtime success.", ""]
        return "\n".join(lines)

    def refresh(self, catalog: dict[str, Any] | None = None) -> dict[str, Any]:
        catalog = catalog or self.catalog.refresh()
        with _storage_lock(self.lock_path):
            return self._refresh_unlocked(catalog)

    def _refresh_unlocked(self, catalog: dict[str, Any]) -> dict[str, Any]:
        previous = self._read_index() or {}
        previously_generated = {
            str(item.get("page"))
            for group in (previous.get("extensions", []), previous.get("routes", []))
            for item in group
            if isinstance(item, dict) and item.get("page")
        }
        self.wiki_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        expected_relative = {"index.md"}
        extension_records: list[dict[str, Any]] = []
        route_records: list[dict[str, Any]] = []
        index_lines = [
            "# Raycastify local capability wiki",
            "",
            f"Generated from installed extension manifests: {_markdown(catalog.get('generated_at_iso'))}",
            "",
            "This wiki describes declared local functions and reviewed evidence. It does not grant permission or prove runtime success.",
            "",
            "| Extension | Commands | AI tools |",
            "| --- | ---: | ---: |",
        ]
        for extension in catalog.get("extensions", []):
            extension_slug = _slug(extension.get("name") or extension.get("title"))
            extension_rel = f"extensions/{extension_slug}.md"
            extension_path = self.wiki_root / extension_rel
            expected_relative.add(extension_rel)
            capabilities = extension.get("capabilities", [])
            command_count = sum(item.get("kind") == "command" for item in capabilities)
            tool_count = sum(item.get("kind") == "tool" for item in capabilities)
            title = extension.get("title") or extension.get("name")
            index_lines.append(f"| [{_markdown(title)}]({extension_rel}) | {command_count} | {tool_count} |")
            extension_records.append({"name": extension.get("name"), "title": title, "page": extension_rel})
            extension_lines = [
                f"# {_markdown(title)}",
                "",
                "[← Wiki index](../index.md)",
                "",
                f"- Extension ID: `{_markdown(extension.get('name'))}`",
                f"- Declared version: {_markdown(extension.get('source', {}).get('version', {}).get('value', 'unavailable'))}",
                f"- Manifest SHA-256: `{_markdown(extension.get('manifest', {}).get('sha256'))}`",
                "",
                "## Functions",
                "",
                "| Kind | Function | Purpose | Status |",
                "| --- | --- | --- | --- |",
            ]
            for capability in capabilities:
                function_slug = _slug(f"{capability.get('kind')}-{capability.get('name')}")
                function_rel = f"functions/{extension_slug}/{function_slug}.md"
                function_path = self.wiki_root / function_rel
                expected_relative.add(function_rel)
                state, label = self._status(capability)
                function_from_extension = f"../functions/{extension_slug}/{function_slug}.md"
                extension_lines.append(
                    f"| {_markdown(capability.get('kind'))} | [{_markdown(capability.get('title') or capability.get('name'))}]"
                    f"({function_from_extension}) | {_markdown(capability.get('purpose'))} | {label} |"
                )
                _write_private_text_if_changed(
                    function_path, self._render_function(extension, capability, extension_rel)
                )
                route_records.append({
                    "extension_name": extension.get("name"),
                    "extension_title": title,
                    "capability_kind": capability.get("kind"),
                    "capability_name": capability.get("name"),
                    "title": capability.get("title"),
                    "purpose": capability.get("purpose"),
                    "evidence_state": state,
                    "page": function_rel,
                    "extension_page": extension_rel,
                })
            extension_lines.append("")
            _write_private_text_if_changed(extension_path, "\n".join(extension_lines))
        index_lines.append("")
        _write_private_text_if_changed(self.wiki_root / "index.md", "\n".join(index_lines))
        for relative in previously_generated:
            # Only remove generated page names. Never follow a link into user notes.
            slug = r"[a-z0-9-]{1,64}-[a-f0-9]{8}"
            if not re.fullmatch(rf"(?:extensions/{slug}|functions/{slug}/{slug})[.]md", relative):
                continue
            path = self.wiki_root / relative
            if path.resolve() != self.wiki_root.resolve() / relative:
                continue
            if relative not in expected_relative and path.is_file():
                path.unlink()
        functions_root = self.wiki_root / "functions"
        if functions_root.exists():
            for directory in sorted((path for path in functions_root.rglob("*") if path.is_dir()), reverse=True):
                try:
                    directory.rmdir()
                except OSError:
                    pass
        result = {
            "schema_version": 1,
            "catalog_generated_at": catalog.get("generated_at"),
            "generated_at_iso": catalog.get("generated_at_iso"),
            "extension_count": len(extension_records),
            "function_count": len(route_records),
            "extensions": extension_records,
            "routes": route_records,
        }
        _write_private_json(self.index_path, result)
        return result

    def _read_index(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, UnicodeError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) and data.get("schema_version") == 1 else None

    def status(self) -> dict[str, Any]:
        index = self._read_index()
        if index is None:
            return {
                "initialized": False,
                "knowledge_path": str(self.wiki_root),
                "source_path": str(self.catalog.extensions_root),
            }
        return {
            "initialized": True,
            "knowledge_path": str(self.wiki_root),
            "generated_at_iso": index.get("generated_at_iso"),
            "extension_count": index.get("extension_count", 0),
            "function_count": index.get("function_count", 0),
        }

    def setup(self) -> dict[str, Any]:
        migration = self._migrate_legacy_storage()
        existing = self._read_index()
        if existing is not None:
            events = []
            if migration is not None:
                events.append(migration)
            events.append({
                "stage": "setup",
                "status": "already_initialized",
                "extension_count": existing.get("extension_count", 0),
                "function_count": existing.get("function_count", 0),
            })
            return {
                "initialized": True,
                "knowledge_path": str(self.wiki_root),
                "events": events,
            }
        if not self.catalog.extensions_root.is_dir():
            return {
                "initialized": False,
                "events": [{
                    "stage": "source",
                    "status": "missing",
                    "path": str(self.catalog.extensions_root),
                    "action": "Install Raycast extensions or set RAYCAST_EXTENSIONS_DIR to the installed extensions directory.",
                }],
            }
        events = [
            {"stage": "source", "status": "located", "path": str(self.catalog.extensions_root)},
            {"stage": "destination", "status": "selected", "path": str(self.wiki_root)},
        ]
        if migration is not None:
            events.insert(0, migration)
        try:
            catalog = self.catalog.refresh()
            index = self.refresh(catalog)
        except (OSError, CatalogError) as error:
            events.append({
                "stage": "generation",
                "status": "failed",
                "message": str(error),
                "action": "Make the shared Raycastify data directory writable and run setup again.",
            })
            return {"initialized": False, "knowledge_path": str(self.wiki_root), "events": events}
        events.append({
            "stage": "generation",
            "status": "completed",
            "extension_count": index["extension_count"],
            "function_count": index["function_count"],
            "warning_count": len(catalog.get("warnings", [])),
        })
        return {"initialized": True, "knowledge_path": str(self.wiki_root), "events": events}

    @staticmethod
    def _find_routes(index: dict[str, Any], query: str) -> list[dict[str, Any]]:
        terms = [term for term in query.casefold().split() if term]
        matches = []
        for route in index.get("routes", []):
            haystack = " ".join(str(route.get(field, "")) for field in (
                "extension_name", "extension_title", "capability_name", "title", "purpose"
            )).casefold()
            if terms and all(term in haystack for term in terms):
                matches.append(route)
        return matches

    def find(self, query: str, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> list[dict[str, Any]]:
        index = self._read_index()
        if index is None:
            index = self.refresh(self.catalog.use(ttl_seconds=ttl_seconds))
        matches = self._find_routes(index, query)
        if matches:
            selected = str(matches[0].get("extension_name", ""))
            catalog = self.catalog.use(ttl_seconds=ttl_seconds, selected=selected)
            if catalog.get("generated_at") != index.get("catalog_generated_at"):
                index = self.refresh(catalog)
                matches = self._find_routes(index, query)
            return matches
        index = self.refresh(self.catalog.refresh())
        return self._find_routes(index, query)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extensions-dir", type=Path, default=default_extensions_root())
    parser.add_argument("--cache-file", type=Path, default=default_cache_path())
    parser.add_argument("--ttl-seconds", type=int, default=None)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("list", help="use the cache, refreshing it when stale")
    subparsers.add_parser("refresh", help="rebuild the catalog now")
    find_parser = subparsers.add_parser("find", help="find an extension by name or title")
    find_parser.add_argument("query")
    route_parser = subparsers.add_parser("route", help="find cached command/tool routes by purpose and identity")
    route_parser.add_argument("query")
    evidence_parser = subparsers.add_parser(
        "record-evidence", help="merge a locally reviewed source/execution evidence JSON record"
    )
    evidence_parser.add_argument("file", type=Path)
    subparsers.add_parser("status", help="show cache freshness metadata")
    subparsers.add_parser("setup", help="prepare the local Wiki on first use and report real setup stages")
    subparsers.add_parser("wiki-refresh", help="refresh the generated local Wiki now")
    wiki_find_parser = subparsers.add_parser("wiki-find", help="find function pages in the generated local Wiki")
    wiki_find_parser.add_argument("query")
    subparsers.add_parser("wiki-status", help="show whether the local Wiki is initialized")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        ttl = configured_ttl() if args.ttl_seconds is None else args.ttl_seconds
        catalog = CapabilityCatalog(args.extensions_dir, args.cache_file)
        wiki = CapabilityWiki(catalog)
        exit_code = 0
        if args.command == "refresh":
            result: Any = catalog.refresh()
        elif args.command == "find":
            result = catalog.find(args.query, ttl_seconds=ttl)
        elif args.command == "route":
            result = catalog.route(args.query, ttl_seconds=ttl)
        elif args.command == "record-evidence":
            try:
                payload = json.loads(args.file.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as error:
                raise CatalogError(f"cannot read evidence JSON: {error}") from error
            required = {
                "extension_name", "capability_kind", "capability_name", "classification",
                "mechanism", "source_files", "verification",
            }
            if not isinstance(payload, dict) or set(payload) != required:
                raise CatalogError("evidence JSON must contain exactly the documented fields")
            result = catalog.record_evidence(**payload)
        elif args.command == "setup":
            result = wiki.setup()
            exit_code = 0 if result["initialized"] else 2
        elif args.command == "wiki-refresh":
            result = wiki.refresh(catalog.refresh())
        elif args.command == "wiki-find":
            if not wiki.status()["initialized"]:
                setup_result = wiki.setup()
                if not setup_result["initialized"]:
                    result = {"setup": setup_result, "matches": []}
                    exit_code = 2
                else:
                    result = {"setup": setup_result, "matches": wiki.find(args.query, ttl_seconds=ttl)}
            else:
                result = wiki.find(args.query, ttl_seconds=ttl)
        elif args.command == "wiki-status":
            result = wiki.status()
        else:
            result = catalog.use(ttl_seconds=ttl)
            if args.command == "status":
                result = {
                    "generated_at": result["generated_at"],
                    "generated_at_iso": result["generated_at_iso"],
                    "extension_count": len(result["extensions"]),
                    "warning_count": len(result["warnings"]),
                    "cache_file": str(catalog.cache_path),
                }
        json.dump(result, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
        return exit_code
    except CatalogError as error:
        print(f"raycastify: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"raycastify: local I/O failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
