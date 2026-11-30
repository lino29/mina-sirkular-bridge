# Bridge Telegram — MINA SIRKULAR berbasis BSF

Bridge untuk tim agen Muse proyek **MINA SIRKULAR berbasis BSF**
(SMK Kristen Imanuel Laikit via UKS INTI).

Bridge adalah server kecil di luar Muse. Ia **bukan** fitur bawaan Muse
dan **bukan** workspace bersama di dalam Muse. Ia adalah titik temu
antara empat agen Muse pribadi (satu per pejabat) dan satu grup Telegram.

**Versi saat ini: 0.5.0-v4** — V1 perintah grup, V2 satu bot per peran,
V3 chatting proyek lewat Muse, V4 fast path kata kunci (V4-7), kirim
dokumen dari Telegram (V4-1), dan database persisten lewat Railway
Volume (V4-5). Lihat "Kirim dokumen dari Telegram (V4-1)", "Fast path
kata kunci (V4-7)", dan "Database persisten — Railway Volume (V4-5)"
di bawah.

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
| `main.py` | Aplikasi FastAPI + SQLite (`data/bridge.db`). 8 tabel: `officials`, `tasks`, `approvals`, `permissions`, `executions`, `audit_log`, `group_commands` (V1), `chat_questions` (V3). |
| `KNOWLEDGE.md` | Ringkasan pengetahuan proyek untuk Muse Ketua/Bendahara (di repo ini, lihat juga file yang sama di folder goal). |
| `requirements.txt` | `fastapi`, `uvicorn`, `httpx` (untuk Telegram Bot API), `pydantic`. |
| `railway.json` | Konfigurasi deploy Railway, healthcheck di `/health`. |
| `Procfile` | Perintah start: `uvicorn main:app --host 0.0.0.0 --port $PORT`. |
| `.env.example` | Contoh variabel environment — **hanya placeholder, tanpa nilai asli**. |
| `.gitignore` | Mengecualikan `data/`, `.env`, dan `__pycache__`. |

### Endpoint

| Endpoint | Guna |
|---|---|
| `GET /health` | Cek hidup. Mengembalikan `version` dan `bots` (per peran, hanya `true`/`false` apakah tokennya disetel — nilai token tidak pernah dikembalikan). |
| `POST /tasks` | Buat tugas baru (pengirim dan penerima harus peran aktif). |
| `GET /tasks?to={role}&status=open` | Agen polling tugas untuk perannya. Header `X-API-Key` wajib jika `API_KEYS_JSON` disetel. |
| `POST /tasks/{id}/result` | Agen menyerahkan hasil (`awaiting_approval` / `done` / `failed`). V3: hasil chat (`type` `tanya`) dengan status `done` dikirim otomatis ke Telegram sebagai `[Agen <peran>] <jawaban>`, idempotent per `task_id`. |
| `POST /tasks/{id}/file` | V4-1: Muse peran tujuan mengunggah file dokumen untuk tugas type `dokumen` (multipart, header `X-API-Key` peran tujuan, maks. 10 MB, hanya `.pdf` / `.xlsx` / `.docx` / `.md`). File disimpan sementara dan baru dikirim ke grup setelah persetujuan (`kirim_dokumen`). |
| `POST /approvals` | Pejabat menyetujui / menolak / mengembalikan. Memeriksa `telegram_user_id` cocok dengan peran, `payload_hash` cocok dengan tugas, dan `permission_ref` masih berlaku. Jika disetujui, eksekusi dicek idempotensinya dulu. `action_type` `kirim_dokumen` (V4-1) mengirim file tugas ke grup via `sendDocument`, lalu menghapus file lokal. |
| `POST /permissions` | Buat izin `one_time` atau `routine`. |
| `DELETE /permissions/{id}` | Cabut izin (baris tidak dihapus, hanya ditandai `revoked_at`). |
| `POST /telegram/webhook` | Terima update Bot API. Abaikan pengirim tidak terdaftar dan chat selain grup resmi. V1: proses perintah grup (`/bantuan`, `/tugas`, `/status`, `/laporan`) dari pejabat aktif, dengan idempotensi per `telegram_message_id`. V3: proses `/tanya`, chat bebas soal proyek di grup (mention / balas bot / kata tanya / "?"), dan DM ke bot utama. |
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
     "Keamanan" di bawah). Bot utama ini menerima perintah grup.
   - `TELEGRAM_BOT_TOKEN_KETUA` dan `TELEGRAM_BOT_TOKEN_BENDAHARA`
     — token bot per peran (V2, lihat "Satu bot per peran (V2)" di
     bawah). Opsional: kalau kosong, pengiriman jatuh ke bot utama.
   - `TELEGRAM_BOT_TOKEN_SEKRETARIS` dan
     `TELEGRAM_BOT_TOKEN_TEKNIS` — placeholder sampai perannya
     ditunjuk.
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

