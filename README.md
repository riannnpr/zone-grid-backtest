# zone-grid-backtest

Backtest a **zone-based accumulation grid** on historical prices and compare it with a standard grid and simple buy & hold.
*Uji grid akumulasi per zona di data harga historis — bandingkan dengan grid biasa dan beli langsung.*

> **Hanya untuk dilihat.** Dilarang menyalin atau memakai kode ini tanpa izin tertulis. Lihat [LICENSE](LICENSE).
> *View only: no copying or use without written permission.*

Built for spot grid bots on **Hyperliquid**, but works with any price data (CSV).

![Contoh hasil: HYPE 26 Jun – 23 Des 2026, modal $1000](grafik.png)

Contoh di atas: HYPE/USDC, candle 1 jam, 26 Jun – 23 Des 2026, modal $1.000, tanpa setoran.

| Strategi | HYPE | Nilai akhir | Hasil | Rugi terdalam |
|---|---|---|---|---|
| zona 50/75/100 | 15,68 | $1.042,82 | +4,3% | -$193,42 |
| zona 30/60/100 | 15,82 | $1.049,94 | +5,0% | -$185,21 |
| grid standar (jual 100%) | 14,39 | $958,39 | -4,2% | -$209,59 |
| beli langsung (hold) | 15,61 | $1.035,64 | +3,6% | -$202,00 |

Grid zona di periode ini hanya sedikit di atas beli langsung, karena modalnya sudah hampir habis menjadi koin
dalam sekitar 10 hari pertama. Periode, range, atau setoran yang berbeda bisa memberi urutan yang berbeda.

---

## Idenya

Grid biasa menjual **semua** koin di setiap take profit, jadi keuntungannya berupa USDC.
Grid **akumulasi per zona** hanya menjual sebagian, dan porsinya bergantung pada harga:

| Zona harga | Jual saat TP | Sisanya |
|---|---|---|
| murah (mis. 49–65) | 50% dari modal level | disimpan sebagai koin |
| tengah (65.5–75) | 75% | disimpan sebagai koin |
| mahal (75.5–89) | 100% | modal kembali penuh, profit jadi koin |

Makin murah harganya, makin banyak koin yang ditahan. Alat ini menjawab pertanyaan:
**pengaturan zona mana yang paling banyak mengumpulkan koin, dan berapa risikonya?**

## Yang dibandingkan

Dengan modal dan jadwal setoran yang **sama**:

1. setiap config yang kamu berikan (`--config`, boleh beberapa)
2. **grid standar**: config pertama, tapi semua zona jual 100% (dilewati kalau config itu sudah `profit_in: usdc`)
3. **beli langsung (hold)**: setiap USDC yang masuk langsung dibelikan koin

Hasilnya:

| Kolom | Arti |
|---|---|
| Koin / USDC | posisi di akhir periode (USDC termasuk yang sedang dipesan buy) |
| Harga rata2 | biaya efektif per koin = (modal masuk − USDC tersisa) ÷ koin. Tanda `-` berarti tidak ada koin, atau modal sudah kembali semua |
| Nilai akhir, Hasil | nilai portofolio di harga terakhir, dan % terhadap modal masuk |
| Rugi terdalam | selisih terburuk nilai portofolio vs modal yang sudah masuk, dihitung sampai titik terendah candle |
| Buy, Siklus | jumlah buy terisi dan TP terisi |

File `results/grafik.png` menampilkan nilai portofolio, jumlah koin terkumpul, dan harga,
`results/ringkasan.csv` berisi tabel di atas, dan `results/kurva_nilai.csv` berisi nilai per candle.

## Pasang & jalankan (Windows)

1. Install Python 3.10+ dari python.org (centang *Add python.exe to PATH*)
2. Double-click `install.bat`
3. Double-click `contoh.bat` → membandingkan zona 50/75/100 vs 30/60/100 di HYPE 180 hari terakhir

Atau lewat terminal:

```
python backtest.py --config configs/hype_zona.yaml --config configs/hype_zona_30_60_100.yaml --days 180
python backtest.py --config configs/hype_zona.yaml --interval 4h --days 365 --deposit 200 --deposit-every 7
python backtest.py --config configs/pump_usdc.yaml --days 90
python backtest.py --config configs/hype_zona.yaml --csv harga_saya.csv
```

