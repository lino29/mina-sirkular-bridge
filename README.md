# Bridge Telegram — MINA SIRKULAR berbasis BSF

Bridge untuk tim agen Muse proyek **MINA SIRKULAR berbasis BSF**
(SMK Kristen Imanuel Laikit via UKS INTI).

Bridge adalah server kecil di luar Muse. Ia **bukan** fitur bawaan Muse
dan **bukan** workspace bersama di dalam Muse. Ia adalah titik temu
antara empat agen Muse pribadi (satu per pejabat) dan satu grup Telegram.

## Apa yang dilakukan bridge

- Menyimpan **tugas bernomor** (`T-XXXXXX`) dari satu agen ke agen lain.
- Menyimpan **izin**: satu kali dan rutin.
- Menyimpan **audit log** (hanya ditambah, tidak bisa diubah) untuk
  setiap tindakan: siapa menyetujui, apa yang diizinkan, dan hasilnya.
- Meneruskan pesan ke grup Telegram **MINA SIRKULAR**
  (`chat_id` supergroup sudah dikonfigurasi di `.env.example`).
- Melayani **polling terjadwal** dari agen Muse. Muse tidak menerima
  push, jadi tiap agen memeriksa tugas baru setiap beberapa menit.

## Aturan kunci

1. **Permintaan antar-agen boleh memulai pekerjaan, bukan kewenangan.**
   Agen Ketua boleh minta Agen Bendahara menyiapkan rekap, tapi
   pencatatan tetap disetujui bendahara asli.
2. **Persetujuan terikat versi.** Pejabat menyetujui isi, penerima, dan
   nominal yang persis ia lihat (`payload_hash`). Kalau ada yang berubah,
   izin gugur dan harus minta persetujuan baru.
3. **Izin satu kali** — satu tindakan, satu penerima, satu versi dokumen.
   **Izin rutin** — pekerjaan berulang dengan batas (jadwal, tanggal
   berakhir, batas jumlah/nominal), bisa dicabut kapan saja oleh pemiliknya.
4. **Retry tidak menggandakan.** Setiap eksekusi punya `idempotency_key`
   yang diturunkan dari `task_id + jenis tindakan + penerima` (bukan
   dari waktu). Kalau eksekusi yang sama diulang, bridge mengembalikan
   hasil lama, bukan menjalankan lagi.

## Peran MVP

| Peran | Pejabat | Telegram | Status |
|---|---|---|---|
| Ketua | Dude Pinontoan | @r4ndy20 | Aktif |
| Bendahara | Jeksen | @randy_jeksen | Aktif |
| Sekretaris | — (belum ditunjuk) | — | Non-aktif (placeholder) |
| Teknis | — (belum ditunjuk) | — | Non-aktif (placeholder) |

Tugas ke peran non-aktif akan ditolak dengan pesan yang jelas — itu
sengaja, supaya tidak ada tugas yang masuk ke peran kosong. Saat
Sekretaris / Teknis ditunjuk, aktifkan di tabel `officials` (lihat
bagian "Menambah Sekretaris / Teknis" di bawah).

## Struktur file

| File | Isi |
|---|---|
| `main.py` | Aplikasi FastAPI + SQLite (`data/bridge.db`). 6 tabel: `officials`, `tasks`, `approvals`, `permissions`, `executions`, `audit_log`. |
| `requirements.txt` | `fastapi`, `uvicorn`, `httpx` (untuk Telegram Bot API), `pydantic`. |
| `railway.json` | Konfigurasi deploy Railway, healthcheck di `/health`. |
| `Procfile` | Perintah start: `uvicorn main:app --host 0.0.0.0 --port $PORT`. |
| `.env.example` | Contoh variabel environment — **hanya placeholder, tanpa nilai asli**. |
| `.gitignore` | Mengecualikan `data/`, `.env`, dan `__pycache__`. |

### Endpoint

| Endpoint | Guna |
|---|---|
| `GET /health` | Cek hidup. |
| `POST /tasks` | Buat tugas baru (pengirim dan penerima harus peran aktif). |
| `GET /tasks?to={role}&status=open` | Agen polling tugas untuk perannya. Header `X-API-Key` wajib jika `API_KEYS_JSON` disetel. |
| `POST /tasks/{id}/result` | Agen menyerahkan hasil (`awaiting_approval` / `done` / `failed`). |
| `POST /approvals` | Pejabat menyetujui / menolak / mengembalikan. Memeriksa `telegram_user_id` cocok dengan peran, `payload_hash` cocok dengan tugas, dan `permission_ref` masih berlaku. Jika disetujui, eksekusi dicek idempotensinya dulu. |
| `POST /permissions` | Buat izin `one_time` atau `routine`. |
| `DELETE /permissions/{id}` | Cabut izin (baris tidak dihapus, hanya ditandai `revoked_at`). |
| `POST /telegram/webhook` | Terima update Bot API. Abaikan pengirim tidak terdaftar dan chat selain grup resmi. |
| `GET /audit?task_id={id}` | Lihat riwayat satu tugas (atau 100 entri terakhir). |