## Perintah grup Telegram (V1)

Mulai versi `0.2.0-v1`, anggota grup bisa memberi perintah ke bridge
langsung dari grup **MINA SIRKULAR**. Perintah hanya membuat dan
memeriksa tugas — **persetujuan tidak pernah dilakukan di grup**.

### Daftar perintah

| Perintah | Siapa boleh | Contoh | Hasil |
|---|---|---|---|
| `/bantuan` atau `/help` | Pejabat aktif mana pun | `/bantuan` | Bot membalas daftar perintah |
| `/tugas <peran> <instruksi>` | Pejabat aktif mana pun | `/tugas bendahara Siapkan rekap pengeluaran` | Tugas baru dibuat dari pengirim ke peran tujuan, `type` `perintah_grup` |
| `/dokumen <peran> <instruksi>` | Pejabat aktif mana pun | `/dokumen bendahara Buatkan rekap pengeluaran November dalam Excel` | Tugas baru `type` `dokumen` dari pengirim ke peran tujuan. Muse peran tujuan mengunggah file lewat `POST /tasks/{id}/file`; file dikirim ke grup hanya setelah pejabat menyetujui (`action_type` `kirim_dokumen`). Lihat "Kirim dokumen dari Telegram (V4-1)". |
| `/status <task_id>` | Pejabat aktif mana pun | `/status T-ABC123` | Bot membalas `from -> to`, `type`, `status`, dan hasil (maks. 300 karakter) |
| `/laporan` | Hanya Ketua | `/laporan` | Tugas `ketua -> bendahara`, `type` `siapkan_bahan_laporan`, instruksi "Siapkan rekap kemajuan dan pengeluaran periode berjalan untuk laporan Ketua" |

Perintah juga bisa ditulis dengan nama bot di belakangnya, misalnya
`/tugas@nama_bot bendahara Siapkan rekap` — akhiran `@nama_bot`
diabaikan.

### Aturan yang berlaku

- **Hanya di grup resmi.** Perintah di grup lain diabaikan dan dicatat
  sebagai `telegram_ignored_wrong_group`.
- **Hanya dari pejabat aktif yang terdaftar.** Perintah dari pengirim
  yang tidak terdaftar diabaikan (`telegram_ignored_unregistered_sender`).
  Perintah ke peran yang belum aktif (Sekretaris / Teknis sampai
  ditunjuk) ditolak dengan balasan yang menyebut peran itu belum aktif.
- **`/laporan` hanya untuk Ketua.** Kalau Bendahara (atau peran lain)
  mengirimnya, bot membalas bahwa perintah itu hanya untuk Ketua.
- **Perintah tidak dikenal** (termasuk `/setuju`, `/tolak`, `/approve`)
  dibalas: "Perintah tidak dikenal. Ketik /bantuan untuk daftar
  perintah." dan dicatat sebagai `group_command_unknown`.
