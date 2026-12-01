
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS episode (
  guid            TEXT PRIMARY KEY,
  title           TEXT NOT NULL,
  link            TEXT,
  pub_date        TEXT NOT NULL,            -- ISO8601 UTC
  duration_s      INTEGER,
  enclosure_url   TEXT NOT NULL,
  enclosure_bytes INTEGER,
  show_notes      TEXT,
  audio_path      TEXT, wav_path TEXT, transcript_path TEXT,
  fetched_at      TEXT, normalized_at TEXT, transcribed_at TEXT,
  segmented_at    TEXT, extracted_at TEXT,
  first_seen_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

-- topic boundaries lifted from show notes, where a show publishes them
CREATE TABLE IF NOT EXISTS marker (
  guid  TEXT NOT NULL REFERENCES episode(guid) ON DELETE CASCADE,
  t_s   INTEGER NOT NULL,
  label TEXT NOT NULL,
  PRIMARY KEY (guid, t_s)
);

-- ASR output, one row per speaker turn
CREATE TABLE IF NOT EXISTS turn (
  guid     TEXT NOT NULL REFERENCES episode(guid) ON DELETE CASCADE,
  idx      INTEGER NOT NULL,
  start_ms INTEGER NOT NULL,
  end_ms   INTEGER NOT NULL,
  speaker  TEXT,
  text     TEXT NOT NULL,
  PRIMARY KEY (guid, idx)
);
CREATE INDEX IF NOT EXISTS turn_time ON turn(guid, start_ms);

CREATE TABLE IF NOT EXISTS segment (
  segment_id     TEXT PRIMARY KEY,          -- {guid}#{start_ms}-{end_ms}
  guid           TEXT NOT NULL REFERENCES episode(guid) ON DELETE CASCADE,
  seq            INTEGER NOT NULL,
  start_ms       INTEGER NOT NULL,
  end_ms         INTEGER NOT NULL,
  n_turns        INTEGER,
  text           TEXT NOT NULL,
  context_text   TEXT,                      -- 45s carry-in, read-only
  boundary_score REAL,
  forced_cut     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS segment_ep ON segment(guid, seq);

-- every segment writes one of these, even when it finds nothing
CREATE TABLE IF NOT EXISTS coverage (
  segment_id   TEXT PRIMARY KEY REFERENCES segment(segment_id) ON DELETE CASCADE,
  n_records    INTEGER NOT NULL,
  examined     INTEGER NOT NULL DEFAULT 1,
  note         TEXT,
  model        TEXT,
  extracted_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS record (
  record_id    TEXT PRIMARY KEY,
  segment_id   TEXT NOT NULL REFERENCES segment(segment_id) ON DELETE CASCADE,
  guid         TEXT NOT NULL,
  t_start      INTEGER NOT NULL,
  speaker      TEXT,
  problem      TEXT NOT NULL,               -- open vocabulary
  framing      TEXT,
  evidence     TEXT NOT NULL,               -- verbatim
  stance       TEXT NOT NULL CHECK (stance IN ('asserted','reported','speculated','joked')),
  confidence   REAL,
  review       INTEGER NOT NULL DEFAULT 0,
  theme_id     TEXT,
  created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS record_ep ON record(guid);
CREATE INDEX IF NOT EXISTS record_theme ON record(theme_id);

-- diarization tag -> person, named once per episode from the show's known hosts + intro
CREATE TABLE IF NOT EXISTS speaker_name (
  guid    TEXT NOT NULL REFERENCES episode(guid) ON DELETE CASCADE,
  spk     TEXT NOT NULL,                    -- SPK_0 ...
  name    TEXT,                             -- NULL = could not tell
  PRIMARY KEY (guid, spk)
);

CREATE TABLE IF NOT EXISTS embedding (
  record_id TEXT PRIMARY KEY REFERENCES record(record_id) ON DELETE CASCADE,
  model     TEXT NOT NULL,
  dim       INTEGER NOT NULL,
  vec       BLOB NOT NULL                   -- float32
);

CREATE TABLE IF NOT EXISTS theme (
  theme_id       TEXT PRIMARY KEY,
  label          TEXT NOT NULL,
  born_week      TEXT NOT NULL,
  last_seen_week TEXT,
  n_records      INTEGER
);

-- identity travels here, not through label text
CREATE TABLE IF NOT EXISTS theme_history (
  week       TEXT NOT NULL,
  theme_id   TEXT NOT NULL,
  label      TEXT NOT NULL,
  centroid   BLOB,
  n_records  INTEGER,
  n_speakers INTEGER,
  parent_ids TEXT,                          -- JSON array
  event      TEXT NOT NULL CHECK (event IN ('continued','new','merged','split','dormant')),
  PRIMARY KEY (week, theme_id)
);
CREATE TABLE IF NOT EXISTS theme_member (week TEXT NOT NULL, theme_id TEXT NOT NULL, record_id TEXT NOT NULL, PRIMARY KEY (week, record_id));
