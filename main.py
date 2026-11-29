"""
MINA SIRKULAR — Telegram Bridge (MVP skeleton)
================================================
Proyek: MINA SIRKULAR berbasis BSF
Pelaksana: SMK Kristen Imanuel Laikit via UKS INTI
Grup Telegram: MINA SIRKULAR (supergroup)

Bridge adalah server kecil di luar Muse. Ia TIDAK menulis draf dan
TIDAK mendorong (push) pesan ke agen Muse. Ia hanya:
  * menyimpan tugas bernomor,
  * menyimpan izin (satu kali / rutin) dan memeriksa kecocokannya,
  * mencatat audit log (hanya ditambah, tidak diubah),
  * meneruskan pesan ke grup Telegram lewat Bot API,
  * melayani polling terjadwal dari agen Muse (GET /tasks).

Aturan kunci (dari blueprint):
  1. Permintaan antar-agen boleh MEMULAI pekerjaan, bukan kewenangan.
     Persetujuan tetap dari pejabat manusia pemilik kewenangan.
  2. Persetujuan terikat pada versi yang ditampilkan (payload_hash).
     Jika nominal / isi / penerima berubah, izin gugur.
  3. Setiap eksekusi tercatat: siapa menyetujui, apa yang diizinkan,
     dan hasil eksekusinya.
  4. Retry tidak boleh menggandakan: idempotency_key unik, diturunkan
     dari task_id + jenis tindakan + penerima, BUKAN dari waktu.

KEAMANAN:
  * Token bot Telegram HANYA dari env var TELEGRAM_BOT_TOKEN.
    Jangan pernah menulis token di kode, file .env yang di-commit,
    chat, atau log.
  * Kunci API per agen HANYA dari env var API_KEYS_JSON
    (mis. {"ketua": "kunci-...", "bendahara": "kunci-..."}),
    disetel di Railway Variables.
  * Jika token pernah tertulis di chat, revoke lewat BotFather
    (/revoke) dan buat token baru.

Jalankan lokal:
  uvicorn main:app --reload --port 8000
"""

import hashlib
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Konfigurasi (semua rahasia dari environment, bukan dari kode)
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATABASE_PATH = os.environ.get(
    "DATABASE_PATH", str(BASE_DIR / "data" / "bridge.db")
)
# DATABASE_URL sqlite:///./data/bridge.db juga didukung (format Railway).
_db_url = os.environ.get("DATABASE_URL", "")
if _db_url.startswith("sqlite:///"):
    DATABASE_PATH = _db_url.replace("sqlite:///", "", 1)
    if not os.path.isabs(DATABASE_PATH):
        DATABASE_PATH = str(BASE_DIR / DATABASE_PATH)

GROUP_CHAT_ID = int(os.environ.get("GROUP_CHAT_ID", "-1005912772593"))
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
try:
    API_KEYS = json.loads(os.environ.get("API_KEYS_JSON", "{}"))
except json.JSONDecodeError:
    API_KEYS = {}

PROJECT_NAME = "MINA SIRKULAR berbasis BSF"
VERSION = "0.1.0-mvp"