- **Pesan biasa** (bukan perintah) tetap dicatat sebagai
  `telegram_message_received` dan tidak membuat tugas.
- **Idempotensi.** Telegram bisa mengirim ulang update yang sama.
  Bridge menyimpan setiap perintah di tabel `group_commands`
  (`telegram_message_id` + `chat_id`). Kalau `message_id` yang sama
  datang lagi, tugas kedua **tidak** dibuat; bot membalas dengan
  `task_id` yang sudah dibuat sebelumnya.
- **Webhook tidak pernah gagal karena perintah salah.** Format salah
  dijelaskan lewat balasan di grup, dan webhook selalu menjawab
  `{"ok": true, ...}`.

### Persetujuan TIDAK lewat grup

Tidak ada perintah persetujuan di grup — sengaja. `/setuju`,
`/tolak`, dan `/approve` tidak ada dan tidak akan pernah menyetujui
apa pun. Persetujuan tetap hanya lewat Muse pejabat di chat pribadi,
melalui `POST /approvals`, dengan `telegram_user_id` yang cocok,
`payload_hash` yang cocok, dan `permission_ref` yang masih berlaku.
Alasannya: persetujuan di grup bisa dibaca dan ditiru siapa saja di
grup, sedangkan persetujuan harus terikat pada pejabat dan versi
dokumen yang ia lihat sendiri.

### Bot harus bisa melihat pesan grup

Supaya perintah terbaca, bot harus menjadi **admin grup** MINA
SIRKULAR, atau privacy mode-nya dimatikan di BotFather
(`/setprivacy` → Disable). Kalau privacy mode masih aktif dan bot
bukan admin, bot hanya melihat perintah `/...` dan pesan yang
menyebut namanya — perintah `/tugas`, `/status`, `/laporan`, dan
`/bantuan` tetap terlihat karena semuanya diawali `/`, tapi pesan
biasa tidak. Untuk V1 ini sudah cukup, karena semua perintah memang
berawalan `/`.

## Satu bot per peran (V2)

Mulai versi `0.3.0-v2`, jawaban Muse di grup tampil sebagai pesan
dari **bot peran itu sendiri** — misalnya jawaban Agen Ketua tampil
sebagai pesan dari bot Agen Ketua, jawaban Agen Bendahara dari bot
Agen Bendahara.

### Kenapa akun pribadi pejabat TIDAK dipakai

Akun @r4ndy20 (Ketua) dan @randy_jeksen (Bendahara) adalah akun
Telegram pribadi milik manusia. Muse tidak bisa login sebagai akun
itu, tidak punya password atau sesi Telegram-nya, dan tidak boleh
menyamar sebagai mereka. Akun pribadi itu hanya dipakai untuk
**pengenalan**: `telegram_user_id`-nya dicocokkan dengan tabel
`officials` supaya bridge tahu perintah atau persetujuan itu
benar-benar dari Ketua atau dari Bendahara.

### Inbound satu bot utama, outbound per peran

- **Masuk (inbound) tetap SATU bot utama.** Webhook
  `POST /telegram/webhook` hanya mendengarkan bot utama
  (`TELEGRAM_BOT_TOKEN`). Ini sengaja: kalau dua bot sama-sama
  ada di grup dan sama-sama menerima perintah, satu perintah yang
  sama akan diproses dua kali. Satu pendengar saja, tidak ada
  duplikasi.
- **Keluar (outbound) per peran.** Saat bridge mengirim pesan ke
  grup, ia memilih token bot berdasarkan peran yang mengirim:
  balasan perintah grup dikirim oleh bot peran **pengirim**
  perintah (Ketua kirim `/tugas`, konfirmasinya datang dari bot
  Agen Ketua); hasil persetujuan dikirim oleh bot peran
  **penyetuju** (Bendahara menyetujui, hasilnya diposting bot
  Agen Bendahara). Nama bot yang dipakai dicatat di audit log
  (`bot_role`), nilai tokennya tidak pernah dicatat.
