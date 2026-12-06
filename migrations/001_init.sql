-- 001_init: core tables for the shorts pipeline.
-- Timestamps are ISO-8601 UTC strings. JSON columns hold JSON arrays as text.

CREATE TABLE agents (
    id                INTEGER PRIMARY KEY,
    role              TEXT NOT NULL CHECK (role IN ('scout', 'worker')),
    label             TEXT NOT NULL DEFAULT '', -- e.g. 'daily', 'custom' for scouts
    session_id        TEXT UNIQUE,              -- Claude Code session; set after the first run
    replaces_agent_id INTEGER REFERENCES agents(id),
    status            TEXT NOT NULL DEFAULT 'idle'
                      CHECK (status IN ('idle', 'working', 'waiting_on_you', 'retired')),
    context_tokens    INTEGER NOT NULL DEFAULT 0,
    context_window    INTEGER NOT NULL DEFAULT 0,
    created_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    last_active_at    TEXT
);

CREATE TABLE ideas (
    id              INTEGER PRIMARY KEY,
    title           TEXT NOT NULL,
    summary         TEXT NOT NULL DEFAULT '',
    angle           TEXT NOT NULL DEFAULT '',
    plan            TEXT NOT NULL DEFAULT '',
    sources         TEXT NOT NULL DEFAULT '[]',   -- JSON list of URLs
    origin          TEXT NOT NULL CHECK (origin IN ('scout', 'me')),
    my_notes        TEXT NOT NULL DEFAULT '',
    scout_agent_id  INTEGER REFERENCES agents(id),
    worker_agent_id INTEGER REFERENCES agents(id),
    status          TEXT NOT NULL DEFAULT 'new'
                    CHECK (status IN ('new', 'video_in_progress', 'video_review',
                                      'upload_in_progress', 'upload_review',
                                      'uploading', 'uploaded', 'paused', 'rejected')),
    paused_from     TEXT,                         -- status to return to on resume
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX ideas_status ON ideas(status);

CREATE TABLE video_drafts (
    id             INTEGER PRIMARY KEY,
    idea_id        INTEGER NOT NULL REFERENCES ideas(id),
    version        INTEGER NOT NULL,
    folder         TEXT NOT NULL,
    script_path    TEXT NOT NULL,
    video_path     TEXT NOT NULL,
    agent_notes    TEXT NOT NULL DEFAULT '',
    my_feedback    TEXT NOT NULL DEFAULT '',
    my_script_path TEXT,                          -- user's edited script; diff computed from it
    status         TEXT NOT NULL DEFAULT 'in_review'
                   CHECK (status IN ('in_review', 'sent_back', 'approved')),
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (idea_id, version)
);

CREATE TABLE upload_drafts (
    id             INTEGER PRIMARY KEY,
    idea_id        INTEGER NOT NULL REFERENCES ideas(id),
    video_draft_id INTEGER NOT NULL REFERENCES video_drafts(id),
    version        INTEGER NOT NULL,
    folder         TEXT NOT NULL,
    thumbnail_path TEXT NOT NULL,
    title          TEXT NOT NULL,
    description    TEXT NOT NULL DEFAULT '',
    tags           TEXT NOT NULL DEFAULT '[]',    -- JSON list
    hashtags       TEXT NOT NULL DEFAULT '[]',    -- JSON list
    agent_notes    TEXT NOT NULL DEFAULT '',
    my_feedback    TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'in_review'
                   CHECK (status IN ('in_review', 'sent_back', 'approved')),
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (idea_id, version)
);

CREATE TABLE uploads (
    id               INTEGER PRIMARY KEY,
    idea_id          INTEGER NOT NULL REFERENCES ideas(id),
    video_draft_id   INTEGER NOT NULL REFERENCES video_drafts(id),
    upload_draft_id  INTEGER NOT NULL REFERENCES upload_drafts(id),
    publish_at       TEXT,                        -- null = publish immediately
    youtube_video_id TEXT,
    status           TEXT NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued', 'uploading', 'processing',
                                       'scheduled', 'live', 'failed')),
    created_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
