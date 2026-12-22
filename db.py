"""SQLite-база частых ошибок (mistakes.db рядом с программой)."""
import csv
import sqlite3
import threading
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS mistakes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    lang        TEXT NOT NULL,
    rule_id     TEXT NOT NULL,
    category    TEXT,
    wrong       TEXT NOT NULL,
    correct     TEXT NOT NULL,
    explanation TEXT,
    context     TEXT,
    count       INTEGER NOT NULL DEFAULT 1,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    UNIQUE (lang, rule_id, wrong, correct)
);
CREATE TABLE IF NOT EXISTS history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    lang        TEXT,
    source      TEXT,
    translation TEXT,
    n_mistakes  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_mistakes_count ON mistakes(count DESC);
"""


def _now():
    return datetime.now().isoformat(timespec="seconds")


class MistakeDB:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.executescript(SCHEMA)

    def record(self, res):
        now = _now()
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT INTO history(ts, lang, source, translation, n_mistakes) VALUES (?,?,?,?,?)",
                (now, res.lang, res.source, res.translation, len(res.mistakes)))
            for m in res.mistakes:
                wrong = (m.wrong or "").strip()
                if not wrong:
                    continue
                self.conn.execute(
                    """INSERT INTO mistakes(lang, rule_id, category, wrong, correct, explanation,
                                            context, count, first_seen, last_seen)
                       VALUES (?,?,?,?,?,?,?,1,?,?)
                       ON CONFLICT(lang, rule_id, wrong, correct) DO UPDATE SET
                           count = count + 1,
                           last_seen = excluded.last_seen,
                           explanation = excluded.explanation,
                           context = excluded.context""",
                    (res.lang, m.rule_id or m.category or "unknown", m.category, wrong,
                     (m.correct or "").strip(), m.explanation, m.context, now, now))

    def top(self, lang=None, limit=500):
        q = "SELECT * FROM mistakes"
        args = []
        if lang:
            q += " WHERE lang = ?"
            args.append(lang)
        q += " ORDER BY count DESC, last_seen DESC LIMIT ?"
        args.append(limit)
        with self.lock:
            return [dict(r) for r in self.conn.execute(q, args)]

    def by_category(self, lang=None):
        q = ("SELECT COALESCE(NULLIF(category,''), rule_id) AS category, lang, "
             "SUM(count) AS total, COUNT(*) AS uniq FROM mistakes")
        args = []
        if lang:
            q += " WHERE lang = ?"
            args.append(lang)
        q += " GROUP BY 1, lang ORDER BY total DESC"
        with self.lock:
            return [dict(r) for r in self.conn.execute(q, args)]

    def stats(self):
        with self.lock:
            checks = self.conn.execute("SELECT COUNT(*) FROM history").fetchone()[0]
            total = self.conn.execute("SELECT COALESCE(SUM(count),0) FROM mistakes").fetchone()[0]
            uniq = self.conn.execute("SELECT COUNT(*) FROM mistakes").fetchone()[0]
        return {"checks": checks, "total": total, "unique": uniq}

    def export_csv(self, path: str):
        rows = self.top(limit=100000)
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["Сколько раз", "Язык", "Категория", "Ошибка", "Правильно", "Почему",
                        "Контекст", "Впервые", "Последний раз"])
            for r in rows:
                w.writerow([r["count"], r["lang"], r["category"], r["wrong"], r["correct"],
                            r["explanation"], r["context"], r["first_seen"], r["last_seen"]])

    def delete(self, mistake_id: int):
        with self.lock, self.conn:
            self.conn.execute("DELETE FROM mistakes WHERE id = ?", (mistake_id,))

    def clear(self):
        with self.lock, self.conn:
            self.conn.execute("DELETE FROM mistakes")
            self.conn.execute("DELETE FROM history")

    def close(self):
        with self.lock:
            self.conn.close()