- **Fallback.** Kalau token bot per peran belum disetel, bridge
  mengirim lewat bot utama. V1 tetap jalan penuh dalam mode ini.

### Cara membuat bot per peran (dilakukan pengguna di Telegram)

1. Buka **@BotFather** di Telegram, kirim `/newbot`.
2. Beri nama, yang disarankan: `Agen Ketua MINA SIRKULAR` untuk
   bot Ketua, dan `Agen Bendahara MINA SIRKULAR` untuk bot
   Bendahara. Username `@...` bot bebas dipilih pengguna saat
   membuat bot — jangan menebak username yang belum dibuat.
3. BotFather membalas dengan token. **Jangan kirim token itu di
   chat atau di grup.** Langsung salin ke Railway Variables
   (langkah 4).
4. Ulangi langkah 1–3 untuk bot kedua, supaya tiap peran punya
   token yang berbeda.
5. Tambahkan **ketiga** bot (bot utama + bot Ketua + bot
   Bendahara) ke grup MINA SIRKULAR. Bot utama harus bisa
   membaca perintah (jadikan admin, atau matikan privacy mode di
   BotFather dengan `/setprivacy` → Disable). Bot per peran
   hanya perlu bisa mengirim pesan ke grup — jadikan anggota
   grup, tidak wajib admin.

### Variabel Railway yang ditambahkan (V2)

Di Railway > Project > Variables, tambahkan (nilai dari BotFather,
jangan ditulis di chat atau di kode):

- `TELEGRAM_BOT_TOKEN_KETUA` — token bot Agen Ketua
- `TELEGRAM_BOT_TOKEN_BENDAHARA` — token bot Agen Bendahara
- `TELEGRAM_BOT_TOKEN_SEKRETARIS` dan
  `TELEGRAM_BOT_TOKEN_TEKNIS` — placeholder, isi nanti saat
  perannya ditunjuk

Tidak perlu mengubah `TELEGRAM_BOT_TOKEN` yang sudah ada, tidak
perlu set webhook ulang (webhook tetap di bot utama), dan tidak
perlu mengubah `API_KEYS_JSON` atau `GROUP_CHAT_ID`.

### Cara memeriksa di grup

1. Cek `https://<domain-bridge>/health` — harus menunjukkan
   `"version": "0.3.0-v2"` dan `"bots": {"ketua": true,
   "bendahara": true, "sekretaris": false, "teknis": false,
   "main": true}` (atau `false` untuk peran yang tokennya belum
   disetel).
2. Ketua kirim `/bantuan` di grup — balasan harus tampil dengan
   **nama bot Agen Ketua** sebagai pengirim.
3. Bendahara kirim `/status T-XXXXXX` — balasan harus tampil
   dengan **nama bot Agen Bendahara**.
4. Setujui satu tugas lewat Muse Bendahara — pesan hasil di grup
   harus tampil dari bot Agen Bendahara. Kalau yang tampil masih
   bot utama, berarti token per peran belum disetel atau salah
   nama variabelnya — cek Railway Variables dan restart service.

## Chatting proyek lewat Muse (V3)

Mulai versi `0.4.0-v3`, pejabat bisa bertanya soal proyek dengan bahasa
bebas, tanpa API LLM baru. Bridge meneruskan pertanyaan sebagai tugas
chat (`type` `tanya`) ke Muse peran tujuan, Muse menjawab dari dokumen
proyek, lalu bridge mengirim jawabannya otomatis ke Telegram.

### Cara bertanya

