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
```

The helper writes the cache atomically with user-only permissions. Invalid manifests become warnings while valid entries remain usable. Missing roots and local I/O failures return a clear non-zero error.

## Execution and authorization boundaries

Raycastify reads safe manifest metadata to select one extension, inspects only that extension's relevant bundle/source map, and runs a mechanism only when it is independently usable through the local host—for example, AppleScript/JXA, a documented local API, or an extension-bundled executable.

Manifest metadata is not user authorization. Raycastify does not bypass OS/app permissions, expose credentials, mutate Raycast configuration, or infer permission for consequential actions. File transformations preserve the original and require validation of the output.

Known verified mechanism patterns from development include Apple Mail through `osascript`, Things Today through JXA, and PDF Compression through its bundled Swift executable. These are patterns, not permanent contracts: the installed manifest and implementation are rechecked before every actual execution.

## Test

```sh
python3 -m unittest discover -v
```

Tests use synthetic extension trees and do not read private user content or commit a local capability inventory.

## Phase Two roadmap

Not implemented in Phase One:

- Raycast Script Commands
- Contextual follow-up actions on rendered results
- Multi-extension workflows
- Find Extensions: search the local capability map first; when nothing suitable is installed, discover options in the official Raycast Store and present Store links. A Store listing does not prove Raycastify can execute the extension—the installed manifest and underlying mechanism must be verified locally after installation. Automatic extension installation remains out of scope.
- Deeplink handoff of agent-prepared data back to Raycast

Deeplinks are deferred, not rejected; they require a clear handoff contract and must remain distinct from a verified result returned to the conversation.
