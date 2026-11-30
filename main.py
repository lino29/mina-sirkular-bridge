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

V1 (0.2.0): perintah grup Telegram (lihat "Perintah grup Telegram (V1)"
di README). Perintah di grup hanya membuat dan memeriksa tugas;
persetujuan TETAP tidak ada di grup.

V2 (0.3.0): satu bot per peran untuk PENGIRIMAN ke grup (lihat
"Satu bot per peran (V2)" di README). Jawaban Muse di grup tampil
sebagai pesan dari bot peran itu (mis. bot Agen Ketua, bot Agen
Bendahara), BUKAN dari akun pribadi pejabat (@r4ndy20 /
@randy_jeksen — akun itu tidak pernah dipakai untuk mengirim).
PENERIMAAN perintah tetap lewat SATU bot utama (webhook yang sama),
supaya satu perintah tidak diproses dua kali.

V3 (0.4.0): chatting proyek lewat Muse, tanpa API LLM baru.
- Grup: pesan biasa yang memanggil bot (mention / balas pesan bot),
  diawali kata tanya (halo, tolong, jelaskan, tanya, apa, berapa,
  bagaimana, kenapa, kapan, di mana), atau mengandung "?", atau
  perintah /tanya, diteruskan sebagai tugas chat ke Muse peran
  tujuan. Pesan biasa lainnya tetap hanya dicatat, tidak dijawab.
- DM ke bot utama: pesan dari pejabat aktif diteruskan sebagai
  tugas chat ke Muse perannya sendiri (Dude -> Ketua, Jeksen ->
  Bendahara). DM ke bot per peran belum dipasang webhooknya;
  DM ke bot utama yang dipakai dulu.
- Jawaban chat HANYA boleh dari dokumen proyek (lihat
  Pengetahuan-Proyek-MINA-SIRKULAR.md). Kalau datanya tidak ada,
  jawab tidak tercatat, jangan mengarang.
- Jawaban chat dikirim OTOMATIS saat Muse mengirim hasil dengan
  status "done" (tanpa persetujuan manusia), karena sifatnya
  baca-saja. Tugas biasa tetap butuh persetujuan lewat /approvals.
  Jawaban diberi label "[Agen <peran>]" supaya jelas itu jawaban
  agen, bukan pernyataan manusia pejabatnya.

V4 (0.5.0): fast path kata kunci, kirim dokumen, database persisten.
- Fast path (V4-7): pertanyaan yang sering ditanyakan dan cocok
  kata kuncinya secara jelas dijawab LANGSUNG oleh bridge dari
  fakta di KNOWLEDGE.md, tanpa membangunkan Muse (instan).
  Hanya bila kecocokan kata kunci jelas dan jawabannya ada di
  KNOWLEDGE.md; kalau ragu, alur tanya normal ke Muse tetap jalan.
  Jawaban diberi label "[Agen <peran>]" yang sama dan dicatat
  di audit sebagai fast_path_answered. Tanpa LLM langsung.
- Kirim dokumen (V4-1): perintah grup /dokumen membuat tugas
  type "dokumen". Muse mengunggah file lewat POST
  /tasks/{task_id}/file (multipart, X-API-Key peran tujuan,
  maks. 10 MB, hanya .pdf/.xlsx/.docx/.md). File TIDAK PERNAH
  dikirim otomatis: baru dikirim ke grup via sendDocument saat
  pejabat menyetujui lewat POST /approvals dengan
  action_type "kirim_dokumen". Setelah terkirim, file lokal
  dihapus (Telegram menyimpan salinannya).
- Database persisten (V4-5): DATABASE_PATH sudah didukung sejak
  MVP; di Railway, mount Volume ke path itu (mis. /data) dan
  set DATABASE_PATH=/data/bridge.db supaya SQLite tidak hilang
  saat redeploy. File dokumen ikut disimpan di bawah direktori
  yang sama (FILES_BASE), jadi ikut persisten bersama volume.

KEAMANAN:
  * Token bot Telegram HANYA dari env var. Bot utama:
    TELEGRAM_BOT_TOKEN. Bot per peran (V2, opsional):
    TELEGRAM_BOT_TOKEN_KETUA, TELEGRAM_BOT_TOKEN_BENDAHARA,
    TELEGRAM_BOT_TOKEN_SEKRETARIS, TELEGRAM_BOT_TOKEN_TEKNIS.
    Jangan pernah menulis token di kode, file .env yang di-commit,
    chat, atau log. Nilai token tidak pernah dicatat di audit log;
    yang dicatat hanya NAMA bot yang dipakai (mis. "ketua").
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
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Header, HTTPException, Query, Request, UploadFile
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
# V2: token bot per peran (opsional). Setiap peran boleh punya bot
# sendiri untuk PENGIRIMAN ke grup, supaya jawaban Muse tampil
# sebagai pesan dari bot peran itu. Kalau token per peran tidak
# disetel, pengiriman jatuh kembali ke bot utama di atas.
ROLE_BOT_TOKENS = {
    "ketua": os.environ.get("TELEGRAM_BOT_TOKEN_KETUA", ""),
    "bendahara": os.environ.get("TELEGRAM_BOT_TOKEN_BENDAHARA", ""),
    "sekretaris": os.environ.get("TELEGRAM_BOT_TOKEN_SEKRETARIS", ""),
    "teknis": os.environ.get("TELEGRAM_BOT_TOKEN_TEKNIS", ""),
}
try:
    API_KEYS = json.loads(os.environ.get("API_KEYS_JSON", "{}"))
except json.JSONDecodeError:
    API_KEYS = {}

PROJECT_NAME = "MINA SIRKULAR berbasis BSF"
VERSION = "0.5.0-v4"

