-- Current-season stamp on player rows (single-season DB; unique fpl_id stays).
-- predicted_points_version is for Step 2 optimize-cache invalidation.

ALTER TABLE player
ADD COLUMN IF NOT EXISTS season VARCHAR(16) NOT NULL DEFAULT '2026-27';

ALTER TABLE player
ADD COLUMN IF NOT EXISTS predicted_points_version VARCHAR(64);
