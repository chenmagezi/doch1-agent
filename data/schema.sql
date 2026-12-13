-- סכמת בסיס הנתונים של סוכן דוח 1 (CLAUDE.md, סעיף 5).
-- כתובה ב-SQL שמתאים גם ל-SQLite וגם ל-Postgres.

CREATE TABLE IF NOT EXISTS units (
    unit_id   TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    unit_type TEXT NOT NULL CHECK (unit_type IN ('פלוגה', 'מחלקה'))
);

CREATE TABLE IF NOT EXISTS soldiers (
    soldier_id TEXT PRIMARY KEY,
    full_name  TEXT NOT NULL,
    nicknames  TEXT,                 -- כינויים מופרדים בפסיקים
    gender     TEXT NOT NULL CHECK (gender IN ('m', 'f')),
    unit_id    TEXT NOT NULL REFERENCES units(unit_id),
    role       TEXT
);

CREATE TABLE IF NOT EXISTS daily_reports (
    report_date  TEXT NOT NULL,
    soldier_id   TEXT NOT NULL REFERENCES soldiers(soldier_id),
    status       TEXT NOT NULL CHECK (status IN (
                     'present', 'leaving_home', 'home', 'returned', 'abroad', 'org_days',
                     'close_shamap', 'shamap_closed', 'gimelim', 'attached', 'will_report')),
    gimelim_days INTEGER CHECK (gimelim_days IS NULL OR gimelim_days > 0),
    alerts       TEXT,
    source       TEXT NOT NULL CHECK (source IN ('generated', 'saved')),
    saved_at     TEXT NOT NULL,
    PRIMARY KEY (report_date, soldier_id)
);

CREATE TABLE IF NOT EXISTS messages (
    message_id  INTEGER PRIMARY KEY,
    report_date TEXT NOT NULL,
    unit_id     TEXT NOT NULL REFERENCES units(unit_id),
    sender      TEXT,
    sent_at     TEXT NOT NULL,
    text        TEXT NOT NULL
);