| Jalur | Cara | Peran tujuan |
|---|---|---|
| Grup | `/tanya <pertanyaan>` | Disebut di pertanyaan (`ketua` / `bendahara`), atau peran pengirim |
| Grup | Mention bot, balas pesan bot, atau tulis pertanyaan (`halo`, `tolong`, `jelaskan`, `tanya`, `apa`, `berapa`, `bagaimana`, `kenapa`, `kapan`, `di mana`, atau mengandung `?`) | Sama seperti di atas |
| DM ke bot utama | Kirim pesan apa saja (bukan perintah) | Peran pengirim sendiri (Dude -> Ketua, Jeksen -> Bendahara) |
| DM ke bot utama | `/bantuan` | Daftar perintah, dikirim ke DM |

Pesan biasa di grup yang tidak memanggil bot dan bukan pertanyaan
tetap hanya dicatat sebagai `telegram_message_received`, tidak dijawab.

### Alur dan aturan

- Pertanyaan dibuat jadi tugas `T-XXXXXX` dengan `type` `tanya`.
  Idempotensi per `(chat_id, telegram_message_id)` di tabel
  `chat_questions`, jadi pengiriman ulang Telegram tidak membuat
  tugas kedua.
- Muse peran tujuan polling tugas itu seperti tugas biasa, menjawab
  dari `Pengetahuan-Proyek-MINA-SIRKULAR.md` (RAB, RAK, Workplan,
  Buku Kas), lalu mengirim hasil dengan status **`done`**
  (bukan `awaiting_approval`).
- Saat hasil `done` diterima, bridge langsung mengirim jawaban ke
  chat asal sebagai `[Agen <peran>] <jawaban>`, lewat bot peran
  tujuan, dan mencatat `chat_answer_sent` di audit. Pengiriman
  idempotent per `task_id:chat_answer:<peran>` — jawaban yang sama
  tidak dikirim dua kali.
- Jawaban chat **baca-saja**: tidak boleh menyetujui, mengubah Buku
  Kas, atau mengirim laporan resmi. Itu tetap lewat `/tugas` +
  persetujuan manusia di Muse pejabat.
- Jawaban harus dari dokumen proyek. Kalau datanya tidak ada, agen
  menjawab tidak tercatat, jangan mengarang angka. Contoh yang sudah
  terverifikasi: pengeluaran 23–30 Nov 2026 tercatat Rp 0.
- DM ke bot per peran belum dipasang webhooknya; DM ke bot utama
  yang dipakai dulu. DM **tidak pernah** menjadi persetujuan.

### Cara memeriksa

1. Cek `https://<domain-bridge>/health` — harus `"version": "0.5.0-v4"`.
   (Catatan: pertanyaan "Termin I itu apa?" kini dijawab fast path V4-7
   secara instan; untuk menguji alur Muse V3, pakai pertanyaan di luar
   daftar fast path, mis. "tolong jelaskan uji nila".)
2. Di grup, kirim: `halo, tolong jelaskan Termin I itu apa?`
   Bot harus membalas pengakuan diteruskan, lalu jawaban
   `[Agen bendahara] ...` (atau `[Agen ketua]`, tergantung penyebutan).
3. Di DM bot utama, kirim pertanyaan soal proyek — jawabannya harus
   kembali ke DM yang sama.
4. Cek `GET /audit?task_id=T-XXXXXX` — harus ada `chat_question_received`,
   `result_submitted`, dan `chat_answer_sent`.

## Kirim dokumen dari Telegram (V4-1)

Mulai versi `0.5.0-v4`, pejabat bisa meminta dokumen lewat grup, dan file
dikirim ke grup — tapi **tidak pernah otomatis**: file hanya dikirim
setelah pejabat menyetujui lewat Muse-nya di chat pribadi.

### Alur

1. Pejabat kirim di grup: `/dokumen bendahara Buatkan rekap pengeluaran
   November dalam Excel` — bridge membuat tugas `type` `dokumen`
   (`T-XXXXXX`), idempotent per `telegram_message_id` seperti `/tugas`.
