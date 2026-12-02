-- SQLite-friendly normalized staging/reference schema for the CSV exports.
-- The revised application design uses a graph database (e.g. Neo4j) as its
-- relationship/query layer; this SQL file is not a vector database schema.
-- Item-tag intensity is a 0-10 editorial/user judgment; it is NOT a user rating.
-- NULL intensity means unknown/not assessed; intensity 0 means assessed absent.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,                 -- pseudonymous internal ID; do not store email/name here
    created_at TEXT NOT NULL,
    preference_consent_at TEXT,
    privacy_notice_version TEXT
);

CREATE TABLE IF NOT EXISTS items (
    item_id INTEGER PRIMARY KEY,
    source_name TEXT NOT NULL,                -- e.g. Wikidata
    source_id TEXT NOT NULL,                  -- QID from Wikidata
    title_en TEXT NOT NULL,
    title_fa TEXT,
    release_date_raw TEXT,
    runtime_minutes REAL,
    metadata_license TEXT,
    snapshot_date TEXT,
    UNIQUE (source_name, source_id)
);

CREATE TABLE IF NOT EXISTS item_media_types (
    item_id INTEGER NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
    media_type TEXT NOT NULL,                 -- film, television_series, animated_film, anime_film, etc.
    source_name TEXT NOT NULL,
    PRIMARY KEY (item_id, media_type, source_name)
);

CREATE TABLE IF NOT EXISTS item_languages (
    item_id INTEGER NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
    language_source_id TEXT NOT NULL,
    language_label_en TEXT,
    source_name TEXT NOT NULL,
    PRIMARY KEY (item_id, language_source_id, source_name)
);

CREATE TABLE IF NOT EXISTS item_countries (
    item_id INTEGER NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
    country_source_id TEXT NOT NULL,
    country_label_en TEXT,
    source_name TEXT NOT NULL,
    PRIMARY KEY (item_id, country_source_id, source_name)
);

CREATE TABLE IF NOT EXISTS people (
    person_id INTEGER PRIMARY KEY,
    source_name TEXT NOT NULL,
    source_id TEXT NOT NULL,                  -- Wikidata QID
    name_en TEXT,
    name_fa TEXT,
    UNIQUE (source_name, source_id)
);

CREATE TABLE IF NOT EXISTS item_credits (
    item_id INTEGER NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('director', 'cast_member', 'voice_actor')),
    source_name TEXT NOT NULL,
    confidence REAL CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    PRIMARY KEY (item_id, person_id, role, source_name)
);

CREATE TABLE IF NOT EXISTS item_relations (
    relation_id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL CHECK (relation_type IN ('based_on', 'part_of_series')),
    target_source_name TEXT NOT NULL DEFAULT 'Wikidata',
    target_source_id TEXT NOT NULL,            -- may be a book/manga/series not present in the item catalog
    target_label_en TEXT,
    target_item_id INTEGER REFERENCES items(item_id) ON DELETE SET NULL,
    source_name TEXT NOT NULL,
    confidence REAL CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    UNIQUE (item_id, relation_type, target_source_name, target_source_id, source_name)
);

