# Hosted trial

This directory is intentionally outside Spring's automatic Flyway location. Reserve V11 for the hosted database. Never point the development profile at the hosted database.

## Before provisioning

1. Confirm no payment method, enough shared free instance hours for **both** services, remaining builds and bandwidth, and the reset date. Stop if any allowance is uncertain. Verify Hobby and Actions spending controls separately. No scheduled keep-alives.
2. Run `make test`, `scripts/test-hosted-owner.sh` and `scripts/test-hosted.sh`. Record readiness time separately from the functional verdict. The 90 second UX budget is stricter than the smoke timeout.
3. Rehearse a fresh encrypted backup and compare the saved IDs. Verify protected main and the tested revision. Use manual promotion with Blueprint auto-sync disabled. Applying a Blueprint can start a build immediately even with automatic deploys off.

## Health trial

Review `infra/hosted/render.yaml` from the repository root. Supply JDBC connection settings in Render only. Use a dedicated login with CONNECT, no table access, no elevated memberships, no bypass of RLS and read-only transactions. Verify TLS with sslmode=verify-full and the provider CA. Use the session pooler if direct IPv6 is unavailable. Never use migration credentials in the container.

The platform checks liveness. Separately require HTTP 200 on /actuator/health/readiness before promotion. Measure fresh and post-idle readiness and check that /api/v1/me/squad and legacy routes return 403. Record the deployed SHA. Suspend the trial if it risks shared quotas.

## Owner trial

1. Verify asymmetric signing via the project's public JWKS, turn off signup and configure exact redirects for /team and /auth/recovery. Require independent confirmation of the invited identity and existing numeric account. Never infer ownership from team size.
2. Review RLS and effective grants including PUBLIC. From a protected migration job, validate the original V1–V10 history and include this directory as an additional Flyway location. Run V11 once with a migration role authorized to create the reader group. Confirm no changed picks. Run link-owner.sql using psql with verified subject and legacy_id variables. Grant fpl_squad_reader only to the dedicated API login. Check permissions with that login before enabling reads.
3. Set SUPABASE_ISSUER to the exact HTTPS project origin plus /auth/v1, SUPABASE_JWT_ALGORITHM to ES256 or RS256 as verified, HOSTED_FRONTEND_ORIGIN to the exact HTTPS origin without a trailing slash and HOSTED_SQUAD_ENABLED to true. Redeploy manually. Test unauthenticated, unmapped, and mapped GET requests before promoting the UI.
4. Use frontend as Vercel root with the production-only REACT_APP_API_BASE_URL, REACT_APP_SUPABASE_URL and REACT_APP_SUPABASE_PUBLISHABLE_KEY. Both URLs are origins. Disable preview builds. Check /team after idle, recovery in the initiating browser, renewal and logout. The hosted build excludes the legacy UI.
5. Roll back by disabling the flag, redeploying the verified health-only revision and revoking reader membership. Preserve mappings and all application rows for investigation. Keep writes and AI disabled.