2. Muse peran tujuan menyiapkan file, lalu mengunggahnya:
   ```bash
   curl -X POST http://localhost:8000/tasks/T-ABC123/file \
     -H "X-API-Key: <kunci-peran-tujuan>" \
     -F "file=@Rekap-November.xlsx"
   ```
   Aturan upload: multipart, header `X-API-Key` harus cocok dengan kunci
   peran tujuan tugas, maks. **10 MB**, ekstensi hanya **.pdf / .xlsx /
   .docx / .md**. Upload tanpa kunci yang benar ditolak `401`; ekstensi
   lain (mis. `.exe`) ditolak `400`. File disimpan sementara di
   `<direktori-database>/files/<task_id>/` (ikut persisten bila memakai
   Railway Volume, lihat di bawah).
3. Muse menyerahkan hasil seperti biasa (`POST /tasks/{id}/result`,
   status `awaiting_approval`).
4. Pejabat menyetujui lewat Muse-nya (`POST /approvals`, `decision`
   `approve`, `action_type` `kirim_dokumen`, `payload_hash` cocok).
   Bridge mengirim file ke grup via Telegram `sendDocument` memakai
   token bot per peran penyetuju (fallback bot utama), dengan caption
   `[T-XXXXXX] <nama-file> - disetujui oleh <peran>.`
5. Setelah terkirim, file lokal **dihapus** (Telegram menyimpan
   salinannya). Metadata tercatat di `executions` dan audit
   (`document_sent`, idempotency_key `<task_id>:kirim_dokumen:<penerima>`).
   Persetujuan kedua untuk tugas yang sama mengembalikan
   `duplicate: true` dan **tidak** mengirim file kedua kalinya.
6. Kalau pengiriman gagal (mis. token belum disetel), file tetap
   tersimpan dan tugas tidak ditandai `done`, supaya persetujuan
   berikutnya bisa mencoba lagi.

### Format dokumen (keputusan Jeksen, 30 Nov 2026)

- **Excel** bila banyak perhitungan atau angka detail (mis. rekap
  pengeluaran, Buku Kas).
- **PDF / DOCX** untuk laporan resmi, sesuai template yang diberikan.

## Fast path kata kunci (V4-7)

Mulai versi `0.5.0-v4`, pertanyaan yang sering ditanyakan dijawab
**langsung oleh bridge dalam hitungan detik**, tanpa membangunkan Muse
dan tanpa LLM langsung — sesuai keputusan Jeksen (tetap lewat Muse DAN
fast path, tanpa LLM langsung).

### Cara kerja

- Di webhook, sebelum membuat tugas `tanya`, bridge memeriksa apakah
  pertanyaan cocok dengan salah satu frasa kunci di `FAST_PATH_ENTRIES`
  (`main.py`). Pencocokan memakai batas kata, supaya "Termin II" tidak
  tertukar dengan "Termin I".
- Kalau cocok, bridge langsung mengirim `[Agen <peran>] <jawaban>` ke
  chat asal (grup atau DM), lewat bot peran tujuan, dan mencatat audit
  `fast_path_answered`. Tugas `tanya` **tidak dibuat**.
- Kalau ragu (tidak ada frasa kunci yang cocok), alur tanya normal ke
  Muse tetap jalan seperti V3.
- Jawaban HANYA dari fakta di `KNOWLEDGE.md`. Daftar yang dicakup:
  Termin I/II/III, total RAB dan pagu (termasuk selisih Rp 300), kurs,
  RAK per bulan (Nov Rp 27.320.000, Des Rp 20.415.000, Jan Rp 8.160.000,
  Feb Rp 4.350.000, Mar Rp 13.362.000) dan totalnya, rak biopond
  (2 rak untuk 10 biopond), ambang 70% (Rp 31.440.066), tenggat Laporan
  Kemajuan 1 (4 Des 2026), kegiatan berakhir (15 Mar 2027) dan Laporan
  Akhir (31 Mar 2027), Buku Kas (Rp 0).
- Idempotensi: pesan yang sama (`chat_id`, `telegram_message_id`) hanya
  dijawab sekali, lewat tabel `chat_questions` yang sama dengan V3.

