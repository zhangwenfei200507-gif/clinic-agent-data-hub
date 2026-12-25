ALTER TABLE clinic_image_assets DROP CONSTRAINT IF EXISTS clinic_image_assets_uploader_role_check;
ALTER TABLE clinic_image_assets ADD CONSTRAINT clinic_image_assets_uploader_role_check
    CHECK (uploader_role IN ('PATIENT','DOCTOR','IMAGING'));
