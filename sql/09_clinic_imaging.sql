CREATE TABLE IF NOT EXISTS clinic_image_assets (
    asset_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id text NOT NULL,
    branch_id text NOT NULL,
    thread_id uuid NOT NULL,
    patient_uuid uuid NOT NULL REFERENCES patient_master_index(patient_uuid),
    uploader_role text NOT NULL CHECK (uploader_role IN ('PATIENT','IMAGING')),
    uploader_id text NOT NULL,
    modality text NOT NULL CHECK (modality IN ('PHOTO','PANORAMIC','PERIAPICAL','OTHER')),
    mime_type text NOT NULL CHECK (mime_type = 'image/png'),
    width integer NOT NULL CHECK (width > 0),
    height integer NOT NULL CHECK (height > 0),
    byte_size integer NOT NULL CHECK (byte_size BETWEEN 1 AND 8388608),
    digest text NOT NULL CHECK (length(digest) = 64),
    source_digest text NOT NULL CHECK (length(source_digest) = 64),
    image_data bytea NOT NULL CHECK (octet_length(image_data) = byte_size),
    description text NOT NULL,
    description_mode text NOT NULL CHECK (description_mode IN ('TECHNICAL','SYNTHETIC_VISION')),
    status text NOT NULL DEFAULT 'PENDING_REVIEW' CHECK (status IN ('PENDING_REVIEW','REVIEWED','RELEASED','REVOKED')),
    review_note text,
    reviewed_by text,
    reviewed_at timestamptz,
    released_by text,
    released_at timestamptz,
    revoked_by text,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id,thread_id) REFERENCES clinic_consult_threads(tenant_id,thread_id),
    UNIQUE (tenant_id,branch_id,thread_id,uploader_role,modality,digest)
);

CREATE INDEX IF NOT EXISTS clinic_image_patient_status ON clinic_image_assets(tenant_id,branch_id,patient_uuid,status,created_at DESC);
ALTER TABLE clinic_image_assets ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS clinic_image_tenant ON clinic_image_assets;
CREATE POLICY clinic_image_tenant ON clinic_image_assets
    USING (tenant_id=current_setting('app.current_tenant_id',true))
    WITH CHECK (tenant_id=current_setting('app.current_tenant_id',true));
GRANT SELECT,INSERT ON clinic_image_assets TO clinic_service_role;
GRANT UPDATE (status,review_note,reviewed_by,reviewed_at,released_by,released_at,revoked_by,revoked_at)
    ON clinic_image_assets TO clinic_service_role;

-- 诊所受限角色只可校验已关联档案存在性与合成标记，不能读取患者主索引内容。
CREATE OR REPLACE FUNCTION clinic_image_patient_is_synthetic(target uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
    SELECT is_synthetic FROM public.patient_master_index
    WHERE patient_uuid=target AND tenant_id=current_setting('app.current_tenant_id',true) AND NOT is_deleted
$$;
REVOKE ALL ON FUNCTION clinic_image_patient_is_synthetic(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION clinic_image_patient_is_synthetic(uuid) TO clinic_service_role;