CREATE TABLE IF NOT EXISTS tags (
    tag_id TEXT PRIMARY KEY,                  -- e.g. romance, sad_melancholic, cyberpunk
    dimension TEXT NOT NULL CHECK (dimension IN ('genre', 'subgenre', 'mood_tone', 'theme')),
    parent_tag_id TEXT REFERENCES tags(tag_id),
    label_fa TEXT NOT NULL,
    label_en TEXT NOT NULL,
    description_fa TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS item_tag_annotations (
    annotation_id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
    tag_id TEXT NOT NULL REFERENCES tags(tag_id),
    presence_status TEXT NOT NULL CHECK (presence_status IN ('unknown', 'present', 'absent')),
    intensity_0_10 INTEGER CHECK (intensity_0_10 IS NULL OR (intensity_0_10 >= 0 AND intensity_0_10 <= 10)),
    confidence REAL CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    source_type TEXT NOT NULL CHECK (source_type IN ('wikidata_presence', 'editorial', 'user_report', 'model_estimate')),
    source_detail TEXT,
    annotator_id TEXT,
    observed_at TEXT NOT NULL,
    CHECK (
        (presence_status = 'unknown' AND intensity_0_10 IS NULL)
        OR (presence_status = 'present' AND (intensity_0_10 IS NULL OR intensity_0_10 BETWEEN 1 AND 10))
        OR (presence_status = 'absent' AND intensity_0_10 = 0)
    )
);

CREATE TABLE IF NOT EXISTS user_tag_preferences (
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    tag_id TEXT NOT NULL REFERENCES tags(tag_id),
    polarity TEXT NOT NULL CHECK (polarity IN ('like', 'neutral', 'avoid')),
    preference_strength_0_10 INTEGER CHECK (
        preference_strength_0_10 IS NULL OR
        (preference_strength_0_10 >= 0 AND preference_strength_0_10 <= 10)
    ),
    source_type TEXT NOT NULL CHECK (source_type IN ('onboarding', 'explicit_feedback', 'inferred_from_interactions')),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, tag_id, source_type)
);

-- Keep actor/director interest separate from tag interest. A credit alone is
-- not evidence that the user likes that person; inferred preferences should
-- be confidence-weighted and/or confirmed by explicit feedback.
CREATE TABLE IF NOT EXISTS user_person_preferences (
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('director', 'cast_member', 'voice_actor')),
    polarity TEXT NOT NULL CHECK (polarity IN ('like', 'neutral', 'avoid')),
    preference_strength_0_10 INTEGER CHECK (
        preference_strength_0_10 IS NULL OR
        (preference_strength_0_10 >= 0 AND preference_strength_0_10 <= 10)
    ),
    confidence REAL CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    source_type TEXT NOT NULL CHECK (source_type IN ('onboarding', 'explicit_feedback', 'inferred_from_interactions')),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, person_id, role, source_type)
);

CREATE TABLE IF NOT EXISTS user_sessions (
    session_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    media_type_filter TEXT
);

CREATE TABLE IF NOT EXISTS session_tag_preferences (
    session_id TEXT NOT NULL REFERENCES user_sessions(session_id) ON DELETE CASCADE,
    tag_id TEXT NOT NULL REFERENCES tags(tag_id),
    polarity TEXT NOT NULL CHECK (polarity IN ('like', 'neutral', 'avoid')),
    preference_strength_0_10 INTEGER CHECK (
        preference_strength_0_10 IS NULL OR
        (preference_strength_0_10 >= 0 AND preference_strength_0_10 <= 10)
    ),
    PRIMARY KEY (session_id, tag_id)
);

CREATE TABLE IF NOT EXISTS user_interactions (
    interaction_id INTEGER PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
    interaction_type TEXT NOT NULL CHECK (
        interaction_type IN ('view', 'started', 'completed', 'like', 'dislike', 'save', 'skip', 'rating')
    ),
    rating_value REAL,
    rating_scale_min REAL,
    rating_scale_max REAL,
    occurred_at TEXT NOT NULL,
    session_id TEXT REFERENCES user_sessions(session_id) ON DELETE SET NULL,
    source_name TEXT NOT NULL DEFAULT 'first_party_app'
);

CREATE INDEX IF NOT EXISTS idx_items_source_id ON items(source_name, source_id);
CREATE INDEX IF NOT EXISTS idx_item_credits_person_role ON item_credits(person_id, role);
CREATE INDEX IF NOT EXISTS idx_item_relations_target ON item_relations(target_source_name, target_source_id, relation_type);
CREATE INDEX IF NOT EXISTS idx_item_tag_item ON item_tag_annotations(item_id, tag_id);
CREATE INDEX IF NOT EXISTS idx_user_preferences_tag ON user_tag_preferences(tag_id, polarity);
CREATE INDEX IF NOT EXISTS idx_user_preferences_person ON user_person_preferences(person_id, role, polarity);
CREATE INDEX IF NOT EXISTS idx_interactions_user_time ON user_interactions(user_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_interactions_item ON user_interactions(item_id, interaction_type);