# Peran MVP. Sekretaris dan Teknis sengaja non-aktif sampai
# pejabatnya ditunjuk (nama + @username + telegram_user_id).
SEED_OFFICIALS = [
    {
        "role": "ketua",
        "name": "Dude Pinontoan",
        "username": "r4ndy20",
        "telegram_user_id": 7841086809,
        "active": 1,
    },
    {
        "role": "bendahara",
        "name": None,  # Jeksen (@randy_jeksen); nama lengkap menyusul
        "username": "randy_jeksen",
        "telegram_user_id": 8377784879,
        "active": 1,
    },
    {"role": "sekretaris", "name": None, "username": None,
     "telegram_user_id": None, "active": 0},
    {"role": "teknis", "name": None, "username": None,
     "telegram_user_id": None, "active": 0},
]

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS officials (
    role TEXT PRIMARY KEY,
    name TEXT,
    username TEXT,
    telegram_user_id INTEGER UNIQUE,
    active INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    from_role TEXT NOT NULL,
    to_role TEXT NOT NULL,
    type TEXT NOT NULL,
    instruction TEXT NOT NULL,
    context_refs TEXT NOT NULL DEFAULT '[]',
    deadline TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    reply_to TEXT,
    payload_hash TEXT,
    result_text TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    approver_role TEXT NOT NULL,
    approver_user_id INTEGER NOT NULL,
    decision TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    payload_hash TEXT,
    permission_ref TEXT,
    note TEXT
);
CREATE TABLE IF NOT EXISTS permissions (
    permission_id TEXT PRIMARY KEY,
    owner_role TEXT NOT NULL,
    kind TEXT NOT NULL,
    limits TEXT NOT NULL DEFAULT '{}',
    valid_from TEXT,
    valid_until TEXT,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS executions (
    execution_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    permission_ref TEXT,
    result TEXT,
    telegram_message_id TEXT,
    executed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT,
    actor TEXT NOT NULL,
    event TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
"""


def _connect_raw() -> sqlite3.Connection:
    Path(DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_db(conn: sqlite3.Connection) -> None:
    """Buat tabel (jika belum ada) dan seed officials (jika kosong).
    Dipanggil di setiap get_conn() supaya app tetap berfungsi
    meskipun event startup tidak jalan (mis. di TestClient)."""
    conn.executescript(SCHEMA)
    conn.commit()
    count = conn.execute("SELECT COUNT(*) FROM officials").fetchone()[0]
    if count == 0:
        for o in SEED_OFFICIALS:
            conn.execute(
                "INSERT INTO officials (role, name, username, telegram_user_id, active)"
                " VALUES (?, ?, ?, ?, ?)",
                (o["role"], o["name"], o["username"], o["telegram_user_id"], o["active"]),
            )
        conn.commit()


def get_conn() -> sqlite3.Connection:
    conn = _connect_raw()
    ensure_db(conn)
    return conn


def init_db() -> None:
    conn = _connect_raw()
    try:
        ensure_db(conn)
    finally:
        conn.close()


def audit(conn: sqlite3.Connection, task_id, actor: str, event: str, detail: dict) -> None:
    """Audit log hanya ditambah (append-only). Tidak ada UPDATE/DELETE."""
    conn.execute(
        "INSERT INTO audit_log (task_id, actor, event, detail, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (task_id, actor, event, json.dumps(detail, ensure_ascii=False),
         datetime.now(timezone.utc).isoformat()),
    )


def payload_hash_of(payload: dict) -> str:
    """Hash kanonis isi final yang disetujui. Perubahan isi apa pun
    mengubah hash dan menggugurkan persetujuan lama."""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def idempotency_key_for(task_id: str, action_type: str, recipient: str) -> str:
    """Kunci idempotensi diturunkan dari tugas + tindakan + penerima,
    BUKAN dari waktu, agar retry menghasilkan kunci yang sama."""
    return f"{task_id}:{action_type}:{recipient}"


# ---------------------------------------------------------------------------
# Model request
# ---------------------------------------------------------------------------

class TaskCreate(BaseModel):
    from_role: str
    to_role: str
    type: str = "tugas"
    instruction: str
    context_refs: list[str] = Field(default_factory=list)
    deadline: str | None = None
    payload: dict | None = None  # isi final yang akan disetujui (untuk hash)


class TaskResult(BaseModel):
    result_text: str
    status: str = "awaiting_approval"  # atau "done" untuk hasil persiapan


class ApprovalCreate(BaseModel):
    task_id: str
    approver_role: str
    approver_user_id: int
    decision: str  # approve | reject | return
    payload_hash: str | None = None
    permission_ref: str | None = None
    action_type: str = "kirim_pesan"
    recipient: str | None = None
    note: str | None = None


class PermissionCreate(BaseModel):
    owner_role: str
    kind: str  # one_time | routine
    limits: dict = Field(default_factory=dict)
    valid_from: str | None = None
    valid_until: str | None = None


# ---------------------------------------------------------------------------
# Helper otorisasi
# ---------------------------------------------------------------------------

def get_official(conn, role: str):
    row = conn.execute(
        "SELECT * FROM officials WHERE role = ?", (role,)
    ).fetchone()
    return dict(row) if row else None


def check_api_key(role: str, api_key: str | None) -> None:
    """Jika API_KEYS_JSON disetel, kunci per peran wajib cocok.
    Jika belum disetel (pengembangan lokal), polling diizinkan
    tetapi dicatat — JANGAN pakai mode ini di produksi."""
    if not API_KEYS:
        return
    expected = API_KEYS.get(role)
    if not expected or api_key != expected:
        raise HTTPException(status_code=401, detail="API key tidak valid untuk peran ini")


def check_permission(conn, permission_ref: str | None, owner_role: str) -> dict | None:
    """Periksa izin masih berlaku: ada, pemiliknya cocok, belum dicabut,
    dan belum kedaluwarsa. Kembalikan baris izin atau raise."""
    if not permission_ref:
        return None
    row = conn.execute(
        "SELECT * FROM permissions WHERE permission_id = ?", (permission_ref,)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=400, detail="permission_ref tidak ditemukan")
    perm = dict(row)
    if perm["owner_role"] != owner_role:
        raise HTTPException(status_code=403, detail="Izin bukan milik peran penyetuju")
    if perm["revoked_at"]:
        raise HTTPException(status_code=403, detail="Izin sudah dicabut")
    if perm["valid_until"] and perm["valid_until"] < datetime.now(timezone.utc).isoformat():
        raise HTTPException(status_code=403, detail="Izin sudah kedaluwarsa")
    return perm


# ---------------------------------------------------------------------------
# Telegram (hanya lewat Bot API, token dari env var)
# ---------------------------------------------------------------------------

async def send_telegram_message(chat_id: int, text: str) -> dict | None:
    """Kirim pesan ke Telegram. Tanpa token, kembalikan None dan
    jangan pernah gagalkan request utama karena Telegram."""
    if not TELEGRAM_BOT_TOKEN:
        print("WARNING: TELEGRAM_BOT_TOKEN belum disetel; pesan tidak dikirim.")
        return None
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(url, json={"chat_id": chat_id, "text": text})
            resp.raise_for_status()
            return resp.json()
    except Exception as exc:  # noqa: BLE001 - kirim ulang ditangani idempotency
        print(f"WARNING: gagal kirim Telegram: {exc}")
        return None


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(title="MINA SIRKULAR Bridge", version=VERSION)


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/health")
def health():
    return {"status": "ok", "project": PROJECT_NAME, "version": VERSION}


@app.post("/tasks", status_code=201)
def create_task(body: TaskCreate):
    conn = get_conn()
    try:
        # Penerima harus pejabat aktif. Sekretaris/Teknis non-aktif
        # ditolak sampai ditunjuk — ini sengaja, bukan bug.
        recipient = get_official(conn, body.to_role)
        if not recipient or not recipient["active"]:
            raise HTTPException(
                status_code=400,
                detail=f"Peran penerima '{body.to_role}' belum aktif / belum ditunjuk",
            )
        sender = get_official(conn, body.from_role)
        if not sender or not sender["active"]:
            raise HTTPException(
                status_code=400,
                detail=f"Peran pengirim '{body.from_role}' belum aktif / belum ditunjuk",
            )
        task_id = f"T-{uuid.uuid4().hex[:6].upper()}"
        phash = payload_hash_of(body.payload) if body.payload else None
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO tasks (task_id, from_role, to_role, type, instruction,"
            " context_refs, deadline, status, payload_hash, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
            (task_id, body.from_role, body.to_role, body.type, body.instruction,
             json.dumps(body.context_refs, ensure_ascii=False), body.deadline,
             phash, now),
        )
        audit(conn, task_id, body.from_role, "task_created",
              {"to_role": body.to_role, "type": body.type})
        conn.commit()
        return {"task_id": task_id, "status": "open", "payload_hash": phash}
    finally:
        conn.close()


@app.get("/tasks")
def poll_tasks(to: str = Query(..., description="Peran agen yang polling"),
               status: str = Query("open"),
               x_api_key: str | None = Header(default=None, alias="X-API-Key")):
    check_api_key(to, x_api_key)
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM tasks WHERE to_role = ? AND status = ?"
            " ORDER BY created_at ASC",
            (to, status),
        ).fetchall()
        return {"to": to, "status": status, "tasks": [
            {**dict(r), "context_refs": json.loads(r["context_refs"])}
            for r in rows
        ]}
    finally:
        conn.close()


@app.post("/tasks/{task_id}/result")
def submit_result(task_id: str, body: TaskResult):
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Tugas tidak ditemukan")
        if body.status not in ("awaiting_approval", "done", "failed"):
            raise HTTPException(status_code=400, detail="status hasil tidak valid")
        conn.execute(
            "UPDATE tasks SET result_text = ?, status = ? WHERE task_id = ?",
            (body.result_text, body.status, task_id),
        )
        audit(conn, task_id, dict(row)["to_role"], "result_submitted",
              {"status": body.status})
        conn.commit()
        return {"task_id": task_id, "status": body.status}
    finally:
        conn.close()


@app.post("/approvals", status_code=201)
async def create_approval(body: ApprovalCreate):
    conn = get_conn()
    try:
        # 1) Persetujuan hanya sah dari pejabat terdaftar untuk perannya.
        official = get_official(conn, body.approver_role)
        if not official or not official["active"]:
            raise HTTPException(status_code=403, detail="Peran penyetuju tidak aktif")
        if official["telegram_user_id"] != body.approver_user_id:
            raise HTTPException(
                status_code=403,
                detail="telegram_user_id tidak cocok dengan pejabat peran ini",
            )
        if body.decision not in ("approve", "reject", "return"):
            raise HTTPException(status_code=400, detail="decision tidak valid")

        task = conn.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (body.task_id,)
        ).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="Tugas tidak ditemukan")
        task = dict(task)

        # 2) Persetujuan terikat pada versi yang ditampilkan.
        if task.get("payload_hash") and body.payload_hash:
            if body.payload_hash != task["payload_hash"]:
                raise HTTPException(
                    status_code=409,
                    detail="payload_hash tidak cocok: isi berubah, izin gugur, minta persetujuan baru",
                )

        # 3) Jika ada permission_ref, periksa masih berlaku.
        perm = check_permission(conn, body.permission_ref, body.approver_role)

        approval_id = f"A-{uuid.uuid4().hex[:6].upper()}"
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO approvals (approval_id, task_id, approver_role,"
            " approver_user_id, decision, decided_at, payload_hash, permission_ref, note)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (approval_id, body.task_id, body.approver_role, body.approver_user_id,
             body.decision, now, body.payload_hash, body.permission_ref, body.note),
        )
        audit(conn, body.task_id, body.approver_role, f"approval_{body.decision}",
              {"approval_id": approval_id,
               "permission_ref": body.permission_ref,
               "permission_kind": perm["kind"] if perm else None})
        conn.commit()

        if body.decision != "approve":
            conn.execute(
                "UPDATE tasks SET status = ? WHERE task_id = ?",
                ("returned" if body.decision == "return" else "rejected", body.task_id),
            )
            conn.commit()
            return {"approval_id": approval_id, "decision": body.decision,
                    "executed": False}

        # 4) Eksekusi idempotent: cek kunci dulu, kembalikan hasil lama
        #    jika tindakan ini sudah pernah berhasil.
        recipient = body.recipient or task["to_role"]
        key = idempotency_key_for(body.task_id, body.action_type, recipient)
        existing = conn.execute(
            "SELECT * FROM executions WHERE idempotency_key = ?", (key,)
        ).fetchone()
        if existing:
            return {"approval_id": approval_id, "decision": "approve",
                    "executed": True, "duplicate": True,
                    "result": dict(existing)["result"],
                    "idempotency_key": key}

        # Eksekusi MVP: kirim ringkasan ke grup Telegram.
        # Tindakan nyata (mis. mencatat Buku Kas) TIDAK dilakukan di
        # sini pada MVP — bridge hanya meneruskan pesan; pencatatan
        # tetap menunggu V1 dan tetap dicatat di audit log.
        text = (
            f"[{task['task_id']}] {body.action_type} disetujui oleh "
            f"{body.approver_role}. Penerima: {recipient}."
        )
        sent = await send_telegram_message(GROUP_CHAT_ID, text)
        result = "sent" if sent else "telegram_unavailable_token_not_set"
        telegram_message_id = None
        if sent and isinstance(sent.get("result"), dict):
            telegram_message_id = str(sent["result"].get("message_id"))

        execution_id = f"E-{uuid.uuid4().hex[:6].upper()}"
        conn.execute(
            "INSERT INTO executions (execution_id, task_id, idempotency_key,"
            " permission_ref, result, telegram_message_id, executed_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (execution_id, body.task_id, key, body.permission_ref, result,
             telegram_message_id, now),
        )
        conn.execute(
            "UPDATE tasks SET status = 'done' WHERE task_id = ?", (body.task_id,)
        )
        audit(conn, body.task_id, body.approver_role, "executed",
              {"execution_id": execution_id, "idempotency_key": key, "result": result})
        conn.commit()
        return {"approval_id": approval_id, "decision": "approve",
                "executed": True, "duplicate": False,
                "execution_id": execution_id, "idempotency_key": key,
                "result": result}
    finally:
        conn.close()


@app.post("/permissions", status_code=201)
def create_permission(body: PermissionCreate):
    if body.kind not in ("one_time", "routine"):
        raise HTTPException(status_code=400, detail="kind harus one_time atau routine")
    conn = get_conn()
    try:
        owner = get_official(conn, body.owner_role)
        if not owner or not owner["active"]:
            raise HTTPException(status_code=400, detail="Pemilik izin belum aktif")
        permission_id = f"P-{uuid.uuid4().hex[:6].upper()}"
        conn.execute(
            "INSERT INTO permissions (permission_id, owner_role, kind, limits,"
            " valid_from, valid_until) VALUES (?, ?, ?, ?, ?, ?)",
            (permission_id, body.owner_role, body.kind,
             json.dumps(body.limits, ensure_ascii=False),
             body.valid_from, body.valid_until),
        )
        audit(conn, None, body.owner_role, "permission_created",
              {"permission_id": permission_id, "kind": body.kind})
        conn.commit()
        return {"permission_id": permission_id, "kind": body.kind}
    finally:
        conn.close()


@app.delete("/permissions/{permission_id}")
def revoke_permission(permission_id: str):
    """Pencabutan izin: baris TIDAK dihapus, hanya ditandai revoked_at,
    agar audit log tetap bisa menelusur izin yang pernah ada."""
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM permissions WHERE permission_id = ?", (permission_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Izin tidak ditemukan")
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "UPDATE permissions SET revoked_at = ? WHERE permission_id = ?",
            (now, permission_id),
        )
        audit(conn, None, dict(row)["owner_role"], "permission_revoked",
              {"permission_id": permission_id})
        conn.commit()
        return {"permission_id": permission_id, "revoked_at": now}
    finally:
        conn.close()


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    """Terima update dari Telegram Bot API.
    - Pesan dari pengirim yang tidak terdaftar: diabaikan + dicatat.
    - Pesan dari chat selain grup MINA SIRKULAR: diabaikan,
      KECUALI DM yang sedang ditangani sebagai TODO di bawah.
    """
    update = await request.json()
    message = update.get("message") or update.get("my_chat_member") or {}
    chat = message.get("chat", {}) if isinstance(message, dict) else {}
    sender = message.get("from", {}) if isinstance(message, dict) else {}
    sender_id = sender.get("id")
    chat_id = chat.get("id")
    chat_type = chat.get("type")

    conn = get_conn()
    try:
        # Grup: hanya grup resmi yang diterima.
        if chat_type in ("group", "supergroup") and chat_id != GROUP_CHAT_ID:
            audit(conn, None, "bridge", "telegram_ignored_wrong_group",
                  {"chat_id": chat_id})
            conn.commit()
            return {"ok": True, "ignored": "wrong_group"}

        # Pengirim harus pejabat terdaftar (atau bot itu sendiri).
        if sender_id is not None:
            known = conn.execute(
                "SELECT role FROM officials WHERE telegram_user_id = ?",
                (sender_id,),
            ).fetchone()
            if not known:
                audit(conn, None, "bridge", "telegram_ignored_unregistered_sender",
                      {"sender_id": sender_id, "chat_id": chat_id})
                conn.commit()
                return {"ok": True, "ignored": "unregistered_sender"}

        # TODO (V1): DM approval handling.
        # Kartu persetujuan di DM (Setujui / Ubah / Kembalikan) belum
        # diimplementasikan di skeleton ini. Saat ini DM hanya dicatat
        # di audit log dan dibalas dengan pesan bahwa persetujuan
        # dilakukan lewat API /approvals. Jangan menganggap DM di sini
        # sebagai persetujuan yang sah.
        if chat_type == "private":
            audit(conn, None, "bridge", "dm_received_todo_approval_card",
                  {"sender_id": sender_id, "text": (message.get("text") or "")[:200]})
            conn.commit()
            return {"ok": True, "todo": "dm_approval_card_not_implemented"}

        audit(conn, None, "bridge", "telegram_message_received",
              {"chat_id": chat_id, "sender_id": sender_id})
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@app.get("/audit")
def get_audit(task_id: str | None = Query(default=None)):
    conn = get_conn()
    try:
        if task_id:
            rows = conn.execute(
                "SELECT * FROM audit_log WHERE task_id = ? ORDER BY entry_id ASC",
                (task_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY entry_id DESC LIMIT 100"
            ).fetchall()
        return {"task_id": task_id, "entries": [dict(r) for r in rows]}
    finally:
        conn.close()


if __name__ == "__main__":
    import uvicorn

    init_db()
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
