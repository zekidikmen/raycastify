---
name: raycastify
description: Use only when the user's current request explicitly says Raycast or explicitly invokes $raycastify. Do not use for RC, an app name, or an extension name alone.
---

# Raycastify

Route an explicitly invoked request through an installed Raycast extension's real local mechanism and render the verified result in the agent conversation. Never use GUI or screen automation.

## Discover and select

Run `python3 scripts/raycastify_capabilities.py find "<extension or task>"` from this skill directory. The first use creates a private local cache; later uses refresh it after six hours by default and immediately recheck a selected extension for removal or manifest changes. Run `python3 scripts/raycastify_capabilities.py refresh` when the user requests a refresh. `RAYCAST_EXTENSIONS_DIR`, `RAYCASTIFY_CACHE_FILE`, and `RAYCASTIFY_CACHE_TTL_SECONDS` override portable defaults.

Use manifest identity, commands, arguments, AI tools, descriptions, and confirmation flags only for routing. If no extension matches, refresh once, then report that Raycast core built-ins are not present in the extension catalog.

Inspect only the selected extension's relevant compiled file or source map to establish the current method, inputs, side effects, and result shape. Prefer embedded original source in `.js.map` files. Classify the capability:

- `independent mechanism`: an available OS command, AppleScript/JXA, local database read, API, or bundled executable can be invoked safely outside Raycast.
- `Raycast runtime only`: it requires Raycast UI/runtime services and has no supported independent result channel.
- `launch only`: a command or deep link launches Raycast but cannot return a reliable result without UI automation.

Invoke only an independently verified underlying mechanism through available host tools. Do not execute a compiled extension bundle merely because it exports a command, and do not invent a CLI or replacement connector.

## Authorization and safety

The user's request is the authorization boundary. Manifest `confirmation: false` is never permission. Reads do not authorize sending, deleting, moving, publishing, purchasing, changing read state, or other consequential actions. Prepare safe reviewable work first and obtain any permission required by the conversation and host policy before a consequential final action.

Query the least data needed. Never reveal or cache credentials, tokens, account identifiers, private content, or configuration secrets. Preserve the Raycast configuration tree unchanged and never install or remove extensions. Respect macOS, application, filesystem, and service permissions; never bypass them.

For transformations, keep the source and write a separate result. Validate the artifact and relevant fidelity before reporting success. PDF compression in particular can be lossy and alter layout: confirm integrity and page count, render pages for visual comparison, and report both byte savings and visible changes.

## Result

Render the useful result in the agent conversation. State the selected manifest identity, the verified mechanism, what code inspection established, what actually ran, and how it was validated. Clearly report missing permissions, dependencies, authentication, fidelity, or result-channel limits.

Do not claim ordinary browser ChatGPT can run local extensions. This skill requires a local agent host with filesystem/process access to the installed extension's independent mechanism.
