# AI Multisport Coach for Home Assistant — canonical prerelease

RC6 adds paginated saved activity history and per-activity commentary from the scheduled daily coach review. Saved history and detail reads use no source or model request; newly synced recordings remain pending until their bounded review batch succeeds. A no-change review still saves commentary, while uncertain submissions require explicit recovery.

**2.0.0rc6** is a breaking canonical prerelease. Verify migration of your current installation before enabling the new writer. Use only the exact reviewed candidate source/image after its native amd64/aarch64 CI and anonymous-pull evidence are complete. Published version metadata remains authoritative; this branch is not a stable-release claim. Install or update manually.

The app starts the canonical setup/migration interface through HA ingress. A known HA user is required for setup writes. Fresh setup defaults to Advanced mode; Low-token keeps the same detailed canonical database while reducing model context. Existing legacy data opens a preservation/review workflow with durable preparation status, blockers and explicit handoff. Stop the prior scheduler/workers, keep a verified cold backup and the previous exact image, review the checkpoint, then activate one canonical writer. Do not overwrite or discard the old files.

The [canonical upgrade and rollback guide](https://github.com/domleblanc94/ai-running-coach/blob/v2.0.0rc6/docs/MIGRATION.md) describes the storage boundary. The [standalone guide](https://github.com/domleblanc94/ai-running-coach/blob/v2.0.0rc6/docs/STANDALONE.md) describes the same core without HA. Saved views do not dispatch a source/model/elevation call. Human Apply remains in the app; unknown provider submissions remain unknown.

For desktop MCP, use Settings → Desktop connector after canonical activation. Enable with an exact private bridge origin and explicit peer networks, copy the dedicated token once into a private desktop file, and use the [protocol-v2 launcher guide](https://github.com/domleblanc94/ai-running-coach/blob/v2.0.0rc6/docs/CONNECTOR_UPGRADE.md). Rotate/revoke invalidate the previous token immediately. Port 8100 is optional and disabled by default; browser ingress stays on 8099. An HA update does not update the desktop Python package or launcher. Keep the current desktop configuration until the new host's protocol-only check succeeds.

Course outlines/profiles work offline. Optional OpenStreetMap background tiles are off until explicitly enabled; enabling sends the visible map area to the tile provider. PDF/Markdown/calendar and structured workout FIT downloads use saved facts. Raw course geometry and private exports are human-only. Real current-data migration, coaching/race suitability, live source/elevation behavior and device/PacePro acceptance remain unverified by synthetic tests.

Previous versions are documented in the [historical legacy reference](docs/LEGACY_README.md).

A course import can admit one missing-height lookup after the upload disclosure and selected option; disabled/offline elevation and complete-height files do not dispatch it. Garmin authentication rejection pauses source work and shows action guidance in Connections and fixed host log messages, without credentials or provider response bodies.
