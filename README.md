# Print Agent

Print Agent adalah service lokal untuk printer thermal di Windows. Laptop yang tersambung ke printer menjalankan agent ini, lalu aplikasi lain di LAN bisa mengirim job print lewat HTTP.

Ada dua format utama:
- `raw_text` untuk teks RAW ESC/POS
- `raster_png` untuk tiket visual PNG yang mengikuti preview browser

## Ringkas Pakai

1. Install dependency.
2. Salin `.env.example` ke `.env`.
3. Isi nama printer utama.
4. Jalankan agent.
5. Kirim job print ke endpoint `/print`.

## Instalasi

Jalankan dari folder project:

```powershell
python -m pip install -r requirements.txt
```

Pastikan printer sudah terpasang di Windows dan nama printer ditulis persis seperti yang tampil di daftar printer Windows.

## Konfigurasi

Salin file contoh:

```powershell
Copy-Item .env.example .env
```

Isi bagian penting di `.env`:

```dotenv
PRINT_AGENT_PRIMARY_PRINTER=Nama Printer Utama Windows
PRINT_AGENT_SECONDARY_PRINTER=Nama Printer Cadangan Windows
PRINT_AGENT_PRINTER=Nama Printer Utama Windows
PRINT_AGENT_HOST=0.0.0.0
PRINT_AGENT_PORT=5000
PRINT_AGENT_API_KEY=
```

Catatan cepat:
- `PRINT_AGENT_PRIMARY_PRINTER` wajib, ini printer utama.
- `PRINT_AGENT_SECONDARY_PRINTER` opsional untuk failover.
- `PRINT_AGENT_PRINTER` masih dibaca sebagai alias lama.
- `PRINT_AGENT_HOST=0.0.0.0` supaya bisa diakses dari laptop lain di LAN.
- `PRINT_AGENT_API_KEY` boleh dikosongkan kalau tidak perlu auth.
- `PRINT_AGENT_STATE_FILE` menyimpan queue dan state job supaya bisa dipulihkan setelah restart.
- `PRINT_AGENT_LOG` menentukan file log.
- `PRINT_AGENT_VERIFY_AFTER_SUBMIT=0` adalah mode cepat; agent lanjut ke job berikutnya setelah Windows menerima job spooler.
- `PRINT_AGENT_RASTER_SHIFT_X_MM` dan `PRINT_AGENT_RASTER_SIDE_MARGIN_MM` dipakai untuk kalibrasi output raster.

## Menjalankan

### Mode CLI

```powershell
python .\print_agent.py
```

CLI menampilkan status service, queue, job terbaru, dan menu kontrol.

### Mode service langsung

```powershell
python .\print_agent.py --start
```

## URL

- Lokal: `http://localhost:5000`
- Dari laptop lain: `http://IP_AGENT:5000`

## Build EXE

Jalankan:

```powershell
.\build_exe.bat
```

Hasil build:

```text
dist\print-agent.exe
```

Jalankan:

```powershell
.\dist\print-agent.exe
```

Mode service langsung:

```powershell
.\dist\print-agent.exe --start
```

Letakkan `.env` di folder yang sama dengan EXE, atau jalankan EXE dari folder yang sudah berisi `.env`.

## Endpoint Penting

Status:

```bash
curl http://IP_AGENT:5000/status
```

Kirim job RAW text:

```bash
curl -X POST http://IP_AGENT:5000/print \
  -H "Content-Type: application/json" \
  -d "{\"format\":\"raw_text\",\"text\":\"Booth 1\\nOrder #123\\nTerima kasih\",\"copies\":1}"
```

Kirim job visual PNG:

```bash
curl -X POST http://IP_AGENT:5000/print \
  -H "Content-Type: application/json" \
  -d "{\"format\":\"raster_png\",\"image_data_url\":\"data:image/png;base64,...\",\"paper_width_mm\":80,\"copies\":1}"
```

Jika memakai API key:

```bash
curl -X POST http://IP_AGENT:5000/print \
  -H "Content-Type: application/json" \
  -H "X-API-Key: change-me" \
  -d "{\"text\":\"Booth 1\\nOrder #123\\nTerima kasih\",\"copies\":1}"
```

Lihat queue dan riwayat:

```bash
curl http://IP_AGENT:5000/printers
curl http://IP_AGENT:5000/queue
curl http://IP_AGENT:5000/jobs
curl http://IP_AGENT:5000/job/JOB_ID
```

Simpan konfigurasi printer:

```bash
curl -X POST http://IP_AGENT:5000/config/printers \
  -H "Content-Type: application/json" \
  -d "{\"primary_printer\":\"POS-80 FRONT\",\"secondary_printer\":\"POS-80 BACKUP\"}"
```

Lihat atau simpan runtime:

```bash
curl http://IP_AGENT:5000/config/runtime

curl -X POST http://IP_AGENT:5000/config/runtime \
  -H "Content-Type: application/json" \
  -d "{\"host\":\"0.0.0.0\",\"port\":5000,\"api_key\":\"change-me\"}"
```

## Firewall

Izinkan inbound TCP ke port agent, biasanya `5000`. Pastikan laptop agent dan client berada di LAN yang sama dan terpercaya.

## Catatan Operasional

- Job `queued` disimpan ke file state lokal dan dipulihkan saat agent restart.
- Kalau proses mati saat job sedang `printing`, job itu akan dianggap pending lagi saat start berikutnya.
- History job lama dipangkas sesuai `PRINT_AGENT_MAX_JOB_HISTORY`.
- Output `raster_png` dipakai agar hasil cetak mengikuti preview visual, bukan layout teks monospace lama.
- Kalau hasil raster agak geser, ubah `PRINT_AGENT_RASTER_SHIFT_X_MM` atau `PRINT_AGENT_RASTER_SIDE_MARGIN_MM` lalu restart agent.
- Failover ke printer cadangan aktif kalau primary error, dan bisa juga aktif saat hasil print jadi `uncertain` bila verifikasi diaktifkan.
