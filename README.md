# Raycastify

Raycastify generates a local Markdown Wiki from installed Raycast extensions, uses that Wiki to select a declared function, and—only when evidence supports it—routes an explicitly requested task through the function's underlying mechanism. It does not automate Raycast's GUI or turn compiled extensions into generic CLIs.

**Try it** — Ask “$raycastify Which Apple Mail actions are available?” The Python helper builds and searches the Wiki. The agent handles authorized execution separately, subject to local permissions and available integrations.

[Quick start](#install) · [Release notes](CHANGELOG.md) · [MIT license](LICENSE)

## Requirements

- macOS with Raycast extensions installed
- A local Codex-compatible agent with filesystem and process access
- Python 3.10 or newer
- Any permission, application, account, or local executable required by the selected extension

Ordinary browser ChatGPT cannot execute local extension mechanisms. Raycast core built-ins are also outside the installed-extension manifest tree.

## Install

Install **v0.1.0** into an unused skill directory. Back up any local edits before upgrading. The shared Wiki stays in Application Support across upgrades.

```sh
mkdir -p ~/.codex/skills
git clone --depth 1 --branch v0.1.0 https://github.com/zekidikmen/raycastify.git ~/.codex/skills/raycastify
```

Restart or refresh the local agent's skill discovery after installation. Installation alone does not execute the helper. The repository contains no machine-specific inventory; the first explicit invocation generates local knowledge.

## Use

Invoke it explicitly and name Raycast in the request:

```text
$raycastify Use Raycast to show my Things Today list here.
$raycastify Use Raycast to compress this PDF and report the visual result.
```

`RC`, `Things`, `Apple Mail`, or another app/extension name alone does not activate Raycastify.

On first use, the setup wizard reports real stages and creates a shared per-user Wiki. It does not ask for a destination or show simulated percentages. Separate installs used by agents under the same OS user resolve the same Wiki and cache paths; subsequent invocations skip setup and consult the generated Wiki first.

On macOS, persistent knowledge is stored at `~/Library/Application Support/Raycastify/Wiki/` and disposable state at `~/Library/Caches/Raycastify/`. On Linux, the defaults are `$XDG_DATA_HOME/raycastify/Wiki/` and `$XDG_CACHE_HOME/raycastify/`, falling back to `~/.local/share` and `~/.cache`; configured XDG roots must be absolute. Home paths are resolved dynamically.

Internal catalog state is `capabilities.json`, refreshed when older than six hours and revalidated for the selected extension on each use. Reviewed evidence is kept separately as `evidence.json` in the cache root. Override raw/cache behavior with:

- `RAYCAST_EXTENSIONS_DIR`
- `RAYCASTIFY_CACHE_FILE`
- `RAYCASTIFY_CACHE_TTL_SECONDS`

Setup, selective lookup, and refresh:

```sh
python3 scripts/raycastify_capabilities.py setup
python3 scripts/raycastify_capabilities.py wiki-status
python3 scripts/raycastify_capabilities.py wiki-find "today todos"
python3 scripts/raycastify_capabilities.py wiki-refresh
```

The wizard reports `source`, `destination`, `migration`, and `generation` events when applicable, all backed by actual helper results. Completion includes extension/function/warning counts. A missing extension source requests an actionable `RAYCAST_EXTENSIONS_DIR`; an unwritable shared data directory fails clearly and never writes elsewhere.

First-use migration safely copies a prior skill-local `Wiki/` and compatible reviewed evidence from `~/.cache/raycastify/`. Originals are retained. Existing shared files always win; different contents are reported as conflicts rather than overwritten. Generated-page ownership remains defined by the generated `.index.json`, so refresh never treats unrelated notes as disposable. The catalog cache is regenerated instead of migrated.

### Local map contents

The supported raw source is per-extension package manifests plus implementation bundles/source maps. Raycastify derives an internal catalog and a cross-linked Markdown Wiki so requests do not rescan or load every installed source artifact.

| Level | Stored information |
| --- | --- |
| Extension | Identity, declared version availability, selected package metadata, extension preferences, manifest provenance |
| Command | Title, purpose, mode, relevant command metadata, arguments, command preferences |
| AI tool | Title, purpose, confirmation declaration, input schema and parameters |
| Wiki index | Links to every generated extension page with command/tool counts |
| Function page | Purpose, inputs, execution guidance, prerequisites, verification and source fingerprints |
| Internal route | Compact page pointer and search fields for selective Wiki reading |
| Evidence | Mechanism classification, extension-relative source hashes, inspection time and explicit verification state |

The shared `Wiki/` is local and outside the installed skill package. It contains `index.md`, extension pages, function pages, and a small generated search index. Refresh writes only changed generated pages, removes pages belonging to removed extensions, and does not delete unrelated user-created files. Cache, evidence, and Wiki writes use private permissions, atomic replacement, and a shared storage lock. Source-root fingerprints prevent incompatible catalogs or evidence from silently mixing.

Shortcuts, hotkeys, aliases, and user preference values are not collected. Manifest functions start as `metadata_only`; source inspection can promote them to `source_inspected`, and only a successful authorized execution can mark them `execution_verified`. Evidence remains local and becomes stale when its manifest or source changes.

To merge a reviewed evidence record:

```sh
python3 scripts/raycastify_capabilities.py record-evidence /path/to/local-evidence.json
```

Then run `wiki-refresh` so the relevant generated page reflects the finding. The JSON record contains exactly `extension_name`, `capability_kind`, `capability_name`, `classification`, `mechanism`, `source_files`, and `verification`. Source paths must be relative to the selected installed extension. This repository never ships a personal catalog, Wiki, or evidence file.

## Execution and authorization boundaries

Raycastify reads safe manifest metadata to select one extension, inspects only that extension's relevant bundle/source map, and runs a mechanism only when it is independently usable through the local host—for example, AppleScript/JXA, a documented local API, or an extension-bundled executable.

Manifest metadata is not user authorization. Raycastify does not bypass OS/app permissions, expose credentials, mutate Raycast configuration, or infer permission for consequential actions. File transformations preserve the original and require validation of the output.

Known mechanism patterns from development include Apple Mail through local files or `osascript`, Things Today through JXA, and PDF Compression through its bundled Swift executable. These are patterns, not permanent contracts: each selected installed implementation and its evidence state must be checked before execution.

## Test

```sh
python3 -m unittest discover -v
```

Tests use synthetic extension trees and do not read private user content or commit a local capability inventory.

## Privacy

The helper works locally. Your agent may send selected content to its model provider under your host settings. Review output before sharing logs or Wiki pages. Treat extension code as third-party software. Keep personal inventories and credentials outside the repository.

Raycastify is an independent project and is not affiliated with Raycast.

## Phase Two roadmap

The approved scope split and explicit deferrals are recorded in [ROADMAP.md](ROADMAP.md). Current discovery remains limited to locally installed extensions; the public catalog, global Find Extensions, Suggest Extensions, and other Phase Two work have not shipped.
