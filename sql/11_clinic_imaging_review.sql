ALTER TABLE clinic_image_assets
    ADD COLUMN IF NOT EXISTS quality_status text,
    ADD COLUMN IF NOT EXISTS approved_description text;

ALTER TABLE clinic_image_assets
    DROP CONSTRAINT IF EXISTS clinic_image_assets_status_check,
    DROP CONSTRAINT IF EXISTS clinic_image_assets_quality_status_check;

ALTER TABLE clinic_image_assets
    ADD CONSTRAINT clinic_image_assets_status_check
        CHECK (status IN ('PENDING_REVIEW','REVIEWED','REJECTED','RELEASED','REVOKED','ORIGINAL_UPLOADED','RETAKE_REQUIRED')),
    ADD CONSTRAINT clinic_image_assets_quality_status_check
        CHECK (quality_status IN ('CLEAR','RETAKE','INSUFFICIENT','UNDETERMINED'));

GRANT UPDATE (approved_description) ON clinic_image_assets TO clinic_service_role;
