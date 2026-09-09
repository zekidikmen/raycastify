# Raycastify

Raycastify lets a local coding agent route an explicitly requested task through the real underlying mechanism of an installed Raycast extension, then render the verified result in the conversation. It does not automate Raycast's GUI and does not turn compiled extensions into generic CLIs.

## Requirements

- macOS with Raycast extensions installed
- A local Codex-compatible agent with filesystem and process access
- Python 3.10 or newer
- Any permission, application, account, or local executable required by the selected extension

Ordinary browser ChatGPT cannot execute local extension mechanisms. Raycast core built-ins are also outside the installed-extension manifest tree.

## Install

This repository is private. Authenticate GitHub CLI, then clone it directly as the skill:

```sh
mkdir -p ~/.codex/skills
gh repo clone zekidikmen/Raycastify ~/.codex/skills/raycastify
```

Restart or refresh the local agent's skill discovery after installation. The repository contains no machine-specific extension inventory; discovery happens locally on first use.

## Use

Invoke it explicitly and name Raycast in the request:

```text
$raycastify Use Raycast to show my Things Today list here.
Use Raycast to compress this PDF and report the visual result.
```

`RC`, `Things`, `Apple Mail`, or another app/extension name alone does not activate Raycastify.

The capability catalog is created at `~/.cache/raycastify/capabilities.json`, refreshed when older than six hours, and revalidated for the selected extension on each use. The cache records its last update time. Override defaults with:

- `RAYCAST_EXTENSIONS_DIR`
- `RAYCASTIFY_CACHE_FILE`
- `RAYCASTIFY_CACHE_TTL_SECONDS`

Manual inspection and refresh:

```sh
python3 scripts/raycastify_capabilities.py status
python3 scripts/raycastify_capabilities.py refresh
python3 scripts/raycastify_capabilities.py find "Things"
python3 scripts/raycastify_capabilities.py route "today todos"
```

The helper writes the cache atomically with user-only permissions. Invalid manifests become warnings while valid entries remain usable. Missing roots and local I/O failures return a clear non-zero error.

### Local map contents

The supported configuration source is per-extension package manifests plus implementation bundles/source maps. Raycastify derives a small unified local cache so function requests do not rescan every installed manifest and source artifact.

| Level | Stored information |
| --- | --- |
| Extension | Identity, declared version availability, selected package metadata, extension preferences, manifest provenance |
| Command | Title, purpose, mode, relevant command metadata, arguments, command preferences |
| AI tool | Title, purpose, confirmation declaration, input schema and parameters |
| Route | Compact extension/function identity, purpose, mode and evidence state for fast cached matching |
| Evidence | Mechanism classification, extension-relative source hashes, inspection time and explicit verification state |

Shortcuts, hotkeys, aliases, and user preference values are not collected. Manifest functions start as `metadata_only`; source inspection can promote them to `source_inspected`, and only a successful authorized execution can mark them `execution_verified`. Evidence is stored separately at `~/.cache/raycastify/evidence.json`, remains local, and becomes stale when its manifest or source changes.

To merge a reviewed evidence record:

```sh
python3 scripts/raycastify_capabilities.py record-evidence /path/to/local-evidence.json
```

The JSON record contains exactly `extension_name`, `capability_kind`, `capability_name`, `classification`, `mechanism`, `source_files`, and `verification`. Source paths must be relative to the selected installed extension. This repository never ships a personal capability map or evidence file.

## Execution and authorization boundaries

Raycastify reads safe manifest metadata to select one extension, inspects only that extension's relevant bundle/source map, and runs a mechanism only when it is independently usable through the local host—for example, AppleScript/JXA, a documented local API, or an extension-bundled executable.

Manifest metadata is not user authorization. Raycastify does not bypass OS/app permissions, expose credentials, mutate Raycast configuration, or infer permission for consequential actions. File transformations preserve the original and require validation of the output.

Known mechanism patterns from development include Apple Mail through local files or `osascript`, Things Today through JXA, and PDF Compression through its bundled Swift executable. These are patterns, not permanent contracts: each selected installed implementation and its evidence state must be checked before execution.

## Test

```sh
python3 -m unittest discover -v
```

Tests use synthetic extension trees and do not read private user content or commit a local capability inventory.

## Phase Two roadmap

The approved scope split and explicit deferrals are recorded in [ROADMAP.md](ROADMAP.md). Current discovery remains limited to locally installed extensions; the public catalog, global Find Extensions, Suggest Extensions, and other Phase Two work have not shipped.
