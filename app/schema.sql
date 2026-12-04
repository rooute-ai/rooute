-- Schema from docs/database.md. Vector columns are plain BLOBs for now (sqlite-vec comes with AI triage).
CREATE TABLE IF NOT EXISTS citizen (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS category (
  id INTEGER PRIMARY KEY,
  domain TEXT NOT NULL,
  name TEXT NOT NULL,
  description TEXT,
  default_pain INTEGER,
  default_effort INTEGER,
  default_cost INTEGER,
  group_radius_m INTEGER,
  silence_hours INTEGER,
  stale_hours INTEGER,
  recurs INTEGER,
  embedding BLOB
);
CREATE TABLE IF NOT EXISTS department (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  contact_email TEXT,
  contact_phone TEXT,
  description TEXT
);
CREATE TABLE IF NOT EXISTS user (
  id TEXT PRIMARY KEY,
  department_id TEXT REFERENCES department(id),
  name TEXT NOT NULL,
  email TEXT
);
CREATE TABLE IF NOT EXISTS problem_group (
  id TEXT PRIMARY KEY,
  first_report_id TEXT,
  category_id INTEGER REFERENCES category(id),
  title TEXT,
  summary TEXT,
  embedding BLOB,
  embedding_model TEXT,
  effort INTEGER,
  cost INTEGER,
  described_at TEXT,
  status_description TEXT,
  plan TEXT,
  plan_due_at TEXT,
  plan_updated_by TEXT REFERENCES user(id),
  plan_updated_at TEXT,
  merged_into_group_id TEXT REFERENCES problem_group(id),
  merge_distance REAL,
  merged_at TEXT,
  recurrence_of_group_id TEXT REFERENCES problem_group(id),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS report (
  id TEXT PRIMARY KEY,
  citizen_id TEXT NOT NULL REFERENCES citizen(id),
  problem_group_id TEXT NOT NULL REFERENCES problem_group(id),
  image_path TEXT NOT NULL,
  lat REAL NOT NULL,
  lng REAL NOT NULL,
  accuracy_m REAL,
  notes TEXT,
  ai_summary TEXT,
  ai_vision TEXT,
  image_sha256 TEXT,
  verdict TEXT CHECK (verdict IN ('ok','suspect','spam')),
  verdict_detail TEXT,
  embedding BLOB,
  embedding_model TEXT,
  category_id INTEGER REFERENCES category(id),
  category_distance REAL,
  pain INTEGER,
  intake TEXT NOT NULL DEFAULT 'new_group',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS problem_event (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  problem_group_id TEXT NOT NULL REFERENCES problem_group(id),
  action TEXT NOT NULL,
  resolution TEXT,
  image_path TEXT,
  fix_type TEXT,
  fix_expected_until TEXT,
  actor_type TEXT NOT NULL,
  actor_user_id TEXT REFERENCES user(id),
  job_id TEXT,
  department_id TEXT REFERENCES department(id),
  suggested_next_text TEXT,
  public_note TEXT,
  internal_note TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS comment (
  id TEXT PRIMARY KEY,
  problem_group_id TEXT NOT NULL REFERENCES problem_group(id),
  user_id TEXT NOT NULL REFERENCES user(id),
  visibility TEXT NOT NULL,
  body TEXT NOT NULL,
  image_path TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_job (
  id TEXT PRIMARY KEY,
  report_id TEXT REFERENCES report(id),
  problem_group_id TEXT REFERENCES problem_group(id),
  kind TEXT NOT NULL,
  status TEXT NOT NULL,
  model TEXT,
  priority INTEGER,
  attempts INTEGER DEFAULT 0,
  run_after TEXT,
  locked_until TEXT,
  input TEXT,
  output TEXT,
  error TEXT,
  created_at TEXT NOT NULL,
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_report_group ON report(problem_group_id);
CREATE INDEX IF NOT EXISTS idx_event_group ON problem_event(problem_group_id, seq);
