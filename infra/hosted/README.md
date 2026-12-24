# Hosted trial

This directory is intentionally outside Spring's automatic Flyway location. Reserve V11 for the hosted database. Never point the development profile at the hosted database.

## Before provisioning

1. Confirm no payment method, enough shared free instance hours for **both** services, remaining builds and bandwidth, and the reset date. Stop if any allowance is uncertain. Verify Hobby and Actions spending controls separately. No scheduled keep-alives.
2. Run `make test`, `scripts/test-hosted-owner.sh` and `scripts/test-hosted.sh`. Record readiness time separately from the functional verdict. The default gate requires readiness in under 90 seconds. A longer HOSTED_TIMEOUT is for diagnosis only.
3. Rehearse a fresh encrypted backup and compare the saved IDs. Verify protected main and the tested revision. Use manual promotion with Blueprint auto-sync disabled. Applying a Blueprint can start a build immediately even with automatic deploys off.

## Hosted image

The hosted Dockerfile builds the existing Spring Boot application as a GraalVM native executable. The regular JVM Dockerfile remains available for development. Build on the target architecture. The compiler runs separately from the 512 MiB service and needs several GiB during the build. Check build minutes before any remote build.

Spring AOT decides which conditional beans exist at **build time**. The Blueprint defaults to a health-only build. For an owner release, build with `--build-arg SQUAD=true` and set `HOSTED_SQUAD_ENABLED=true` at runtime. Never pass credentials as build arguments. An image and flag mismatch stops startup. Run `HOSTED_TEST_SQUAD=true scripts/test-hosted.sh` to test startup with the protected route and verify an unauthenticated GET returns 401. This test uses fixture origins and cannot verify real token issuance, JWKS retrieval or TLS to the provider.

## Health trial

Review `infra/hosted/render.yaml` from the repository root. Supply JDBC connection settings in Render only. Use a dedicated login with CONNECT, no table access, no elevated memberships, no bypass of RLS and read-only transactions. Verify TLS with sslmode=verify-full and the provider CA. Use the session pooler if direct IPv6 is unavailable. Never use migration credentials in the container.

The platform checks liveness. Separately require HTTP 200 on /actuator/health/readiness before promotion. Measure fresh and post-idle readiness and check that /api/v1/me/squad and legacy routes return 403. Record the deployed SHA. Suspend the trial if it risks shared quotas.

## Owner trial

1. Verify asymmetric signing via the project's public JWKS, turn off signup and configure exact redirects for /team and /auth/recovery. Require independent confirmation of the invited identity and existing numeric account. Never infer ownership from team size.
2. Review RLS and effective grants including PUBLIC. Verify the existing public schema and history against the rehearsed snapshot. Keep the legacy public history unchanged. Use a separate Flyway ledger with default schema `private`, location `filesystem:infra/hosted` only, validation enabled and clean disabled. Run V11 once through a protected migration job with a role authorized to create the reader group. Include both public and private schemas in subsequent backups. Confirm no changed picks. Run link-owner.sql using psql with verified subject and legacy_id variables. Grant fpl_squad_reader only to the dedicated API login. Check permissions with that login before enabling reads.
3. Set SUPABASE_ISSUER to the exact HTTPS project origin plus /auth/v1, SUPABASE_JWT_ALGORITHM to ES256 or RS256 as verified, HOSTED_FRONTEND_ORIGIN to the exact HTTPS origin without a trailing slash and HOSTED_SQUAD_ENABLED to true. Redeploy manually. Test unauthenticated, unmapped, and mapped GET requests before promoting the UI.
4. Use frontend as Vercel root with the production-only REACT_APP_API_BASE_URL, REACT_APP_SUPABASE_URL and REACT_APP_SUPABASE_PUBLISHABLE_KEY. Both URLs are origins. Disable preview builds. Check /team after idle, recovery in the initiating browser, renewal and logout. The hosted build excludes the legacy UI.
5. Roll back by revoking reader membership and deploying the verified health-only image with HOSTED_SQUAD_ENABLED=false. Preserve mappings and all application rows for investigation. Keep writes and AI disabled.

## Owner squad sync (V12)

Back up and restore the application schemas first. From private V11, validate and apply only V12 through the same private Flyway ledger. Keep the public ledger unchanged. The owner login keeps its read-only default and has no direct table writes. The migration grants the reader group execution of one private function. The API opens a read-write transaction only for this call.

After migration, set HOSTED_SQUAD_SYNC_ENABLED=true on the owner API with previews enabled and FPL_SEASON set to the roster season. Deploy backend before frontend. Preview creates a single-use confirmation valid for five minutes on the single running instance. Restarting requires previewing again. The owner must explicitly replace the saved squad. This never changes the official FPL team.

Disable the flag and redeploy to stop sync while retaining reads. For an emergency database stop revoke EXECUTE on private.sync_squad(uuid,bigint,text,jsonb) from fpl_squad_reader. History in private.squad_history holds the previous internal IDs and budget plus the confirmed lineup. For operator recovery, lock the matched owner and team, verify the revision, restore the previous IDs and budget in one transaction, and advance the revision to invalidate any pending preview. Never reset a revision or overwrite a later sync. Test with scripts/test-hosted-owner.sh.