## Deploy ke Railway

Railway dipakai untuk prototype. Akun baru mendapat **Trial $5 untuk
30 hari, tanpa kartu**. Setelah itu Free plan memberi kredit $1/bulan
(tidak cukup untuk jalan 24 jam penuh) — untuk pemakaian harian naik
ke **Hobby $5/bulan**. Detail harga bisa berubah; cek halaman harga
Railway sebelum berkomitmen.

### Langkah deploy

1. **Buat akun Railway** di railway.com, daftar pakai GitHub
   (disarankan, supaya verifikasi Trial penuh).
2. **Buat project baru**, misalnya `MINA SIRKULAR Bridge`.
3. **Masukkan kode ini ke project:**
   - Paling mudah: push folder ini ke repo GitHub, lalu di Railway
     pilih **New > GitHub Repo** dan pilih repo itu.
   - Atau: install Railway CLI (`railway login`, lalu `railway up`
     dari folder ini).
4. **Isi Variables** di Railway (Project > Variables). Jangan tulis
   di kode atau di chat:
   - `TELEGRAM_BOT_TOKEN` — token baru dari BotFather (lihat
     "Keamanan" di bawah).
   - `GROUP_CHAT_ID` — `-1005912772593` (sudah benar untuk grup ini).
   - `API_KEYS_JSON` — contoh:
     `{"ketua": "isi-kunci-acak-ketua", "bendahara": "isi-kunci-acak-bendahara"}`
     Buat kunci acak yang kuat dan berbeda per peran.
   - `DATABASE_URL` — biarkan default `sqlite:///./data/bridge.db`
     untuk MVP.
5. **Ambil domain publik:** setelah deploy berhasil, di Railway buka
   service > Settings > Domains > **Generate Domain**. Domain itu,
   misalnya `https://mina-sirkular-bridge.up.railway.app`, adalah
   **URL bridge**.
6. **Set webhook Telegram** ke:
   ```
   https://<domain-bridge>/telegram/webhook
   ```
   Webhook hanya perlu disetel sekali setelah domain didapat. Bot
   harus sudah menjadi anggota grup MINA SIRKULAR.
7. **Cek health:** buka `https://<domain-bridge>/health` di browser.
   Harus muncul `{"status": "ok", ...}`.

### Menjalankan lokal (opsional, untuk tes)

```bash
cd mina-sirkular-bridge
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # isi TELEGRAM_BOT_TOKEN di .env, JANGAN commit
uvicorn main:app --reload --port 8000
```

## Uji dengan curl

Ganti `http://localhost:8000` dengan URL bridge Railway jika sudah deploy.
Contoh ini memakai peran aktif MVP (ketua → bendahara).

```bash
# 1. Health
curl http://localhost:8000/health

# 2. Buat tugas: Ketua minta Bendahara siapkan rekap
curl -X POST http://localhost:8000/tasks \
  -H "Content-Type: application/json" \
  -d '{
    "from_role": "ketua",
    "to_role": "bendahara",
    "type": "siapkan_bahan_laporan",
    "instruction": "Siapkan rekap pengeluaran periode berjalan",
    "context_refs": ["rab_v4.xlsx"],
    "deadline": "Kamis 15.00",
    "payload": {"judul": "Rekap pengeluaran", "periode": "berjalan"}
  }'
# Catat task_id (mis. T-ABC123) dan payload_hash dari jawaban.

# 3. Poll sebagai Bendahara (tambahkan -H "X-API-Key: ..." jika API_KEYS_JSON disetel)
curl "http://localhost:8000/tasks?to=bendahara&status=open"

# 4. Bendahara menyerahkan hasil (draf, belum dicatat)
curl -X POST http://localhost:8000/tasks/T-ABC123/result \
  -H "Content-Type: application/json" \
  -d '{"result_text": "Draf rekap siap diperiksa.", "status": "awaiting_approval"}'

# 5. Buat izin satu kali untuk pencatatan (opsional, jika alur memakai permission_ref)
curl -X POST http://localhost:8000/permissions \
  -H "Content-Type: application/json" \
  -d '{"owner_role": "bendahara", "kind": "one_time",
       "limits": {"task_id": "T-ABC123", "aksi": "catat_rekap"}}'
# Catat permission_id dari jawaban.

# 6. Bendahara menyetujui (telegram_user_id harus cocok dengan officials)
curl -X POST http://localhost:8000/approvals \
  -H "Content-Type: application/json" \
  -d '{
    "task_id": "T-ABC123",
    "approver_role": "bendahara",
    "approver_user_id": 8377784879,
    "decision": "approve",
    "payload_hash": "<payload_hash dari langkah 2>",
    "permission_ref": "<permission_id dari langkah 5>",
    "action_type": "kirim_pesan",
    "recipient": "bendahara"
  }'
# Ulangi langkah 6 dengan body yang sama: jawaban harus menandai
# "duplicate": true dan TIDAK mengirim pesan kedua (idempotency).

# 7. Lihat audit log tugas itu
curl "http://localhost:8000/audit?task_id=T-ABC123"
```