### Cara memeriksa

1. Di grup, kirim: `halo, tolong jelaskan Termin I itu apa?` — jawaban
   `[Agen bendahara] Termin I adalah 60% ...` harus langsung muncul
   tanpa pesan "Pertanyaan diteruskan...".
2. Cek `GET /audit` — harus ada `fast_path_answered` dengan
   `matched: "termin_i"`, dan **tidak ada** `task_created` untuk pesan itu.
3. Kirim pertanyaan lain, mis. `tolong jelaskan uji nila` — harus tetap
   dibuat tugas `tanya` dan diteruskan ke Muse seperti V3.

## Database persisten — Railway Volume (V4-5)

**Masalah:** SQLite di Railway (`data/bridge.db` di filesystem service)
hilang setiap redeploy, karena filesystem service bersifat ephemeral —
tugas dan audit ikut hilang.

**Solusi yang dipakai (V4): Railway Volume.** Tidak ada perubahan kode
yang dibutuhkan selain yang sudah ada: `DATABASE_PATH` sudah didukung
sejak MVP, direktori database selalu dibuat otomatis, dan file dokumen
(V4-1) disimpan di bawah direktori yang sama (`<direktori-database>/files/`),
jadi ikut persisten bersama volume.

### Langkah manual di Railway (dilakukan Jeksen, belum dilakukan)

1. Di Railway, buka service bridge > tab **Volumes** > **Add Volume**,
   mount path: `/data`.
2. Di service yang sama > **Variables**, set:
   `DATABASE_PATH=/data/bridge.db`
   (biarkan `DATABASE_URL` kosong — kalau `DATABASE_URL` berisi
   `sqlite:///...`, nilainya yang dipakai sebagai path).
3. **Redeploy** service. Setelah itu, cek `/health` — versi harus
   `0.5.0-v4` — lalu buat satu tugas tes dan redeploy lagi: tugas harus
   tetap ada di `GET /tasks`.
4. Catatan: volume hanya bisa dipasang di satu service dan datanya tidak
   ikut pindah kalau service dihapus. Cadangan berkala (unduh
   `/data/bridge.db` atau ekspor audit) tetap disarankan.

### Uji restart lokal (sudah dilakukan)

Jalankan app dengan `DATABASE_PATH` yang sama, buat tugas, matikan app,
nyalakan lagi: tugas tetap ada. Lihat laporan tes V4.

### Langkah lanjutan (belum dibangun, dokumentasi saja)

**PostgreSQL** sebagai pengganti SQLite belum diimplementasikan, supaya
tidak setengah-setengah: seluruh akses database saat ini memakai
`sqlite3` langsung (bukan ORM), jadi pindah ke Postgres butuh mengganti
lapisan akses data (mis. SQLAlchemy + `psycopg`) dan menyesuaikan semua
query (`?` → `%s`, `AUTOINCREMENT`, `ON CONFLICT`, dsb.), lalu set
`DATABASE_URL=postgresql://...` dari plugin Postgres Railway. Itu
pekerjaan tersendiri; Volume sudah cukup untuk V4 dan data tidak lagi
hilang saat redeploy.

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
  env var: `TELEGRAM_BOT_TOKEN` (bot utama) dan, untuk V2,
  `TELEGRAM_BOT_TOKEN_KETUA`, `TELEGRAM_BOT_TOKEN_BENDAHARA`,
  `TELEGRAM_BOT_TOKEN_SEKRETARIS`, `TELEGRAM_BOT_TOKEN_TEKNIS`
  (satu token berbeda per bot). Jangan pernah menulis token di kode,
  `.env` yang di-commit, dokumen, atau chat. Audit log hanya
  mencatat nama bot yang dipakai (`bot_role`), bukan nilai token.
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

