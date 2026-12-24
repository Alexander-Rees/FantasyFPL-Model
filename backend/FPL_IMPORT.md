# FPL squad import · design notes and proposals

The hosted profile supports an optional preview and confirmed sync via the private V12 migration. See infra/hosted/README.md for rollout.

## Hosted preview

Build the owner image with `SQUAD=true` and run with `HOSTED_SQUAD_ENABLED=true`. Set `HOSTED_FPL_PREVIEW_ENABLED=true` at runtime to advertise `previewEnabled` on the existing squad read. Omission disables previews. No additional database grants are required.

The browser sends a bearer token and a numeric `X-FPL-Entry-ID` header to `GET /api/v1/me/squad/preview`. The API verifies the owner mapping before fetching public gameweek data. Each instance admits one preview per owner per 30 seconds. Restarting clears this limit. Error responses include 429 with Retry-After for local throttling.

The result uses public FPL element IDs from the same bootstrap roster as the current gameweek. It contains no local player IDs. Post-deadline transfers may be absent. The optional sync returns an X-Squad-Confirmation header on preview. POST it to `/api/v1/me/squad/sync` within five minutes. The API accepts only the server-held snapshot. V12 checks the linked owner, revision, season, FPL IDs and positions before recording the previous squad and replacing the picks.

## Flow

1. `FplImportService.importSquad(userId, entryId)` (not transactional) validates input and checks the user exists.
2. `FplApiClient` (own RestTemplate, connect 5 s / read 10 s, no retries) reads `bootstrap-static` for the single `events[].is_current` gameweek, then `entry/{id}/event/{gw}/picks/`.
3. `FplResponseParser` validates the JSON: `entry_history.event` equals the requested gameweek, `entry_history.bank` is an integer 0–2000 tenths, optional `value`, optional `active_chip`, exactly 15 picks with unique `element` and `position` 1–15, multiplier 0–3, boolean captaincy flags, exactly one captain and one vice-captain, both in positions 1–11 and distinct.
4. `FplSquadWriter.replaceSquad` (`@Transactional`, separate bean) resolves every pick to an active-season player (`FPL_SEASON`, default `2026-27`), checks squad composition 2/5/5/3 and XI limits (1 GK, 3–5 DEF, 2–5 MID, 1–3 FWD), then replaces `team_players` and sets `team.budget = bank / 10`.

Any failure throws `FplImportException` with a `Reason` and a user-safe message before or inside the write transaction, so the saved squad is unchanged. No HTTP request runs inside a transaction.

Configuration (all optional): `fpl.api.base-url`, `fpl.api.connect-timeout`, `fpl.api.read-timeout`, `FPL_SEASON`.

## Proposed schema changes (for lead review, not implemented)

`team_players` is an unordered join table and `team.budget` is the only financial field, so lineup metadata in `ImportedLineupDTO` is returned but not persisted.

Additive, nullable, safe to deploy before the code that writes them:

```sql
-- Vxx__team_lineup_metadata.sql (number to be assigned against the private ledger)
ALTER TABLE team_players ADD COLUMN squad_position SMALLINT;   -- 1..15, 1..11 = XI
ALTER TABLE team_players ADD COLUMN multiplier SMALLINT;       -- 0..3
ALTER TABLE team_players ADD COLUMN is_captain BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE team_players ADD COLUMN is_vice_captain BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE team ADD COLUMN bank_tenths INTEGER;               -- FPL entry_history.bank
ALTER TABLE team ADD COLUMN squad_value_tenths INTEGER;        -- FPL entry_history.value
ALTER TABLE team ADD COLUMN lineup_gameweek INTEGER;
ALTER TABLE team ADD COLUMN lineup_season VARCHAR(16);
ALTER TABLE team ADD COLUMN active_chip VARCHAR(32);
ALTER TABLE team ADD COLUMN imported_at TIMESTAMPTZ;

-- Enforce after backfill or once every writer sets them:
-- CREATE UNIQUE INDEX ux_team_players_position ON team_players (team_id, squad_position)
--   WHERE squad_position IS NOT NULL;
-- CREATE UNIQUE INDEX ux_team_captain ON team_players (team_id) WHERE is_captain;
-- CREATE UNIQUE INDEX ux_team_vice ON team_players (team_id) WHERE is_vice_captain;
-- ALTER TABLE team_players ADD CONSTRAINT ck_squad_position CHECK (squad_position BETWEEN 1 AND 15);
```

The JPA mapping would move from `@ManyToMany List<Player>` to a `TeamPlayer` entity with these columns. Existing rows keep nulls; the hosted read stays id/name/position/team until the UI opts in. Keep `team.budget` for compatibility. Store money as integer tenths, never derived from current prices. Do not store the FPL entry ID until there is an agreed privacy position for it.

## Proposed integration contract

`POST /api/v1/team/import/fpl-entry` currently returns `200` with the Team or `400 {message}` for every failure, which the legacy UI handles. Proposed mapping for the hosted owner route, without changing the legacy contract:

| Reason | Status | Notes |
|---|---|---|
| INVALID_REQUEST | 400 | |
| USER_NOT_FOUND, ENTRY_NOT_FOUND | 404 | Same body shape for both |
| NO_CURRENT_GAMEWEEK, UNKNOWN_PLAYER, WRONG_SEASON | 409 | Last two mean player data needs a refresh |
| INVALID_SQUAD | 422 | |
| RATE_LIMITED | 503 | `Retry-After` from `retryAfterSeconds` when present |
| UPSTREAM_ERROR, MALFORMED_RESPONSE, GAMEWEEK_MISMATCH, INVALID_BANK | 502 | |
| UPSTREAM_TIMEOUT | 504 | |

Body: `{"code": "<Reason>", "message": "<user-safe message>"}`. Success body: `{"team": {id, name, budget, players[]}, "lineup": ImportedLineupDTO}`. Map any non-`FplImportException` to a generic 500 without `e.getMessage()`; the legacy controller currently echoes raw messages.

Before enabling hosted import: owner-scoped route from the verified subject (no `userId` parameter), explicit overwrite confirmation (for example an `If-Match` team revision or `confirmReplace=true`), per-owner rate limit, and an audit record of the previous lineup for undo.

## Limitations

- No retries or backoff; the owner retries manually.
- The configured client caps bootstrap at 8 MiB and picks at 128 KiB. JSON parsing still requires memory beyond the response size.
- Connect timeout is configured but only connection refusal is tested; an unroutable-host test would be slow and flaky.
- Club limit (max 3) is not checked: FPL allows it after real-world transfers.
- Pre-season (no current gameweek) imports are refused.
- Player data must be refreshed for the active season before import; stale or misclassified positions are rejected, not corrected.
