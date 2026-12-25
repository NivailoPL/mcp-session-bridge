-- Structure of a database created by Bridge commit b38bcc1 (2026-08-10), schema version 2.
-- A record of what existed then: never update it to match newer code.

CREATE TABLE access_tokens (
                    token_hash TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    scopes TEXT NOT NULL,
                    resource TEXT,
                    expires_at INTEGER,
                    created_at INTEGER NOT NULL,
                    revoked_at INTEGER
                );

CREATE TABLE app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );

CREATE TABLE auth_challenges (
                    challenge TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    redirect_uri TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    state TEXT,
                    code_challenge TEXT NOT NULL,
                    resource TEXT,
                    expires_at INTEGER NOT NULL
                );

CREATE TABLE auth_codes (
                    code_hash TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    redirect_uri TEXT NOT NULL,
                    scopes TEXT NOT NULL,
                    code_challenge TEXT NOT NULL,
                    resource TEXT,
                    expires_at INTEGER NOT NULL,
                    used_at INTEGER
                );

CREATE TABLE clients (
                    client_id TEXT PRIMARY KEY,
                    client_secret_hash TEXT,
                    auth_method TEXT NOT NULL,
                    redirect_uris TEXT NOT NULL,
                    grant_types TEXT NOT NULL,
                    response_types TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    client_name TEXT,
                    created_at INTEGER NOT NULL,
                    secret_expires_at INTEGER
                );

CREATE TABLE exchange_admin_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    exchange_id INTEGER NOT NULL,
                    session_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    before_json TEXT,
                    after_json TEXT,
                    created_at INTEGER NOT NULL
                );

CREATE TABLE exchanges (
                    exchange_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    user_message TEXT NOT NULL,
                    assistant_response TEXT NOT NULL,
                    assistant_created_at INTEGER NOT NULL,
                    created_at INTEGER NOT NULL,
                    assistant_masked_at INTEGER,
                    deleted_at INTEGER,
                    deleted_reason TEXT,
                    edited_at INTEGER,
                    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
                );

CREATE TABLE graph_extraction_concepts (
                    extraction_concept_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    extraction_id INTEGER NOT NULL,
                    ordinal INTEGER NOT NULL,
                    canonical_name TEXT NOT NULL,
                    concept_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    FOREIGN KEY(extraction_id) REFERENCES graph_extractions(extraction_id) ON DELETE CASCADE,
                    UNIQUE(extraction_id, ordinal)
                );

CREATE TABLE graph_extraction_evidence (
                    evidence_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    extraction_concept_id INTEGER NOT NULL,
                    exchange_id INTEGER NOT NULL,
                    quote TEXT NOT NULL,
                    FOREIGN KEY(extraction_concept_id) REFERENCES graph_extraction_concepts(extraction_concept_id) ON DELETE CASCADE,
                    FOREIGN KEY(exchange_id) REFERENCES exchanges(exchange_id)
                );

CREATE TABLE graph_extractions (
                    extraction_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id INTEGER NOT NULL UNIQUE,
                    session_id TEXT NOT NULL,
                    source_exchange_id INTEGER NOT NULL,
                    profile_id INTEGER NOT NULL,
                    schema_version TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    FOREIGN KEY(job_id) REFERENCES graph_jobs(job_id),
                    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE,
                    FOREIGN KEY(source_exchange_id) REFERENCES exchanges(exchange_id),
                    FOREIGN KEY(profile_id) REFERENCES graph_extractor_profiles(profile_id)
                );

CREATE TABLE graph_extractor_drafts (
                    draft_id INTEGER PRIMARY KEY CHECK (draft_id = 1),
                    base_profile_id INTEGER NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    effort TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    max_concepts INTEGER NOT NULL,
                    inactivity_hours INTEGER NOT NULL,
                    include_sensitive INTEGER NOT NULL DEFAULT 0,
                    updated_by TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,
                    FOREIGN KEY(base_profile_id) REFERENCES graph_extractor_profiles(profile_id)
                );