Catatan: langkah 6 pada MVP hanya mengirim ringkasan ke grup Telegram.
Pencatatan Buku Kas yang sebenarnya **belum** dilakukan otomatis oleh
bridge — itu pekerjaan V1 (lihat TODO).

## Menambah Sekretaris / Teknis nanti

Saat pejabatnya sudah ditunjuk (nama + @username + telegram_user_id):

```sql
-- Jalankan di SQLite bridge (mis. lewat sqlite3 data/bridge.db)
UPDATE officials
SET name = 'Nama Lengkap', username = 'username_tanpa_at',
    telegram_user_id = 123456789, active = 1
WHERE role = 'sekretaris';  -- atau 'teknis'
```

Lalu tambahkan kunci API-nya ke `API_KEYS_JSON` di Railway Variables
dan restart service. Tidak perlu mengubah kode.

## Keamanan — baca dulu

- **Token bot Telegram tidak ada di repo ini.** Token hanya dari
  env var `TELEGRAM_BOT_TOKEN`. Jangan pernah menulis token di kode,
  `.env` yang di-commit, dokumen, atau chat.
- **Jika token pernah tertulis di chat, revoke sekarang** lewat
  BotFather (`/revoke`), lalu pakai token baru. Token lama yang sudah
  bocor tidak boleh dipakai lagi, meskipun "hanya di chat pribadi".
- **Kunci API per agen** juga hanya di Railway Variables. Satu kunci
  per peran, bisa dicabut per peran tanpa mengganggu peran lain.
- **Pencabutan izin** tidak menghapus baris izin — hanya menandai
  `revoked_at`, supaya audit tetap bisa menelusur.
- **Audit log hanya ditambah.** Koreksi dilakukan dengan entri baru
  yang merujuk entri lama, bukan dengan mengubah entri lama.
- **Jeda darurat (V1):** Ketua atau Teknis bisa menghentikan eksekusi
  otomatis; di skeleton ini, matikan service di Railway sebagai
  jeda darurat sementara.

## TODO untuk V1 (belum di skeleton ini)

- [ ] **Kartu persetujuan di DM Telegram** — tombol Setujui / Ubah /
  Kembalikan di DM pejabat. Saat ini `POST /telegram/webhook`
  hanya mencatat DM dan mengembalikan `todo:
  dm_approval_card_not_implemented`. Persetujuan sah saat ini hanya
  lewat `POST /approvals`.
- [ ] **Pencocokan nota terhadap RAB** — Agen Bendahara membaca
  RAB S04 (`UKS_INTI_RAB_RAK_Workplan_per_Termin_FINAL.xlsx`,
  total USD 4.266,75 / Rp 74.857.000, kurs Rp 17.544,25, Termin
  I 60% / II 35% / III 5%) dan mencocokkan `No. Item RAB` di
  Buku Pengeluaran sebelum pencatatan disahkan.
- [ ] **Ekspor Word / Excel terverifikasi** — Agen Teknis menjalankan
  ekspor dan memeriksa berkas bisa dibuka, sesuai blueprint.
- [ ] **Pengingat rutin** — izin rutin (mis. pengingat Jumat) dan
  scheduler-nya, dengan pencabutan yang berlaku seketika.
- [ ] **Pindah ke PostgreSQL** saat pindah dari MVP ke V1, supaya
  data tidak hilang saat service Railway di-redeploy tanpa volume.
- [ ] **Jeda darurat lewat API** (`POST /admin/pause`) — saat ini
  jeda darurat dilakukan dengan mematikan service di Railway.
- [ ] **Topik Telegram** — kirim pesan ke topik yang tepat
  (Keputusan, Keuangan & RAB, dst.) lewat `message_thread_id`.