# File dokumen yang diunggah Muse (V4-1) disimpan sementara di bawah
# direktori yang sama dengan database, supaya ikut persisten bila
# DATABASE_PATH menunjuk ke Railway Volume (mis. /data/bridge.db
# -> file di /data/files/<task_id>/). Jangan pernah di-commit.
FILES_BASE = Path(DATABASE_PATH).parent / "files"
MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB
ALLOWED_FILE_EXTS = {".pdf", ".xlsx", ".docx", ".md"}
FILE_MIME_TYPES = {
    ".pdf": "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown",
}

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
CREATE TABLE IF NOT EXISTS group_commands (
    telegram_message_id INTEGER PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    sender_id INTEGER,
    command TEXT NOT NULL,
    task_id TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_questions (
    chat_id INTEGER NOT NULL,
    telegram_message_id INTEGER NOT NULL,
    task_id TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, telegram_message_id)
);
CREATE TABLE IF NOT EXISTS task_files (
    task_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    uploaded_by TEXT NOT NULL,
    uploaded_at TEXT NOT NULL,
    sent_at TEXT,
    PRIMARY KEY (task_id, filename)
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


def get_official_by_user_id(conn, telegram_user_id: int | None):
    """Cari pejabat aktif berdasarkan telegram_user_id pengirim."""
    if telegram_user_id is None:
        return None
    row = conn.execute(
        "SELECT * FROM officials WHERE telegram_user_id = ?",
        (telegram_user_id,),
    ).fetchone()
    return dict(row) if row else None


def create_task_record(conn, from_role: str, to_role: str, type_: str,
                       instruction: str, payload: dict | None):
    """Buat satu tugas dan catat audit. Dipakai POST /tasks dan
    perintah grup V1, supaya aturannya sama di kedua jalur."""
    task_id = f"T-{uuid.uuid4().hex[:6].upper()}"
    phash = payload_hash_of(payload) if payload else None
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO tasks (task_id, from_role, to_role, type, instruction,"
        " context_refs, deadline, status, payload_hash, created_at)"
        " VALUES (?, ?, ?, ?, ?, '[]', NULL, 'open', ?, ?)",
        (task_id, from_role, to_role, type_, instruction, phash, now),
    )
    audit(conn, task_id, from_role, "task_created",
          {"to_role": to_role, "type": type_})
    return task_id, phash


# ---------------------------------------------------------------------------
# Chat proyek V3
# ---------------------------------------------------------------------------
# Tugas chat memakai tabel tasks yang sama, dengan type "tanya".
# context_refs menyimpan satu string JSON: {"chat_id": ..., 
# "message_id": ..., "is_dm": true/false}. Jawaban dikirim ke chat_id
# itu saat Muse mengirim hasil dengan status "done" (lihat
# submit_result). Tugas chat TIDAK boleh mengubah data atau
# menyetujui apa pun; sifatnya baca-saja dari dokumen proyek.

CHAT_TRIGGERS = ("halo", "tolong", "jelaskan", "tanya", "apa ", "apa?",
                 "berapa", "bagaimana", "kenapa", "kapan", "di mana",
                 "dimana", "siapa", "bisakah", "bolehkah")


def create_chat_task(conn, from_role: str, to_role: str, instruction: str,
                     chat_id: int, message_id, is_dm: bool):
    """Buat tugas chat V3 dan catat audit + idempotensi pesannya."""
    payload = {"judul": instruction[:80], "chat": True,
               "telegram_message_id": message_id,
               "telegram_chat_id": chat_id, "is_dm": is_dm}
    task_id, phash = create_task_record(
        conn, from_role, to_role, "tanya", instruction, payload)
    ctx = json.dumps({"chat_id": chat_id, "message_id": message_id,
                      "is_dm": is_dm}, ensure_ascii=False)
    conn.execute("UPDATE tasks SET context_refs = ? WHERE task_id = ?",
                 (json.dumps([ctx], ensure_ascii=False), task_id))
    if message_id is not None:
        conn.execute(
            "INSERT OR IGNORE INTO chat_questions"
            " (chat_id, telegram_message_id, task_id, created_at)"
            " VALUES (?, ?, ?, ?)",
            (chat_id, message_id, task_id,
             datetime.now(timezone.utc).isoformat()),
        )
    return task_id, phash


def chat_already_seen(conn, chat_id: int, message_id) -> dict | None:
    if message_id is None:
        return None
    row = conn.execute(
        "SELECT * FROM chat_questions WHERE chat_id = ?"
        " AND telegram_message_id = ?",
        (chat_id, message_id),
    ).fetchone()
    return dict(row) if row else None


def chat_target_for(task: dict) -> dict | None:
    """Ambil chat tujuan jawaban dari context_refs tugas chat."""
    try:
        refs = json.loads(task.get("context_refs") or "[]")
        for item in refs:
            data = json.loads(item) if isinstance(item, str) else item
            if isinstance(data, dict) and "chat_id" in data:
                return data
    except Exception:
        return None
    return None


def pick_chat_role(text: str, sender_role: str, reply_to: dict | None) -> str:
    """Tentukan peran tujuan pertanyaan. Balasan ke pesan bot atau
    penyebutan 'ketua' / 'bendahara' di teks menang atas default
    (peran pengirim sendiri)."""
    low = (text or "").lower()
    if reply_to:
        uname = ((reply_to.get("from") or {}).get("username") or "").lower()
        if "ketua" in uname:
            return "ketua"
        if "bendahara" in uname:
            return "bendahara"
    if "ketua" in low:
        return "ketua"
    if "bendahara" in low:
        return "bendahara"
    return sender_role


def is_chat_trigger(text: str, message: dict) -> bool:
    """Apakah pesan biasa di grup layak diteruskan sebagai pertanyaan?
    Syarat: dari pejabat aktif, dan salah satu: membalas pesan bot,
    menyebut bot (entity mention), diawali kata tanya, atau mengandung '?'.
    Pesan biasa lainnya tetap hanya dicatat."""
    low = (text or "").strip().lower()
    if not low:
        return False
    reply_to = message.get("reply_to_message") or {}
    if isinstance(reply_to, dict) and (reply_to.get("from") or {}).get("is_bot"):
        return True
    for ent in message.get("entities") or []:
        if isinstance(ent, dict) and ent.get("type") == "mention":
            return True
    if "?" in low:
        return True
    return low.startswith(CHAT_TRIGGERS)


# ---------------------------------------------------------------------------
# Fast path kata kunci (V4-7)
# ---------------------------------------------------------------------------
# Pertanyaan yang sering ditanyakan dijawab LANGSUNG oleh bridge dari
# fakta di KNOWLEDGE.md, tanpa membangunkan Muse (instan). Aturan:
#  - Jawaban HANYA dari fakta yang tertulis di KNOWLEDGE.md di bawah.
#    Jangan mengarang angka; kalau tidak ada di daftar ini, kembalikan
#    None supaya alur tanya normal ke Muse tetap jalan.
#  - Kecocokan harus jelas: pemicu adalah frasa spesifik (mis. "termin i",
#    "rak november", "buku kas"), dicocokkan dengan batas kata supaya
#    "termin ii" tidak tertukar dengan "termin i". Urutan daftar:
#    yang paling spesifik dulu.
#  - Setiap jawaban diberi label "[Agen <peran>]" yang sama seperti
#    jawaban chat V3, dan dicatat di audit sebagai fast_path_answered.
#  - Idempotensi: pesan yang sama (chat_id, telegram_message_id) hanya
#    dijawab sekali, lewat tabel chat_questions yang sama dengan V3.

FAST_PATH_ENTRIES = [
    ("termin_ii",
     ["termin ii", "termin 2", "termin dua"],
     "Termin II adalah 35% dari pagu proyek, Rp 26.200.055 (USD 1.493,37), "
     "rencana pencairan Januari 2027. Syaratnya: bukti penggunaan layak "
     "minimal 70% Termin I, yaitu Rp 31.440.066, plus Laporan Kemajuan 1 "
     "yang dikirim paling lambat 4 Desember 2026."),
    ("termin_iii",
     ["termin iii", "termin 3", "termin tiga"],
     "Termin III maksimal 5% dari pagu proyek, Rp 3.742.865 (USD 213,34), "
     "berdasarkan biaya aktual yang layak, paling lambat 14 April 2027 "
     "jika Laporan Akhir lengkap dan benar pada 31 Maret 2027."),
    ("termin_i",
     ["termin i", "termin 1", "termin satu"],
     "Termin I adalah 60% dari pagu proyek, Rp 44.914.380 (USD 2.560,06), "
     "rencana pencairan 13 November 2026. Fokusnya: persiapan lokasi dan "
     "audit sumber organik, pengadaan wadah pilah, timbangan, biopond, rak, "
     "kandang induk dan nursery BSF, telur maggot/penetasan awal, APD, "
     "pembekalan relawan, dan pelatihan praktik pertama. Syarat Termin II: "
     "bukti penggunaan layak minimal 70% Termin I, yaitu Rp 31.440.066."),
    ("pagu_selisih",
     ["pagu", "selisih pagu", "selisih rab", "selisih 300"],
     "Pagu bruto perjanjian (S06) adalah Rp 74.857.300 (sekitar "
     "USD 4.266,77), sedangkan total RAB adalah Rp 74.857.000 "
     "(USD 4.266,75). Selisihnya Rp 300 dan belum dirinci. Jangan memakai "
     "total lembar tahap (Rp 73.607.000) sebagai nilai termin."),
    ("total_rab",
     ["total rab", "total anggaran", "total dana", "total proyek",
      "berapa total"],
     "Total RAB proyek adalah Rp 74.857.000 (USD 4.266,75), kurs acuan "
     "Rp 17.544,25 per USD 1. Pagu bruto perjanjian adalah Rp 74.857.300 "
     "— selisih Rp 300 dengan RAB belum dirinci."),
    ("kurs",
     ["kurs"],
     "Kurs acuan RAB adalah Rp 17.544,25 per USD 1."),
    ("rak_november",
     ["rak november", "rak nov"],
     "RAK November 2026 adalah Rp 27.320.000 (USD 1.557,21)."),
    ("rak_desember",
     ["rak desember", "rak des"],
     "RAK Desember 2026 adalah Rp 20.415.000 (USD 1.163,63)."),
    ("rak_januari",
     ["rak januari", "rak jan"],
     "RAK Januari 2027 adalah Rp 8.160.000 (USD 465,11)."),
    ("rak_februari",
     ["rak februari", "rak feb"],
     "RAK Februari 2027 adalah Rp 4.350.000 (USD 247,94)."),
    ("rak_maret",
     ["rak maret", "rak mar"],
     "RAK Maret 2027 adalah Rp 13.362.000 (USD 761,62)."),
    ("rak_semua",
     ["rak bulan", "rak bulanan", "total rak", "daftar rak"],
     "RAK bulanan: November 2026 Rp 27.320.000, Desember Rp 20.415.000, "
     "Januari 2027 Rp 8.160.000, Februari Rp 4.350.000, Maret "
     "Rp 13.362.000. Total Rp 73.607.000. Peringatan kas: RAK November + "
     "Desember (Rp 47.735.000) melebihi Termin I sebesar Rp 2.820.620."),
    ("rak_biopond",
     ["rak biopond", "rak untuk biopond"],
     "Menurut RAB, ada 2 rak biopond (M04a) untuk 10 biopond ±60 liter "
     "(M03). Modul membahas kebutuhan 20 biopond (10 pinjaman) — jumlah "
     "aktual menunggu inventaris."),
    ("ambang_70",
     ["70%", "tujuh puluh persen", "ambang"],
     "Ambang 70% Termin I adalah Rp 31.440.066. Itu syarat bukti "
     "penggunaan layak untuk pencairan Termin II, bersama Laporan Kemajuan "
     "1. RAK November (Rp 27.320.000) masih Rp 4.120.066 di bawah ambang ini."),
    ("laporan_kemajuan_1",
     ["laporan kemajuan", "4 desember", "4 des"],
     "Laporan Kemajuan 1 jatuh tempo paling lambat 4 Desember 2026."),
    ("kegiatan_berakhir",
     ["kapan berakhir", "berakhir", "akhir kegiatan", "kegiatan berakhir",
      "laporan akhir"],
     "Semua kegiatan berakhir 15 Maret 2027, dan Laporan Akhir paling "
     "lambat 31 Maret 2027. Termin III paling lambat 14 April 2027."),
    ("buku_kas",
     ["buku kas", "buku pengeluaran"],
     "Buku Pengeluaran per 30 November 2026: total Rp 0, 0 transaksi "
     "tercatat, 0 bukti. Baris contoh di template (16 Nov, bibit mangrove, "
     "Rp 450.000) adalah contoh template, BUKAN transaksi MINA SIRKULAR."),
]


def _fast_path_norm(text: str) -> str:
    """Normalisasi teks untuk pencocokan kata kunci: huruf kecil,
    tanda baca jadi spasi (kecuali % dan angka), spasi digabung."""
    low = (text or "").lower()
    low = re.sub(r"[^a-z0-9% ]+", " ", low)
    return re.sub(r"\s+", " ", low).strip()


def fast_path_answer(text: str) -> tuple[str, str] | None:
    """Kembalikan (key, jawaban) bila pertanyaan cocok dengan satu
    entri fast path secara jelas, atau None bila ragu — pemanggil
    lalu melanjutkan alur tanya normal ke Muse."""
    norm = _fast_path_norm(text)
    if not norm:
        return None
    for key, triggers, answer in FAST_PATH_ENTRIES:
        for trigger in triggers:
            if re.search(r"(?<!\w)" + re.escape(trigger) + r"(?!\w)", norm):
                return key, answer
    return None


async def try_fast_path(conn, text: str, to_role: str, chat_id: int,
                        message_id) -> bool:
    """Coba jawab langsung dari fast path. Kembalikan True bila
    dijawab (tugas tanya TIDAK dibuat), False bila tidak cocok."""
    found = fast_path_answer(text)
    if not found:
        return False
    key, answer = found
    if message_id is not None:
        conn.execute(
            "INSERT OR IGNORE INTO chat_questions"
            " (chat_id, telegram_message_id, task_id, created_at)"
            " VALUES (?, ?, ?, ?)",
            (chat_id, message_id, None,
             datetime.now(timezone.utc).isoformat()),
        )
    sent = await send_telegram_message(
        chat_id, f"[Agen {to_role}] {answer}", role=to_role)
    audit(conn, None, "bridge", "fast_path_answered",
          {"matched": key, "bot_role": bot_role_for(to_role),
           "chat_id": chat_id, "telegram_message_id": message_id,
           "result": "sent" if sent else "telegram_unavailable_token_not_set"})
    conn.commit()
    return True


# Perintah grup V1. Persetujuan sengaja TIDAK ada di daftar ini:
# tidak ada /setuju, /tolak, /approve, atau perintah persetujuan
# lain di grup. Persetujuan hanya lewat POST /approvals dari
# Muse pejabat di chat pribadi.
GROUP_HELP_TEXT = (
    "Perintah grup MINA SIRKULAR:\n"
    "/tugas <peran> <instruksi> - buat tugas untuk peran lain\n"
    "/dokumen <peran> <instruksi> - minta peran lain siapkan dokumen; "
    "file dikirim ke grup hanya setelah pejabat menyetujuinya\n"
    "/status <task_id> - lihat status tugas\n"
    "/laporan - Ketua minta rekap ke Bendahara\n"
    "/tanya <pertanyaan> - tanya soal proyek ke Agen Ketua/Bendahara\n"
    "/bantuan - daftar perintah ini\n"
    "\n"
    "Chat bebas soal proyek (V3): mention bot, balas pesan bot, atau "
    "tulis pertanyaan (mis. 'halo, tolong jelaskan Termin I') - "
    "pertanyaan diteruskan ke Muse peran tujuan, jawabannya dikirim "
    "di sini. Jawaban hanya dari dokumen proyek; kalau datanya tidak "
    "ada, agen menjawab tidak tercatat.\n"
    "\n"
    "Balasan dikirim oleh bot peran pengirim (V2). "
    "Persetujuan TIDAK dilakukan di grup. Persetujuan hanya lewat "
    "Muse pejabat di chat pribadi, via POST /approvals."
)
GROUP_ROLES = ("ketua", "bendahara", "sekretaris", "teknis")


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

def token_for_role(role: str | None) -> tuple[str, str | None]:
    """Pilih token bot untuk mengirim sebagai peran tertentu.

    Kembalikan (token, bot_role). bot_role adalah nama bot yang
    dipakai ("ketua", "bendahara", "sekretaris", "teknis", atau
    "main" untuk bot utama). Kalau token per peran tidak disetel,
    jatuh kembali ke bot utama. Kalau keduanya kosong, kembalikan
    ("", None). Nilai token TIDAK PERNAH dicatat / di-log di sini.
    """
    if role:
        per_role = ROLE_BOT_TOKENS.get(role, "")
        if per_role:
            return per_role, role
    if TELEGRAM_BOT_TOKEN:
        return TELEGRAM_BOT_TOKEN, "main"
    return "", None


def bot_role_for(role: str | None) -> str | None:
    """Nama bot yang akan dipakai untuk peran itu, tanpa tokennya."""
    return token_for_role(role)[1]


def bots_configured() -> dict:
    """Per peran, hanya apakah tokennya disetel (true/false).
    TIDAK PERNAH mengembalikan nilai token."""
    return {
        "ketua": bool(ROLE_BOT_TOKENS.get("ketua")),
        "bendahara": bool(ROLE_BOT_TOKENS.get("bendahara")),
        "sekretaris": bool(ROLE_BOT_TOKENS.get("sekretaris")),
        "teknis": bool(ROLE_BOT_TOKENS.get("teknis")),
        "main": bool(TELEGRAM_BOT_TOKEN),
    }


async def send_telegram_message(chat_id: int, text: str,
                                role: str | None = None) -> dict | None:
    """Kirim pesan ke Telegram sebagai bot peran `role` (V2).

    Kalau token bot peran itu disetel, pesan dikirim lewat bot
    peran itu, sehingga di grup tampil sebagai pesan dari bot
    peran itu. Kalau tidak disetel, jatuh kembali ke bot utama.
    Tanpa token sama sekali, kembalikan None dan jangan pernah
    gagalkan request utama karena Telegram.
    """
    token, bot_role = token_for_role(role)
    if not token:
        print("WARNING: tidak ada token bot; pesan tidak dikirim.")
        return None
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(url, json={"chat_id": chat_id, "text": text})
            resp.raise_for_status()
            return resp.json()
    except Exception as exc:  # noqa: BLE001 - kirim ulang ditangani idempotency
        # Log hanya nama botnya, BUKAN tokennya.
        print(f"WARNING: gagal kirim Telegram via bot {bot_role}: {exc}")
        return None


async def send_telegram_document(chat_id: int, file_path: Path, filename: str,
                                 caption: str,
                                 role: str | None = None) -> dict | None:
    """Kirim file ke Telegram sebagai bot peran `role` (V4-1, sendDocument).

    Dipakai HANYA setelah persetujuan manusia lewat POST /approvals
    dengan action_type "kirim_dokumen" — dokumen tidak pernah dikirim
    otomatis. Tanpa token, kembalikan None. Nilai token TIDAK PERNAH
    dicatat / di-log di sini.
    """
    token, bot_role = token_for_role(role)
    if not token:
        print("WARNING: tidak ada token bot; dokumen tidak dikirim.")
        return None
    url = f"https://api.telegram.org/bot{token}/sendDocument"
    mime = FILE_MIME_TYPES.get(file_path.suffix.lower(),
                               "application/octet-stream")
    try:
        with open(file_path, "rb") as fh:
            files = {"document": (filename, fh, mime)}
            data = {"chat_id": str(chat_id), "caption": caption[:1024]}
            async with httpx.AsyncClient(timeout=60) as client:
                resp = await client.post(url, data=data, files=files)
                resp.raise_for_status()
                return resp.json()
    except Exception as exc:  # noqa: BLE001 - kirim ulang ditangani idempotency
        print(f"WARNING: gagal kirim dokumen Telegram via bot {bot_role}: {exc}")
        return None


def get_task_file(conn, task_id: str) -> dict | None:
    """Ambil file dokumen yang sudah diunggah untuk tugas ini (V4-1)."""
    row = conn.execute(
        "SELECT * FROM task_files WHERE task_id = ? AND sent_at IS NULL"
        " ORDER BY uploaded_at DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(title="MINA SIRKULAR Bridge", version=VERSION)


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/health")
def health():
    return {"status": "ok", "project": PROJECT_NAME, "version": VERSION,
            "bots": bots_configured()}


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
async def submit_result(task_id: str, body: TaskResult):
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Tugas tidak ditemukan")
        if body.status not in ("awaiting_approval", "done", "failed"):
            raise HTTPException(status_code=400, detail="status hasil tidak valid")
        task = dict(row)
        conn.execute(
            "UPDATE tasks SET result_text = ?, status = ? WHERE task_id = ?",
            (body.result_text, body.status, task_id),
        )
        audit(conn, task_id, task["to_role"], "result_submitted",
              {"status": body.status})
        conn.commit()
        # V3: jawaban chat dikirim otomatis saat Muse mengirim hasil
        # dengan status "done". Ini pengecualian yang disengaja untuk
        # jawaban baca-saja; tugas biasa tetap menunggu persetujuan
        # lewat /approvals dan TIDAK dikirim di sini.
        if task.get("type") in ("tanya", "chat") and body.status == "done":
            target = chat_target_for(task)
            if not target:
                return {"task_id": task_id, "status": body.status,
                        "chat_sent": False, "reason": "no_chat_target"}
            chat_id = target["chat_id"]
            key = idempotency_key_for(task_id, "chat_answer", task["to_role"])
            existing = conn.execute(
                "SELECT * FROM executions WHERE idempotency_key = ?", (key,)
            ).fetchone()
            if existing:
                return {"task_id": task_id, "status": body.status,
                        "chat_sent": True, "duplicate": True,
                        "result": dict(existing)["result"]}
            answer = (body.result_text or "").strip()
            if len(answer) > 3900:
                answer = answer[:3897] + "..."
            text = f"[Agen {task['to_role']}] {answer}"
            sent = await send_telegram_message(
                chat_id, text, role=task["to_role"])
            result = "sent" if sent else "telegram_unavailable_token_not_set"
            telegram_message_id = None
            if sent and isinstance(sent.get("result"), dict):
                telegram_message_id = str(sent["result"].get("message_id"))
            now = datetime.now(timezone.utc).isoformat()
            execution_id = f"E-{uuid.uuid4().hex[:6].upper()}"
            conn.execute(
                "INSERT INTO executions (execution_id, task_id, idempotency_key,"
                " permission_ref, result, telegram_message_id, executed_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (execution_id, task_id, key, None, result,
                 telegram_message_id, now),
            )
            audit(conn, task_id, task["to_role"], "chat_answer_sent",
                  {"execution_id": execution_id, "idempotency_key": key,
                   "result": result, "bot_role": bot_role_for(task["to_role"]),
                   "chat_id": chat_id})
            conn.commit()
            return {"task_id": task_id, "status": body.status,
                    "chat_sent": result == "sent", "result": result,
                    "execution_id": execution_id}
        return {"task_id": task_id, "status": body.status}
    finally:
        conn.close()


@app.post("/tasks/{task_id}/file")
async def upload_task_file(task_id: str, file: UploadFile = File(...),
                           x_api_key: str | None = Header(default=None, alias="X-API-Key")):
    """Unggah file dokumen untuk tugas type "dokumen" (V4-1).

    Hanya Muse peran tujuan tugas yang boleh mengunggah (header
    X-API-Key harus cocok dengan kunci peran itu). Batas 10 MB,
    ekstensi hanya .pdf/.xlsx/.docx/.md. File disimpan sementara di
    FILES_BASE/<task_id>/ dan baru dikirim ke grup setelah pejabat
    menyetujui lewat POST /approvals (action_type "kirim_dokumen").
    """
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Tugas tidak ditemukan")
        task = dict(row)
        if task.get("type") != "dokumen":
            raise HTTPException(
                status_code=400,
                detail="Hanya tugas type 'dokumen' yang bisa menerima file")
        if task.get("status") == "done":
            raise HTTPException(
                status_code=400, detail="Tugas sudah selesai, file tidak diterima")
        check_api_key(task["to_role"], x_api_key)
        filename = Path(file.filename or "").name
        ext = Path(filename).suffix.lower()
        if not filename or ext not in ALLOWED_FILE_EXTS:
            raise HTTPException(
                status_code=400,
                detail=f"Ekstensi tidak diizinkan: {ext or '(tanpa ekstensi)'}."
                       " Hanya .pdf, .xlsx, .docx, .md")
        content = await file.read()
        if len(content) > MAX_FILE_BYTES:
            raise HTTPException(
                status_code=400,
                detail=f"File terlalu besar: {len(content)} byte, maks 10 MB")
        if not content:
            raise HTTPException(status_code=400, detail="File kosong")
        dest_dir = FILES_BASE / task_id
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / filename
        dest.write_bytes(content)
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO task_files (task_id, filename, stored_path,"
            " size_bytes, uploaded_by, uploaded_at, sent_at)"
            " VALUES (?, ?, ?, ?, ?, ?, NULL)"
            " ON CONFLICT(task_id, filename) DO UPDATE SET"
            " stored_path = excluded.stored_path,"
            " size_bytes = excluded.size_bytes,"
            " uploaded_by = excluded.uploaded_by,"
            " uploaded_at = excluded.uploaded_at, sent_at = NULL",
            (task_id, filename, str(dest), len(content),
             task["to_role"], now),
        )
        audit(conn, task_id, task["to_role"], "file_uploaded",
              {"filename": filename, "size_bytes": len(content)})
        conn.commit()
        return {"task_id": task_id, "filename": filename,
                "size_bytes": len(content), "stored": True}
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

        # V4-1: kirim dokumen — hanya bila ada file yang diunggah,
        # dan hanya setelah persetujuan ini. Kalau pengiriman gagal
        # (mis. token belum disetel), file tetap disimpan dan tugas
        # tidak ditandai done, supaya persetujuan berikutnya bisa
        # mencoba lagi; kunci idempotensi belum tercatat.
        if body.action_type == "kirim_dokumen":
            doc = get_task_file(conn, body.task_id)
            if not doc:
                raise HTTPException(
                    status_code=400,
                    detail="Belum ada file yang diunggah untuk tugas ini;"
                           " dokumen tidak dikirim")
            file_path = Path(doc["stored_path"])
            if not file_path.is_file():
                raise HTTPException(
                    status_code=400,
                    detail="File dokumen tidak ditemukan di bridge;"
                           " unggah ulang lewat POST /tasks/{task_id}/file")
            caption = (f"[{task['task_id']}] {doc['filename']} - disetujui"
                       f" oleh {body.approver_role}.")
            sent = await send_telegram_document(
                GROUP_CHAT_ID, file_path, doc["filename"], caption,
                role=body.approver_role)
            if not sent:
                return {"approval_id": approval_id, "decision": "approve",
                        "executed": False, "duplicate": False,
                        "result": "telegram_unavailable_token_not_set",
                        "idempotency_key": key}
            result = "sent"
            telegram_message_id = None
            if isinstance(sent.get("result"), dict):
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
                "UPDATE task_files SET sent_at = ? WHERE task_id = ?"
                " AND filename = ?",
                (now, body.task_id, doc["filename"]),
            )
            conn.execute(
                "UPDATE tasks SET status = 'done' WHERE task_id = ?",
                (body.task_id,),
            )
            audit(conn, body.task_id, body.approver_role, "document_sent",
                  {"execution_id": execution_id, "idempotency_key": key,
                   "result": result, "filename": doc["filename"],
                   "size_bytes": doc["size_bytes"],
                   "bot_role": bot_role_for(body.approver_role)})
            conn.commit()
            # File lokal dihapus setelah terkirim (Telegram menyimpan
            # salinannya). Kegagalan hapus tidak menggagalkan hasil.
            try:
                file_path.unlink()
                parent = file_path.parent
                if parent.is_dir() and not any(parent.iterdir()):
                    parent.rmdir()
            except OSError:
                pass
            return {"approval_id": approval_id, "decision": "approve",
                    "executed": True, "duplicate": False,
                    "execution_id": execution_id, "idempotency_key": key,
                    "result": result, "filename": doc["filename"]}

        # Eksekusi MVP: kirim ringkasan ke grup Telegram.
        # V2: dikirim oleh bot peran penyetuju, supaya di grup tampil
        # sebagai pesan dari bot peran itu (mis. bot Agen Bendahara).
        # Kalau token bot peran itu belum disetel, jatuh ke bot utama.
        # Tindakan nyata (mis. mencatat Buku Kas) TIDAK dilakukan di
        # sini pada MVP — bridge hanya meneruskan pesan; pencatatan
        # tetap menunggu V1 dan tetap dicatat di audit log.
        text = (
            f"[{task['task_id']}] {body.action_type} disetujui oleh "
            f"{body.approver_role}. Penerima: {recipient}."
        )
        sent = await send_telegram_message(
            GROUP_CHAT_ID, text, role=body.approver_role)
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
              {"execution_id": execution_id, "idempotency_key": key, "result": result,
               "bot_role": bot_role_for(body.approver_role)})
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
    - V1: perintah grup (/) dari pejabat aktif di grup resmi
      diproses di sini, sebelum pencatatan pesan biasa. Perintah
      TIDAK pernah menjadi persetujuan: tidak ada perintah
      /setuju, /tolak, atau /approve di grup.
    Webhook selalu mengembalikan {"ok": true, ...}, bahkan saat
    perintah salah format: kesalahannya dijelaskan lewat balasan
    di grup, bukan sebagai HTTP error.
    """
    try:
        update = await request.json()
    except Exception:
        return {"ok": True, "ignored": "invalid_json"}
    if not isinstance(update, dict):
        return {"ok": True, "ignored": "invalid_update"}

    message = update.get("message") or update.get("my_chat_member") or {}
    if not isinstance(message, dict):
        return {"ok": True, "ignored": "invalid_message"}
    chat = message.get("chat", {}) if isinstance(message.get("chat"), dict) else {}
    sender = message.get("from", {}) if isinstance(message.get("from"), dict) else {}
    sender_id = sender.get("id")
    chat_id = chat.get("id")
    chat_type = chat.get("type")
    text = message.get("text") or ""
    message_id = message.get("message_id")

    conn = get_conn()
    try:
        # Grup: hanya grup resmi yang diterima.
        if chat_type in ("group", "supergroup") and chat_id != GROUP_CHAT_ID:
            audit(conn, None, "bridge", "telegram_ignored_wrong_group",
                  {"chat_id": chat_id})
            conn.commit()
            return {"ok": True, "ignored": "wrong_group"}

        # Pengirim harus pejabat terdaftar (atau bot itu sendiri).
        sender_official = None
        if sender_id is not None:
            sender_official = get_official_by_user_id(conn, sender_id)
            if not sender_official:
                audit(conn, None, "bridge", "telegram_ignored_unregistered_sender",
                      {"sender_id": sender_id, "chat_id": chat_id})
                conn.commit()
                return {"ok": True, "ignored": "unregistered_sender"}

        # V3: DM ke bot utama. Pesan dari pejabat aktif diteruskan
        # sebagai tugas chat ke Muse perannya sendiri (Dude -> Ketua,
        # Jeksen -> Bendahara). DM TIDAK pernah menjadi persetujuan:
        # persetujuan tetap lewat POST /approvals dari Muse pejabat.
        # DM ke bot per peran belum dipasang webhooknya; DM ke bot
        # utama yang dipakai dulu.
        if chat_type == "private":
            if not sender_official or not sender_official.get("active"):
                audit(conn, None, "bridge", "telegram_ignored_inactive_sender",
                      {"sender_id": sender_id, "chat_id": chat_id})
                conn.commit()
                return {"ok": True, "ignored": "inactive_sender"}
            sender_role = sender_official["role"]
            if text.strip().startswith("/"):
                first, _, _rest = text.strip().partition(" ")
                dm_cmd = first[1:].split("@")[0].lower()
                if dm_cmd in ("bantuan", "help", "start"):
                    await send_telegram_message(
                        chat_id, GROUP_HELP_TEXT, role=sender_role)
                    audit(conn, None, "bridge", "dm_help_sent",
                          {"sender_role": sender_role, "sender_id": sender_id})
                    conn.commit()
                    return {"ok": True, "command": dm_cmd}
                audit(conn, None, "bridge", "dm_command_unknown",
                      {"command": dm_cmd, "sender_role": sender_role})
                conn.commit()
                await send_telegram_message(
                    chat_id, "Perintah tidak dikenal di DM. Ketik /bantuan.",
                    role=sender_role)
                return {"ok": True, "ignored": "unknown_dm_command"}
            if not text.strip():
                audit(conn, None, "bridge", "dm_received_no_text",
                      {"sender_id": sender_id})
                conn.commit()
                return {"ok": True, "ignored": "no_text"}
            seen = chat_already_seen(conn, chat_id, message_id)
            if seen:
                audit(conn, seen.get("task_id"), "bridge",
                      "chat_duplicate_ignored",
                      {"telegram_message_id": message_id, "chat_id": chat_id})
                conn.commit()
                return {"ok": True, "duplicate": True}
            # V4-7: fast path — jawab langsung bila cocok kata kunci.
            if await try_fast_path(conn, text.strip(), sender_role,
                                   chat_id, message_id):
                return {"ok": True, "fast_path": True}
            task_id, _ = create_chat_task(
                conn, sender_role, sender_role, text.strip(),
                chat_id, message_id, True)
            audit(conn, task_id, "bridge", "dm_chat_received",
                  {"sender_role": sender_role, "sender_id": sender_id,
                   "telegram_message_id": message_id,
                   "bot_role": bot_role_for(sender_role)})
            conn.commit()
            await send_telegram_message(
                chat_id,
                f"Pertanyaanmu diteruskan ke Agen {sender_role}. "
                "Jawabannya akan dikirim di sini setelah Muse menjawab.",
                role=sender_role)
            return {"ok": True, "chat": True, "task_id": task_id}

        # --- Perintah grup V1 -------------------------------------------
        # Hanya untuk pesan teks berawalan "/" di grup resmi, dari
        # pejabat AKTIF. Pesan biasa tetap dicatat seperti sebelumnya.
        if chat_type in ("group", "supergroup") and text.strip().startswith("/"):
            if not sender_official or not sender_official.get("active"):
                audit(conn, None, "bridge", "telegram_ignored_inactive_sender",
                      {"sender_id": sender_id, "chat_id": chat_id})
                conn.commit()
                return {"ok": True, "ignored": "inactive_sender"}

            # Idempotensi: Telegram bisa mengirim ulang update yang
            # sama. Jika message_id ini sudah diproses, jangan buat
            # tugas kedua.
            existing_cmd = None
            if message_id is not None:
                row = conn.execute(
                    "SELECT * FROM group_commands"
                    " WHERE telegram_message_id = ? AND chat_id = ?",
                    (message_id, chat_id),
                ).fetchone()
                existing_cmd = dict(row) if row else None
            if existing_cmd:
                audit(conn, existing_cmd.get("task_id"), "bridge",
                      "group_command_duplicate_ignored",
                      {"telegram_message_id": message_id, "chat_id": chat_id,
                       "command": existing_cmd.get("command")})
                conn.commit()
                if existing_cmd.get("task_id"):
                    # V2: balasan duplikat dari bot peran pengirim.
                    await send_telegram_message(
                        GROUP_CHAT_ID,
                        f"Tugas {existing_cmd['task_id']} sudah dibuat sebelumnya"
                        " (pesan duplikat diabaikan).",
                        role=sender_official["role"] if sender_official else None)
                return {"ok": True, "duplicate": True}

            # Parse: /perintah[@namabot] argumen...
            first, _, rest = text.strip().partition(" ")
            command = first[1:].split("@")[0].lower()
            args = rest.strip()
            sender_role = sender_official["role"]
            task_id = None
            reply = None
            event = "group_command_received"

            if command in ("bantuan", "help"):
                reply = GROUP_HELP_TEXT
            elif command == "tugas":
                parts = args.split(None, 1)
                if len(parts) < 2 or not parts[1].strip():
                    reply = ("Format: /tugas <peran> <instruksi>. Contoh: "
                             "/tugas bendahara Siapkan rekap pengeluaran.")
                else:
                    target_role = parts[0].lower()
                    instruction = parts[1].strip()
                    if target_role not in GROUP_ROLES:
                        reply = (f"Peran tujuan tidak dikenal: {target_role}. "
                                 "Peran: ketua, bendahara, sekretaris, teknis.")
                    else:
                        target = get_official(conn, target_role)
                        if not target or not target["active"]:
                            reply = (f"Peran {target_role} belum aktif / belum "
                                     "ditunjuk, tugas tidak dibuat.")
                        else:
                            payload = {"judul": instruction[:80],
                                       "perintah_grup": True,
                                       "telegram_message_id": message_id,
                                       "telegram_chat_id": chat_id}
                            task_id, _ = create_task_record(
                                conn, sender_role, target_role,
                                "perintah_grup", instruction, payload)
                            short = instruction if len(instruction) <= 100 \
                                else instruction[:97] + "..."
                            reply = (f"Tugas {task_id} dibuat: {sender_role} -> "
                                     f"{target_role} - {short}. Agen {target_role} "
                                     "akan memeriksa di bridge.")
            elif command == "dokumen":
                # V4-1: minta peran lain menyiapkan dokumen. Sama seperti
                # /tugas, tapi type "dokumen": Muse peran tujuan mengunggah
                # file lewat POST /tasks/{task_id}/file, dan file baru
                # dikirim ke grup setelah pejabat menyetujui lewat
                # POST /approvals (action_type "kirim_dokumen").
                parts = args.split(None, 1)
                if len(parts) < 2 or not parts[1].strip():
                    reply = ("Format: /dokumen <peran> <instruksi>. Contoh: "
                             "/dokumen bendahara Buatkan rekap pengeluaran "
                             "November dalam Excel.")
                else:
                    target_role = parts[0].lower()
                    instruction = parts[1].strip()
                    if target_role not in GROUP_ROLES:
                        reply = (f"Peran tujuan tidak dikenal: {target_role}. "
                                 "Peran: ketua, bendahara, sekretaris, teknis.")
                    else:
                        target = get_official(conn, target_role)
                        if not target or not target["active"]:
                            reply = (f"Peran {target_role} belum aktif / belum "
                                     "ditunjuk, tugas tidak dibuat.")
                        else:
                            payload = {"judul": instruction[:80],
                                       "perintah_grup": True,
                                       "telegram_message_id": message_id,
                                       "telegram_chat_id": chat_id}
                            task_id, _ = create_task_record(
                                conn, sender_role, target_role,
                                "dokumen", instruction, payload)
                            short = instruction if len(instruction) <= 100 \
                                else instruction[:97] + "..."
                            reply = (f"Tugas dokumen {task_id} dibuat: "
                                     f"{sender_role} -> {target_role} - {short}. "
                                     f"Agen {target_role} akan menyiapkan file. "
                                     "File dikirim ke grup hanya setelah "
                                     "disetujui pejabat.")
            elif command == "status":
                wanted = args.split(None, 1)[0] if args else ""
                if not wanted:
                    reply = "Format: /status <task_id>. Contoh: /status T-ABC123"
                else:
                    row = conn.execute(
                        "SELECT * FROM tasks WHERE task_id = ?", (wanted,)
                    ).fetchone()
                    if not row:
                        reply = f"Tugas {wanted} tidak ditemukan."
                    else:
                        t = dict(row)
                        task_id = t["task_id"]
                        reply = (f"Tugas {t['task_id']}: {t['from_role']} -> "
                                 f"{t['to_role']} | {t['type']} | status: "
                                 f"{t['status']}")
                        if t.get("result_text"):
                            reply += f"\nHasil: {t['result_text'][:300]}"
            elif command == "tanya":
                if not args:
                    reply = ("Format: /tanya <pertanyaan soal proyek>. Contoh: "
                             "/tanya Jelaskan Termin I itu apa?")
                else:
                    to_role = pick_chat_role(
                        args, sender_role, message.get("reply_to_message"))
                    target = get_official(conn, to_role)
                    if not target or not target["active"]:
                        reply = (f"Peran {to_role} belum aktif / belum "
                                 "ditunjuk, pertanyaan tidak diteruskan.")
                    else:
                        # V4-7: fast path — jawab langsung bila cocok kata kunci.
                        if await try_fast_path(conn, args, to_role,
                                               chat_id, message_id):
                            event = "fast_path_answered"
                            reply = None
                        else:
                            task_id, _ = create_chat_task(
                                conn, sender_role, to_role, args,
                                chat_id, message_id, False)
                            event = "chat_question_received"
                            reply = (f"Pertanyaan diteruskan ke Agen {to_role} "
                                     f"({task_id}). Jawabannya akan dikirim di sini "
                                     "setelah Muse menjawab.")
            elif command == "laporan":
                if sender_role != "ketua":
                    reply = "Perintah /laporan hanya untuk Ketua di MVP ini."
                else:
                    target = get_official(conn, "bendahara")
                    if not target or not target["active"]:
                        reply = ("Peran bendahara belum aktif / belum ditunjuk, "
                                 "tugas tidak dibuat.")
                    else:
                        payload = {"judul": "Laporan kemajuan"}
                        task_id, _ = create_task_record(
                            conn, "ketua", "bendahara", "siapkan_bahan_laporan",
                            "Siapkan rekap kemajuan dan pengeluaran periode "
                            "berjalan untuk laporan Ketua", payload)
                        reply = (f"Tugas {task_id} dibuat: ketua -> bendahara - "
                                 "Siapkan rekap kemajuan dan pengeluaran periode "
                                 "berjalan untuk laporan Ketua. Agen bendahara "
                                 "akan memeriksa di bridge.")
            else:
                # Termasuk /setuju, /tolak, /approve: sengaja tidak ada
                # perintah persetujuan di grup.
                event = "group_command_unknown"
                reply = ("Perintah tidak dikenal. Ketik /bantuan untuk "
                         "daftar perintah.")

            audit(conn, task_id, "bridge", event,
                  {"command": command, "sender_role": sender_role,
                   "sender_id": sender_id, "telegram_message_id": message_id,
                   "bot_role": bot_role_for(sender_role)})
            if message_id is not None:
                conn.execute(
                    "INSERT OR IGNORE INTO group_commands"
                    " (telegram_message_id, chat_id, sender_id, command, task_id, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (message_id, chat_id, sender_id, command, task_id,
                     datetime.now(timezone.utc).isoformat()),
                )
            conn.commit()
            if reply:
                # V2: balasan perintah grup dikirim oleh bot peran
                # pengirim, supaya di grup tampil sebagai pesan dari
                # bot peran itu (mis. Ketua kirim /tugas, konfirmasi
                # datang dari bot Agen Ketua).
                await send_telegram_message(
                    GROUP_CHAT_ID, reply, role=sender_role)
            return {"ok": True, "command": command, "task_id": task_id,
                    "fast_path": event == "fast_path_answered"}

        # --- Chat bebas soal proyek V3 ----------------------------------
        # Pesan biasa di grup yang memanggil bot / diawali kata tanya /
        # mengandung "?" diteruskan sebagai tugas chat ke Muse peran
        # tujuan. Pesan biasa lainnya tetap hanya dicatat.
        if (chat_type in ("group", "supergroup") and text.strip()
                and not text.strip().startswith("/")
                and sender_official and sender_official.get("active")
                and is_chat_trigger(text, message)):
            seen = chat_already_seen(conn, chat_id, message_id)
            if seen:
                audit(conn, seen.get("task_id"), "bridge",
                      "chat_duplicate_ignored",
                      {"telegram_message_id": message_id, "chat_id": chat_id})
                conn.commit()
                return {"ok": True, "duplicate": True}
            sender_role = sender_official["role"]
            to_role = pick_chat_role(
                text, sender_role, message.get("reply_to_message"))
            target = get_official(conn, to_role)
            if not target or not target["active"]:
                await send_telegram_message(
                    GROUP_CHAT_ID,
                    f"Peran {to_role} belum aktif / belum ditunjuk, "
                    "pertanyaan tidak diteruskan.",
                    role=sender_role)
                audit(conn, None, "bridge", "chat_target_inactive",
                      {"to_role": to_role, "sender_role": sender_role})
                conn.commit()
                return {"ok": True, "ignored": "inactive_target"}
            # V4-7: fast path — jawab langsung bila cocok kata kunci.
            if await try_fast_path(conn, text.strip(), to_role,
                                   chat_id, message_id):
                return {"ok": True, "fast_path": True}
            task_id, _ = create_chat_task(
                conn, sender_role, to_role, text.strip(),
                chat_id, message_id, False)
            audit(conn, task_id, "bridge", "chat_question_received",
                  {"sender_role": sender_role, "sender_id": sender_id,
                   "telegram_message_id": message_id,
                   "bot_role": bot_role_for(to_role)})
            conn.commit()
            await send_telegram_message(
                GROUP_CHAT_ID,
                f"Pertanyaan diteruskan ke Agen {to_role} ({task_id}). "
                "Jawabannya akan dikirim di sini setelah Muse menjawab.",
                role=to_role)
            return {"ok": True, "chat": True, "task_id": task_id}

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