CREATE TABLE graph_extractor_profiles (
                    profile_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    version INTEGER NOT NULL UNIQUE,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    effort TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    max_concepts INTEGER NOT NULL,
                    inactivity_hours INTEGER NOT NULL,
                    include_sensitive INTEGER NOT NULL DEFAULT 0,
                    schema_version TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );

CREATE TABLE graph_jobs (
                    job_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    source_exchange_id INTEGER NOT NULL,
                    profile_id INTEGER NOT NULL,
                    schema_version TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    available_at INTEGER NOT NULL,
                    lease_owner TEXT,
                    lease_expires_at INTEGER,
                    started_at INTEGER,
                    completed_at INTEGER,
                    error_code TEXT,
                    error_message TEXT,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE,
                    FOREIGN KEY(source_exchange_id) REFERENCES exchanges(exchange_id),
                    FOREIGN KEY(profile_id) REFERENCES graph_extractor_profiles(profile_id),
                    UNIQUE(session_id, source_exchange_id, profile_id, schema_version)
                );

CREATE TABLE graph_lab_runs (
                    lab_run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    source_exchange_id INTEGER NOT NULL,
                    settings_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    error_code TEXT,
                    error_message TEXT,
                    created_by TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    started_at INTEGER,
                    completed_at INTEGER,
                    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE,
                    FOREIGN KEY(source_exchange_id) REFERENCES exchanges(exchange_id)
                );

CREATE TABLE graph_session_current (
                    session_id TEXT PRIMARY KEY,
                    extraction_id INTEGER NOT NULL UNIQUE,
                    updated_at INTEGER NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE,
                    FOREIGN KEY(extraction_id) REFERENCES graph_extractions(extraction_id)
                );

CREATE TABLE output_probe_runs (
                    run_id TEXT PRIMARY KEY,
                    harness_label TEXT NOT NULL,
                    content_profile TEXT NOT NULL,
                    target_chars INTEGER NOT NULL,
                    payload_char_count INTEGER NOT NULL,
                    server_result_json_chars INTEGER NOT NULL,
                    block_count INTEGER NOT NULL,
                    block_size INTEGER NOT NULL,
                    tool_output_mode TEXT NOT NULL DEFAULT 'maximum_compatibility',
                    blocks_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_class TEXT,
                    observed_canaries_json TEXT NOT NULL DEFAULT '[]',
                    matched_checkpoints_json TEXT NOT NULL DEFAULT '[]',
                    last_complete_block_index INTEGER,
                    last_complete_canary TEXT,
                    noticed_truncation INTEGER NOT NULL DEFAULT 0,
                    notes TEXT NOT NULL DEFAULT '',
                    created_by TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    reported_at INTEGER
                );

CREATE TABLE probe (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_by TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );

CREATE TABLE refresh_tokens (
                    token_hash TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    scopes TEXT NOT NULL,
                    resource TEXT,
                    expires_at INTEGER,
                    created_at INTEGER NOT NULL,
                    revoked_at INTEGER
                );

CREATE TABLE schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at INTEGER NOT NULL
                );

CREATE TABLE search_dirty_documents (
                    document_key TEXT PRIMARY KEY, changed_at INTEGER NOT NULL
                );

CREATE TABLE search_documents (
                    document_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_key TEXT NOT NULL UNIQUE,
                    source_kind TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    session_id TEXT,
                    group_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    subtitle TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    source_timestamp INTEGER NOT NULL,
                    content_hash TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );

CREATE VIRTUAL TABLE search_documents_fts USING fts5(
                    title, content, content='search_documents',
                    content_rowid='document_id', tokenize='unicode61 remove_diacritics 2'
                );

CREATE TABLE search_index_state (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                    active_generation INTEGER, status TEXT NOT NULL DEFAULT 'empty',
                    document_count INTEGER NOT NULL DEFAULT 0,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    processed_count INTEGER NOT NULL DEFAULT 0,
                    queued_at INTEGER, started_at INTEGER, completed_at INTEGER,
                    last_error TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0,
                    index_config_hash TEXT,
                    auto_rebuild_suppressed INTEGER NOT NULL DEFAULT 0
                );