| Opsi | Keterangan |
|---|---|
| `--config` | file config (format sama dengan `pairs/*.yaml` SpotGrid), boleh berkali-kali |
| `--coin` | pair Hyperliquid, mis. `HYPE/USDC` (default: `pair` di config pertama) |
| `--interval` | `1h` (default), `4h`, `1d`, dan lain-lain |
| `--days` | periode ke belakang (default 180) |
| `--cash` | modal awal (default: `budget_usdc` config pertama) |
| `--deposit`, `--deposit-every` | setoran rutin, mis. `--deposit 200 --deposit-every 7` |
| `--csv` | pakai data sendiri (kolom `time, open, high, low, close`, ekspor TradingView juga bisa) |
| `--sz-decimals` | desimal ukuran order, untuk dipakai bersama `--csv` (default 2, seperti HYPE) |
| `--out` | folder hasil (default `results`) |
| `--no-baseline` | tanpa grid standar & beli langsung |

Data diambil dari API publik Hyperliquid (tanpa API key). Hyperliquid hanya menyimpan **5000 candle terakhir**
per interval: `1h` ≈ 208 hari, `4h` ≈ 2,3 tahun, `1d` = sejak listing.
Data yang diambil disimpan di `data/` sebagai CSV.

## Format config

```yaml
name: zona 50/75/100
pair: HYPE/USDC
profit_in: coin          # coin = simpan sisa sebagai koin, usdc = jual semua koin (profit USDC)
range_top: 89
range_bottom: 49
step: 0.5                # jarak level dalam USDC  (atau step_pct: 2  untuk %)
zones:                   # sell_pct = % MODAL level yang dijual saat TP, usdc = modal per level
  - {from: 49, to: 65, sell_pct: 50, usdc: 22}
  - {from: 65.5, to: 75, sell_pct: 75, usdc: 15.5}
  - {from: 75.5, to: 89, sell_pct: 100, usdc: 12}
budget_usdc: 1000
max_layers: 25           # maksimal buy terpasang di bawah harga
maker_fee: 0.0004
```

Pengguna SpotGrid bisa langsung memakai `pairs\HYPE.yaml` miliknya.

## Aturan simulasi

- Level dibuat dari `range_top` turun ke `range_bottom`. Buy hanya dipasang di `max_layers` level terdekat **di bawah** harga.
- Satu siklus per level: buy terisi → TP satu step di atasnya → level kosong lagi.
- Dana mengikuti harga: kalau USDC kurang, level **terdekat** ke harga didahulukan.
- Harga di atas range: tidak membeli, USDC menunggu. Di bawah range: menunggu, TP tetap terpasang.
- Fee maker dipotong dari koin saat buy dan dari USDC saat jual. Ukuran order dibulatkan ke lot (HYPE: 0,01), minimal $10.
- Porsi jual yang nilainya di bawah minimal order dinaikkan ke minimal order. Kalau ini terjadi, alat menampilkan
  peringatan beserta modal per level yang dibutuhkan.
- Harga level dan TP dibulatkan ke 5 angka penting, sesuai aturan Hyperliquid.
- Kalau harga melompat antar candle (data bolong), order yang dilewati dianggap terisi di harga order itu.
- Di dalam candle, harga diasumsikan bergerak O→L→H→C untuk candle naik dan O→H→L→C untuk candle turun.

## Keterbatasan

- Ini simulasi berbasis **candle**, bukan tick. Pergerakan di dalam candle hanya diperkirakan, jadi gunakan interval
  yang cukup kecil dibanding step grid (mis. step $0,5 di HYPE → pakai `1h`).
- Tidak menghitung slippage, order yang ditolak, atau downtime bot.
- Hasil masa lalu tidak menjamin hasil masa depan.

## Tes

```
python tests/test_engine.py
```

Mengecek akuntansi USDC & koin di setiap langkah (8 seed acak × 3000 candle + setoran), kasus hitungan tangan,
lompatan harga, setoran, pemeriksaan config, pembacaan config SpotGrid, CSV, dan parsing data Hyperliquid.
Tes tidak membutuhkan internet.

## Lisensi

© 2026 Rian, X [@riannnpr](https://x.com/riannnpr). Semua hak dilindungi.

Kode ini hanya boleh dilihat. Menyalin, memakai, mengubah, membagikan, atau menjualnya butuh izin tertulis.
Lihat [LICENSE](LICENSE).

---

<sub>⚠️ For research only. Not financial advice.</sub>
