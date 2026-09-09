#!/usr/bin/env python3
"""Build and maintain a small local catalog of installed Raycast extensions."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


DEFAULT_TTL_SECONDS = 6 * 60 * 60


class CatalogError(RuntimeError):
    """A user-actionable catalog failure."""


def default_extensions_root() -> Path:
    configured = os.environ.get("RAYCAST_EXTENSIONS_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".config" / "raycast" / "extensions"


def default_cache_path() -> Path:
    configured = os.environ.get("RAYCASTIFY_CACHE_FILE")
    if configured:
        return Path(configured).expanduser()
    cache_home = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return cache_home / "raycastify" / "capabilities.json"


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


def _sanitize_manifest(data: dict[str, Any], directory: str, signature: dict[str, Any]) -> dict[str, Any]:
    item = _fields(data, ("name", "title", "description", "version"))
    item["directory"] = directory
    item["manifest"] = signature
    item["commands"] = []
    for command in data.get("commands", []) if isinstance(data.get("commands", []), list) else []:
        clean = _fields(command, ("name", "title", "subtitle", "description", "mode", "confirmation"))
        arguments = command.get("arguments", []) if isinstance(command, dict) else []
        clean["arguments"] = [
            _fields(argument, ("name", "type", "required", "description", "placeholder"))
            for argument in arguments
            if isinstance(argument, dict)
        ]
        item["commands"].append(clean)
    tools = data.get("tools", data.get("aiTools", []))
    item["tools"] = [
        _fields(tool, ("name", "title", "description", "confirmation", "input"))
        for tool in tools if isinstance(tool, dict)
    ] if isinstance(tools, list) else []
    return item


class CapabilityCatalog:
    def __init__(
        self,
        extensions_root: Path | None = None,
        cache_path: Path | None = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.extensions_root = Path(extensions_root or default_extensions_root())
        self.cache_path = Path(cache_path or default_cache_path())
        self.now = now

    def refresh(self) -> dict[str, Any]:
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
        timestamp = self.now()
        catalog = {
            "schema_version": 1,
            "generated_at": timestamp,
            "generated_at_iso": datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(),
            "extensions": extensions,
            "warnings": warnings,
        }
        self._write(catalog)
        return catalog

    def _write(self, catalog: dict[str, Any]) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.cache_path.parent, 0o700)
        except OSError:
            pass
        descriptor, temporary = tempfile.mkstemp(prefix=".capabilities-", suffix=".json", dir=self.cache_path.parent)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                json.dump(catalog, output, indent=2, sort_keys=True)
                output.write("\n")
            os.replace(temporary, self.cache_path)
            os.chmod(self.cache_path, 0o600)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    def _read(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) and data.get("schema_version") == 1 else None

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
    subparsers.add_parser("status", help="show cache freshness metadata")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        ttl = configured_ttl() if args.ttl_seconds is None else args.ttl_seconds
        catalog = CapabilityCatalog(args.extensions_dir, args.cache_file)
        if args.command == "refresh":
            result: Any = catalog.refresh()
        elif args.command == "find":
            result = catalog.find(args.query, ttl_seconds=ttl)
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
        return 0
    except CatalogError as error:
        print(f"raycastify: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"raycastify: local I/O failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