CREATE TABLE search_source_revision (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                    revision INTEGER NOT NULL DEFAULT 0,
                    synced_revision INTEGER NOT NULL DEFAULT -1
                );

CREATE TABLE search_vector_chunks (
                    chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    generation INTEGER NOT NULL, document_key TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL, content TEXT NOT NULL,
                    token_count INTEGER NOT NULL, embedding BLOB NOT NULL,
                    UNIQUE(generation, document_key, chunk_index)
                );

CREATE TABLE session_files (
                    file_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope_type TEXT NOT NULL,
                    session_id TEXT,
                    group_id TEXT,
                    filename TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    binary_content BLOB,
                    sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    content_kind TEXT NOT NULL DEFAULT 'text',
                    page_count INTEGER,
                    extraction_status TEXT NOT NULL DEFAULT 'not_applicable',
                    extracted_text_bytes INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
                );

CREATE TABLE session_groups (
                    group_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    color TEXT NOT NULL,
                    icon_key TEXT NOT NULL,
                    sort_order INTEGER NOT NULL DEFAULT 100,
                    is_system INTEGER NOT NULL DEFAULT 0,
                    is_sensitive INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    deleted_at INTEGER
                );

CREATE TABLE sessions (
                    session_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    group_id TEXT NOT NULL DEFAULT 'uncategorized',
                    context_pack_id TEXT NOT NULL,
                    context_pack_version TEXT,
                    title_is_auto INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

CREATE INDEX idx_exchanges_session_created
                    ON exchanges(session_id, created_at, exchange_id);

CREATE INDEX idx_graph_jobs_claim
                    ON graph_jobs(status, available_at, lease_expires_at, job_id);

CREATE INDEX idx_graph_lab_runs_created
                    ON graph_lab_runs(created_at DESC, lab_run_id DESC);

CREATE INDEX idx_output_probe_runs_created
                    ON output_probe_runs(created_at DESC, run_id DESC);

CREATE INDEX idx_search_vector_generation
                    ON search_vector_chunks(generation, document_key);

CREATE INDEX idx_session_files_scope
                    ON session_files(scope_type, session_id, group_id, created_at);

CREATE TRIGGER search_documents_ad AFTER DELETE ON search_documents BEGIN
                    INSERT INTO search_documents_fts(search_documents_fts, rowid, title, content)
                    VALUES ('delete', old.document_id, old.title, old.content);
                END;

CREATE TRIGGER search_documents_ai AFTER INSERT ON search_documents BEGIN
                    INSERT INTO search_documents_fts(rowid, title, content)
                    VALUES (new.document_id, new.title, new.content);
                END;

CREATE TRIGGER search_documents_au AFTER UPDATE ON search_documents BEGIN
                    INSERT INTO search_documents_fts(search_documents_fts, rowid, title, content)
                    VALUES ('delete', old.document_id, old.title, old.content);
                    INSERT INTO search_documents_fts(rowid, title, content)
                    VALUES (new.document_id, new.title, new.content);
                END;

CREATE TRIGGER search_source_exchanges_ad
                AFTER DELETE ON exchanges BEGIN
                    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
                END;

CREATE TRIGGER search_source_exchanges_ai
                AFTER INSERT ON exchanges BEGIN
                    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
                END;

CREATE TRIGGER search_source_exchanges_au
                AFTER UPDATE ON exchanges BEGIN
                    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
                END;

CREATE TRIGGER search_source_files_ad
                AFTER DELETE ON session_files BEGIN
                    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
                END;

CREATE TRIGGER search_source_files_ai
                AFTER INSERT ON session_files BEGIN
                    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
                END;

CREATE TRIGGER search_source_files_au
                AFTER UPDATE ON session_files BEGIN
                    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
                END;

CREATE TRIGGER search_source_sessions_ad
                AFTER DELETE ON sessions BEGIN
                    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
                END;

CREATE TRIGGER search_source_sessions_ai
                AFTER INSERT ON sessions BEGIN
                    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
                END;

CREATE TRIGGER search_source_sessions_au
                AFTER UPDATE ON sessions BEGIN
                    UPDATE search_source_revision SET revision=revision+1 WHERE singleton=1;
                END;
