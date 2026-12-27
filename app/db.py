"""SQLite storage: conversations, messages, per-shipment timeline (M4)."""
import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone

_LOCK = threading.Lock()


def _path():
    return os.environ.get("DATABASE_PATH", os.path.join(os.getcwd(), "data", "app.db"))


def connect():
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with _LOCK, connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            awb TEXT NOT NULL,
            ndr_id TEXT,
            brand TEXT,
            reason_code TEXT,
            language TEXT DEFAULT 'en',
            status TEXT DEFAULT 'open',
            customer_first_name TEXT,
            phone_masked TEXT,
            city TEXT,
            cod_amount INTEGER,
            tms_api_key TEXT,
            state_json TEXT DEFAULT '{}',
            outcome_json TEXT,
            reminder_count INTEGER DEFAULT 0,
            customer_replied INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            resolved_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_conv_awb ON conversations(awb);
        CREATE INDEX IF NOT EXISTS idx_conv_status ON conversations(status);
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL,
            sender TEXT NOT NULL,          -- agent | customer | human | system
            text TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS timeline (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            awb TEXT NOT NULL,
            conversation_id TEXT,
            event TEXT NOT NULL,
            detail TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_timeline_awb ON timeline(awb);
        """)


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def create_conversation(**kw):
    cid = kw.pop("id", None) or uuid.uuid4().hex[:16]
    ts = now_iso()
    row = {
        "id": cid, "awb": kw["awb"], "ndr_id": kw.get("ndr_id"),
        "brand": kw.get("brand"), "reason_code": kw.get("reason_code"),
        "language": kw.get("language") or "en", "status": kw.get("status") or "open",
        "customer_first_name": kw.get("customer_first_name"),
        "phone_masked": kw.get("phone_masked"), "city": kw.get("city"),
        "cod_amount": kw.get("cod_amount"), "tms_api_key": kw.get("tms_api_key"),
        "state_json": json.dumps(kw.get("state") or {}),
        "outcome_json": json.dumps(kw["outcome"]) if kw.get("outcome") else None,
        "created_at": ts, "updated_at": ts,
    }
    with _LOCK, connect() as conn:
        conn.execute(
            f"INSERT INTO conversations ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
            list(row.values()))
    return get_conversation(cid)


def get_conversation(cid):
    with connect() as conn:
        row = conn.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
    return dict(row) if row else None


def list_conversations(status=None, reason=None, brand=None, search=None, limit=200):
    sql, args = "SELECT * FROM conversations WHERE 1=1", []
    if status:
        sql += " AND status=?"; args.append(status)
    if reason:
        sql += " AND reason_code=?"; args.append(reason)
    if brand:
        sql += " AND brand=?"; args.append(brand)
    if search:
        sql += " AND (awb LIKE ? OR brand LIKE ? OR customer_first_name LIKE ?)"
        args += [f"%{search}%"] * 3
    sql += " ORDER BY updated_at DESC LIMIT ?"; args.append(limit)
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def update_conversation(cid, **kw):
    kw["updated_at"] = now_iso()
    if "state" in kw:
        kw["state_json"] = json.dumps(kw.pop("state"))
    if "outcome" in kw:
        kw["outcome_json"] = json.dumps(kw.pop("outcome")) if kw["outcome"] else None
    sets = ", ".join(f"{k}=?" for k in kw)
    with _LOCK, connect() as conn:
        conn.execute(f"UPDATE conversations SET {sets} WHERE id=?", [*kw.values(), cid])


def add_message(cid, sender, text):
    with _LOCK, connect() as conn:
        conn.execute("INSERT INTO messages (conversation_id, sender, text, created_at) VALUES (?,?,?,?)",
                     (cid, sender, text, now_iso()))


def list_messages(cid):
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM messages WHERE conversation_id=? ORDER BY id", (cid,)).fetchall()]


def add_timeline(awb, cid, event, detail=""):
    with _LOCK, connect() as conn:
        conn.execute("INSERT INTO timeline (awb, conversation_id, event, detail, created_at) VALUES (?,?,?,?,?)",
                     (awb, cid, event, detail, now_iso()))


def list_timeline(awb):
    with connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM timeline WHERE awb=? ORDER BY id", (awb,)).fetchall()]


def metrics():
    convs = list_conversations(limit=10000)
    contacted = len(convs)
    resolved = [c for c in convs if c["status"] == "resolved"]
    rescued = []
    for c in resolved:
        outcome = json.loads(c["outcome_json"] or "{}")
        if outcome.get("action") in ("reattempt", "address_update", "prepaid"):
            rescued.append(c)
    durations = []
    for c in resolved:
        if c["resolved_at"]:
            start = datetime.fromisoformat(c["created_at"])
            end = datetime.fromisoformat(c["resolved_at"])
            durations.append((end - start).total_seconds() / 60)
    durations.sort()
    median = durations[len(durations) // 2] if durations else None
    return {
        "contacted": contacted,
        "resolved": len(resolved),
        "rescued": len(rescued),
        "rescued_pct": round(100 * len(rescued) / contacted, 1) if contacted else 0,
        "median_minutes_to_resolve": round(median, 1) if median is not None else None,
        "opted_out": sum(1 for c in convs if c["status"] == "opted_out"),
        "handed_to_ops": sum(1 for c in convs if c["status"] == "handed_to_ops"),
        "open": sum(1 for c in convs if c["status"] in ("open", "awaiting_confirmation")),
        # Deterministic agent: no per-message LLM cost.
        "cost_per_rescued_inr": 0.0,
    }
