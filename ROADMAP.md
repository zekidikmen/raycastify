# Raycastify roadmap

## Decision status

The design below is approved. The enriched local capability-map stage is implemented in the repository; installation remains a separate action.

The public extension catalog is explicitly deferred. Raycastify currently discovers only locally installed extensions; it does not yet provide global extension discovery or recommendations. No delivery schedule, background job, or automation has been requested.

## Scope map

| Scope | Status | Planned behavior and boundary |
| --- | --- | --- |
| Local installed-extension map | Current foundation | Use the existing cached map for efficient lookup of extensions installed on the local machine. Preserve its current time-based refresh, manual refresh, and selected-extension change/removal checks. |
| Enriched local capabilities | Implemented in repository | Locally installed entries include full declared command/tool hierarchy, useful inputs, a cached function route index, and provenance-backed execution/verification states. The existing local cache and refresh behavior remain. Shortcuts, hotkeys, aliases, and user preference values are excluded. |
| Public extension catalog | Explicitly deferred | Maintain a second lightweight catalog of all current extensions in the official Raycast open-source repository, including the source revision and catalog update time. Support periodic-on-use and manual refresh without implying background automation. |
| Find Extensions | Explicitly deferred | Search the public catalog when local lookup has no suitable installed capability, and present relevant official extension options. Global discovery has not shipped. |
| Suggest Extensions | Explicitly deferred | Recommend public extensions based on recurring work described by the user. Recommendations remain suggestions, not installation or execution claims. |
| Installation-free feasibility check | Explicitly deferred | Inspect an extension's public source on demand to assess whether its mechanism could work outside the Raycast runtime before installation. Source inspection is provisional; actual execution still requires local installation and verification of the installed manifest, mechanism, permissions, and result channel. |

Automatic extension installation remains out of scope.

## Other deferred Phase Two work

- Raycast Script Commands
- Contextual follow-up actions on rendered results
- Multi-extension workflows
- Deeplink handoff of agent-prepared data back to Raycast

Deeplinks are deferred, not rejected; they require a clear handoff contract and must remain distinct from a verified result returned to the conversation.
