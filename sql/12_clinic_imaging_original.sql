ALTER TABLE clinic_image_assets
    ADD COLUMN IF NOT EXISTS original_for_asset_id uuid REFERENCES clinic_image_assets(asset_id),
    DROP CONSTRAINT IF EXISTS clinic_image_assets_status_check,
    DROP CONSTRAINT IF EXISTS clinic_image_assets_quality_status_check,
    DROP CONSTRAINT IF EXISTS clinic_image_assets_tenant_id_branch_id_thread_id_uploader__key;

UPDATE clinic_image_assets
SET quality_status=CASE WHEN quality_status='RETAKE' THEN 'INSUFFICIENT' ELSE quality_status END,
    description=replace(replace(description,'请由诊所确认是否需要重拍。',''),'请联系诊所确认是否需要重拍。','')
WHERE quality_status='RETAKE'
   OR (quality_status='UNDETERMINED' AND description LIKE '%请联系诊所确认是否需要重拍。%');

ALTER TABLE clinic_image_assets
    ADD CONSTRAINT clinic_image_assets_status_check
        CHECK (status IN ('PENDING_REVIEW','REVIEWED','REJECTED','RELEASED','REVOKED','ORIGINAL_UPLOADED','RETAKE_REQUIRED')),
    ADD CONSTRAINT clinic_image_assets_quality_status_check
        CHECK (quality_status IN ('CLEAR','INSUFFICIENT','UNDETERMINED'));

CREATE UNIQUE INDEX IF NOT EXISTS clinic_image_standard_digest_unique
    ON clinic_image_assets (tenant_id,branch_id,thread_id,uploader_role,modality,digest)
    WHERE original_for_asset_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS clinic_image_original_per_asset
    ON clinic_image_assets (original_for_asset_id) WHERE original_for_asset_id IS NOT NULL;
