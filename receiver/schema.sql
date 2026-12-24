-- `size` comes before `body` so the storage total never has to read the blobs.
CREATE TABLE IF NOT EXISTS reports (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  install  TEXT    NOT NULL,
  run      TEXT    NOT NULL,
  version  TEXT    NOT NULL,
  tester   TEXT    NOT NULL,
  received INTEGER NOT NULL,
  size     INTEGER NOT NULL,
  body     BLOB    NOT NULL,
  UNIQUE (install, run)
);
CREATE INDEX IF NOT EXISTS reports_received ON reports (received);
