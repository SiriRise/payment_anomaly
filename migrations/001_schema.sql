-- payment_anomaly: operational + knowledge base schema

DO $$ BEGIN
    CREATE TYPE document_status AS ENUM ('uploaded','processing','completed','failed');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE artifact_type AS ENUM ('pdf_upload','images_dir','report_docx');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE rule_package_status AS ENUM ('draft','published','archived');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- ========== OPERATIONAL ==========

CREATE TABLE IF NOT EXISTS users (
    id              BIGSERIAL PRIMARY KEY,
    login           VARCHAR(64) NOT NULL,
    password        TEXT NOT NULL,
    full_name       TEXT,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (login)
);

CREATE TABLE IF NOT EXISTS documents (
    id                  UUID PRIMARY KEY,
    employee_id         BIGINT NOT NULL REFERENCES users(id),
    original_filename   TEXT NOT NULL DEFAULT 'document.pdf',
    status              document_status NOT NULL DEFAULT 'uploaded',
    use_gpu             BOOLEAN NOT NULL DEFAULT FALSE,
    uploaded_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at        TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_documents_employee ON documents(employee_id);
CREATE INDEX IF NOT EXISTS idx_documents_uploaded ON documents(uploaded_at DESC);

CREATE TABLE IF NOT EXISTS document_segments (
    id              BIGSERIAL PRIMARY KEY,
    document_id     UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    doc_idx         INT NOT NULL,
    page_from       INT,
    page_to         INT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (document_id, doc_idx)
);

CREATE TABLE IF NOT EXISTS document_artifacts (
    id              BIGSERIAL PRIMARY KEY,
    document_id     UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    artifact_type   artifact_type NOT NULL,
    file_path       TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (document_id, artifact_type)
);

CREATE TABLE IF NOT EXISTS validation_runs (
    id              BIGSERIAL PRIMARY KEY,
    document_id     UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    segment_id      BIGINT REFERENCES document_segments(id) ON DELETE SET NULL,
    doc_idx         INT,
    package_id      INT,
    checked_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    tables_checked  INT NOT NULL DEFAULT 0,
    rows_checked    INT NOT NULL DEFAULT 0,
    errors_count    INT NOT NULL DEFAULT 0,
    ui_payload      JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_validation_runs_document ON validation_runs(document_id, checked_at DESC);

CREATE TABLE IF NOT EXISTS validation_findings (
    id                  BIGSERIAL PRIMARY KEY,
    run_id              BIGINT NOT NULL REFERENCES validation_runs(id) ON DELETE CASCADE,
    rule_definition_id  INT,
    error_type          VARCHAR(64) NOT NULL,
    severity            SMALLINT NOT NULL DEFAULT 1,
    page                INT,
    doc_idx             INT,
    qr_idx              INT,
    table_idx           INT,
    row_num             INT,
    col_num             INT,
    message             TEXT,
    field_name          VARCHAR(64),
    expected_value      TEXT,
    actual_value        TEXT,
    qr_data             JSONB,
    table_data          JSONB,
    diffs               JSONB,
    coords              JSONB,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_validation_findings_run ON validation_findings(run_id);

-- ========== KNOWLEDGE BASE ==========

CREATE TABLE IF NOT EXISTS kb_fields (
    id          SERIAL PRIMARY KEY,
    code        VARCHAR(64) NOT NULL UNIQUE,
    label_ru    TEXT NOT NULL,
    source      VARCHAR(16) NOT NULL DEFAULT 'any',
    normalize   VARCHAR(32) NOT NULL DEFAULT 'trim'
);

CREATE TABLE IF NOT EXISTS rule_packages (
    id              SERIAL PRIMARY KEY,
    code            VARCHAR(64) NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    table_type      VARCHAR(32),
    max_col         INT,
    version         INT NOT NULL DEFAULT 1,
    status          rule_package_status NOT NULL DEFAULT 'draft',
    tolerance       NUMERIC(10,4) NOT NULL DEFAULT 0.50,
    valid_from      TIMESTAMPTZ,
    valid_to        TIMESTAMPTZ,
    published_at    TIMESTAMPTZ,
    published_by    BIGINT REFERENCES users(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS rule_definitions (
    id               SERIAL PRIMARY KEY,
    package_id       INT NOT NULL REFERENCES rule_packages(id) ON DELETE CASCADE,
    rule_code        VARCHAR(64) NOT NULL,
    rule_type        VARCHAR(32) NOT NULL,
    definition       JSONB NOT NULL DEFAULT '{}'::jsonb,
    severity         SMALLINT NOT NULL DEFAULT 4,
    message_template TEXT,
    sort_order       INT NOT NULL DEFAULT 0,
    is_active        BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (package_id, rule_code)
);

CREATE TABLE IF NOT EXISTS rule_package_assignments (
    id              SERIAL PRIMARY KEY,
    table_type      VARCHAR(32) NOT NULL,
    max_col         INT NOT NULL,
    package_id      INT NOT NULL REFERENCES rule_packages(id) ON DELETE CASCADE,
    priority        INT NOT NULL DEFAULT 0,
    UNIQUE (table_type, max_col)
);

-- FK deferred (rule_packages must exist first)
DO $$ BEGIN
    ALTER TABLE validation_runs
        ADD CONSTRAINT validation_runs_package_id_fkey
        FOREIGN KEY (package_id) REFERENCES rule_packages(id);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    ALTER TABLE validation_findings
        ADD CONSTRAINT validation_findings_rule_definition_id_fkey
        FOREIGN KEY (rule_definition_id) REFERENCES rule_definitions(id);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