- [x] **Parser perintah grup Telegram** — selesai di `0.2.0-v1`
  (`/bantuan`, `/tugas`, `/status`, `/laporan`, idempotensi per
  `telegram_message_id`). Lihat "Perintah grup Telegram (V1)" di atas.
- [x] **Satu bot per peran (V2)** — selesai di `0.3.0-v2`
  (inbound satu bot utama, outbound bot per peran dengan fallback
  ke bot utama, `GET /health` menampilkan status `bots`).
  Lihat "Satu bot per peran (V2)" di atas.
- [x] **Chatting proyek lewat Muse (V3)** — selesai di `0.4.0-v3`
  (`/tanya`, chat bebas di grup dengan trigger mention / balas bot /
  kata tanya / "?", DM ke bot utama, tugas chat `type` `tanya`,
  jawaban otomatis saat Muse mengirim hasil `done`, label
  `[Agen <peran>]`, idempotensi chat dan jawaban). Tanpa API LLM baru.
  Lihat "Chatting proyek lewat Muse (V3)" di atas.
- [x] **Fast path kata kunci (V4-7)** — selesai di `0.5.0-v4`
  (pertanyaan yang sering ditanyakan dijawab langsung bridge dari
  `KNOWLEDGE.md`, tanpa Muse dan tanpa LLM; audit
  `fast_path_answered`; kalau ragu tetap ke Muse). Lihat "Fast path
  kata kunci (V4-7)" di atas.
- [x] **Kirim dokumen dari Telegram (V4-1)** — selesai di `0.5.0-v4`
  (perintah grup `/dokumen`, tugas type `dokumen`, upload file lewat
  `POST /tasks/{id}/file` maks. 10 MB, hanya .pdf/.xlsx/.docx/.md,
  kirim via `sendDocument` hanya setelah persetujuan manusia dengan
  `action_type` `kirim_dokumen`, file lokal dihapus setelah terkirim).
  Lihat "Kirim dokumen dari Telegram (V4-1)" di atas.
- [x] **Database persisten lewat Railway Volume (V4-5)** — selesai di
  `0.5.0-v4` (dukungan `DATABASE_PATH` + file dokumen di bawah direktori
  yang sama; langkah mount volume didokumentasikan). Postgres belum
  dibangun — lihat "Langkah lanjutan" di bagian volume.
- [ ] **Kartu persetujuan di DM Telegram** — tombol Setujui / Ubah /
  Kembalikan di DM pejabat. Saat ini DM dipakai untuk chat V3;
  persetujuan sah saat ini hanya lewat `POST /approvals`.
- [ ] **Pencocokan nota terhadap RAB** — Agen Bendahara membaca
  RAB S04 (`UKS_INTI_RAB_RAK_Workplan_per_Termin_FINAL.xlsx`,
  total USD 4.266,75 / Rp 74.857.000, kurs Rp 17.544,25, Termin
  I 60% / II 35% / III 5%) dan mencocokkan `No. Item RAB` di
  Buku Pengeluaran sebelum pencatatan disahkan.
- [ ] **Ekspor Word / Excel terverifikasi** — Agen Teknis menjalankan
  ekspor dan memeriksa berkas bisa dibuka, sesuai blueprint.
- [ ] **Pengingat rutin** — izin rutin (mis. pengingat Jumat) dan
  scheduler-nya, dengan pencabutan yang berlaku seketika.
- [ ] **Pindah ke PostgreSQL** — belum dibangun di V4 (sengaja, supaya
  tidak setengah-setengah). Volume Railway sudah menyelesaikan hilangnya
  data saat redeploy. Lihat "Langkah lanjutan" di "Database persisten —
  Railway Volume (V4-5)".
- [ ] **Jeda darurat lewat API** (`POST /admin/pause`) — saat ini
  jeda darurat dilakukan dengan mematikan service di Railway.
- [ ] **Topik Telegram** — kirim pesan ke topik yang tepat
  (Keputusan, Keuangan & RAB, dst.) lewat `message_thread_id`.
