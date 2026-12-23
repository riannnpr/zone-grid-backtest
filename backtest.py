#!/usr/bin/env python3
"""
zone-grid-backtest — uji grid akumulasi per ZONA di data harga historis.

Membandingkan, dengan modal & setoran yang sama:
  1. setiap file config yang kamu berikan (format sama dengan pairs/*.yaml SpotGrid)
  2. "grid standar"  : config pertama, tapi semua zona jual 100% (profit dalam USDC)
  3. "beli langsung" : setiap USDC masuk langsung dibelikan koin (hold)

Data harga:
  --coin HYPE/USDC   ambil candle dari API publik Hyperliquid (tanpa API key)
  --csv file.csv     atau pakai CSV sendiri (kolom: time, open, high, low, close)

Contoh:
  python backtest.py --config configs/hype_zona.yaml --days 180
  python backtest.py --config C:\\spotgrid\\pairs\\HYPE.yaml --config configs/hype_zona_30_60_100.yaml --interval 4h --days 365
  python backtest.py --config configs/hype_zona.yaml --deposit 200 --deposit-every 7
"""
import argparse, csv, json, math, os, sys, time
from datetime import datetime, timezone, timedelta

import yaml

API_URL = "https://api.hyperliquid.xyz/info"
INTERVAL_MS = {"15m": 900_000, "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000,
               "4h": 14_400_000, "8h": 28_800_000, "12h": 43_200_000, "1d": 86_400_000}
MAX_CANDLES = 5000           # batas riwayat candle Hyperliquid per interval
MIN_NOTIONAL = 10.2          # minimal nilai order Hyperliquid ($10) + sedikit cadangan
WINDOW_MARGIN = 0.9995       # sama seperti bot: level harus sedikit di bawah harga


# ======================================================================= data
def _post(payload):
    import requests
    for attempt in range(4):
        try:
            r = requests.post(API_URL, json=payload, timeout=20)
            r.raise_for_status()
            return r.json()
        except Exception as e:
            if attempt == 3:
                raise RuntimeError(f"gagal mengambil data dari Hyperliquid: {e}")
            time.sleep(2 * (attempt + 1))


def resolve_spot(pair):
    """'HYPE/USDC' -> ('@107', szDecimals). Coin perp (tanpa '/') dikembalikan apa adanya."""
    if "/" not in pair:
        return pair, None
    base, quote = pair.upper().split("/")
    meta = _post({"type": "spotMeta"})
    idx = {t["name"].upper(): t for t in meta["tokens"]}
    if base not in idx or quote not in idx:
        raise SystemExit(f"token {pair} tidak ditemukan di Hyperliquid spot")
    b, q = idx[base]["index"], idx[quote]["index"]
    for u in meta["universe"]:
        if u["tokens"] == [b, q]:
            return u["name"], idx[base]["szDecimals"]
    raise SystemExit(f"pair spot {pair} tidak ditemukan")


def fetch_candles(pair, interval, days, cache_dir="data"):
    if interval not in INTERVAL_MS:
        raise SystemExit(f"interval harus salah satu dari: {', '.join(INTERVAL_MS)}")
    coin, szd = resolve_spot(pair)
    step = INTERVAL_MS[interval]
    end = int(time.time() * 1000)
    start = end - int(days * 86_400_000)
    out, cur = {}, start
    while cur < end:
        page = _post({"type": "candleSnapshot",
                      "req": {"coin": coin, "interval": interval, "startTime": cur, "endTime": end}})
        if not page:
            break
        for c in page:
            out[int(c["t"])] = (int(c["t"]), float(c["o"]), float(c["h"]), float(c["l"]), float(c["c"]))
        last = max(int(c["t"]) for c in page)
        if last + step <= cur:
            break
        cur = last + step
        if len(page) < 2:
            break
    candles = [out[k] for k in sorted(out)]
    if not candles:
        raise SystemExit("tidak ada data candle (cek nama pair / interval)")
    have_days = (candles[-1][0] - candles[0][0]) / 86_400_000
    if have_days < days * 0.9:
        if len(candles) >= MAX_CANDLES * 0.98:
            print(f"ℹ️  Hyperliquid hanya menyimpan {MAX_CANDLES} candle terakhir per interval: data {interval} "
                  f"tersedia ±{have_days:.0f} hari. Pakai interval lebih besar (mis. 4h) untuk periode lebih panjang.")
        else:
            print(f"ℹ️  Data {pair} di Hyperliquid baru ada ±{have_days:.0f} hari (sejak pair ini diperdagangkan).")
    os.makedirs(cache_dir, exist_ok=True)
    save_csv(candles, os.path.join(cache_dir, f"{pair.replace('/', '-')}_{interval}.csv"))
    return candles, szd


def save_csv(candles, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time", "open", "high", "low", "close"])
        for t, o, h, l, c in candles:
            w.writerow([datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M"), o, h, l, c])


def _parse_time(s):
    s = str(s).strip()
    if s.replace(".", "").isdigit():
        v = float(s)
        return int(v if v > 1e11 else v * 1000)
    d = datetime.fromisoformat(s.replace("Z", "+00:00").replace("/", "-"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp() * 1000)


def load_csv(path):
    """CSV dengan kolom time/open/high/low/close (nama kolom tidak peka huruf besar; ekspor TradingView juga bisa)."""
    with open(path, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise SystemExit(f"{path} kosong")
    keys = {k.lower().strip(): k for k in rows[0]}
    need = ["time", "open", "high", "low", "close"]
    miss = [k for k in need if k not in keys]
    if miss:
        raise SystemExit(f"kolom {miss} tidak ada di {path} (butuh: {', '.join(need)})")
    out = []
    for r in rows:
        try:
            out.append((_parse_time(r[keys["time"]]), float(r[keys["open"]]), float(r[keys["high"]]),
                        float(r[keys["low"]]), float(r[keys["close"]])))
        except (ValueError, TypeError):
            continue
    out.sort()
    return out


# ======================================================================= config
def load_config(path):
    with open(path, encoding="utf-8") as f:
        c = yaml.safe_load(f) or {}
    c.setdefault("name", os.path.splitext(os.path.basename(path))[0])
    for k in ("range_top", "range_bottom", "zones", "budget_usdc"):
        if k not in c:
            raise SystemExit(f"{path}: '{k}' belum diisi")
    if bool(c.get("step")) == bool(c.get("step_pct")):
        raise SystemExit(f"{path}: isi salah satu, step ATAU step_pct")
    c.setdefault("profit_in", "coin")
    c.setdefault("max_layers", 25)
    c.setdefault("maker_fee", 0.0004)
    check_config(c, path)
    return c


def check_config(c, path):
    """Tolak pengaturan yang tidak masuk akal dengan pesan jelas, supaya tidak menghasilkan angka yang menyesatkan."""
    def bad(msg):
        raise SystemExit(f"{path}: {msg}")

    def number(v, label):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            bad(f"{label} harus angka, bukan {v!r}")
        return v

    for k in ("range_top", "range_bottom", "budget_usdc", "max_layers", "maker_fee"):
        number(c[k], k)
    step_key = "step" if c.get("step") else "step_pct"
    if number(c[step_key], step_key) <= 0:
        bad(f"{step_key} harus lebih dari 0")
    if not c["range_top"] > c["range_bottom"] > 0:
        bad("range_top harus lebih besar dari range_bottom, dan keduanya di atas 0")
    if c["budget_usdc"] <= 0:
        bad("budget_usdc harus lebih dari 0")
    if c["max_layers"] < 1:
        bad("max_layers minimal 1")
    if not 0 <= c["maker_fee"] < 0.1:
        bad("maker_fee ditulis sebagai pecahan, mis. 0.0004 untuk 0,04%")
    if c["profit_in"] not in ("coin", "usdc"):
        bad("profit_in harus coin atau usdc")
    if not isinstance(c["zones"], list) or not c["zones"]:
        bad("zones minimal berisi 1 zona")
    for i, z in enumerate(c["zones"], 1):
        for k in ("from", "to", "sell_pct", "usdc"):
            if not isinstance(z, dict) or k not in z:
                bad(f"zona {i}: '{k}' belum diisi")
            number(z[k], f"zona {i}: {k}")
        if z["from"] > z["to"]:
            bad(f"zona {i}: from harus lebih kecil dari to")
        if not 0 < z["sell_pct"] <= 100:
            bad(f"zona {i}: sell_pct harus di antara 0 dan 100")
        if z["usdc"] <= 0:
            bad(f"zona {i}: usdc harus lebih dari 0")


def round_price(p):
    """Harga order di Hyperliquid: maksimal 5 angka penting, tapi harga bulat selalu boleh."""
    return float(round(p)) if p >= 10_000 else float(f"{p:.5g}")


def standard_variant(cfg):
    c = json.loads(json.dumps(cfg))
    c["name"] = "grid standar (jual 100%)"
    c["profit_in"] = "usdc"
    for z in c["zones"]:
        z["sell_pct"] = 100
    return c


# ======================================================================= simulasi grid zona
class ZoneGrid:
    """Meniru aturan SpotGrid: level dari range_top turun ke range_bottom, buy hanya di `max_layers`
    level terdekat di bawah harga, satu siklus per level, TP satu step di atas, porsi jual per zona.
    Dana mengikuti harga: kalau USDC tidak cukup, level TERDEKAT ke harga didahulukan."""

    def __init__(self, cfg, sz_decimals=2):
        self.cfg, self.name = cfg, cfg["name"]
        self.lot = 10 ** (-sz_decimals); self.lot_dec = sz_decimals
        self.fee = float(cfg["maker_fee"])
        self.warn = set()
        self.levels = self._levels()
        self.lv = {p: {"state": "idle"} for p in self.levels}
        self.cash = 0.0          # USDC bebas (belum dipesan buy)
        self.coin = 0.0
        self.carry = 0.0
        self.cycles = 0
        self.buys = 0
        self.invested = 0.0
        self.realized_usdc = 0.0
        self._check_zones()

    # --- bentuk grid ---------------------------------------------------------
    def _levels(self):
        c, out, i, no_zone = self.cfg, [], 0, 0
        while i < 10000:
            p = c["range_top"] - i * c["step"] if c.get("step") else c["range_top"] / ((1 + c["step_pct"] / 100) ** i)
            if p < c["range_bottom"] - 1e-12:
                break
            p = round_price(p)
            if self.zone(p):
                out.append(p)
            else:
                no_zone += 1
            i += 1
        if not out:
            raise SystemExit(f"{self.name}: tidak ada level di dalam zona, cek range_top/range_bottom dan zones")
        if no_zone:
            self.warn.add(f"{no_zone} level di dalam range tidak masuk zona mana pun, jadi tidak dipakai")
        return sorted(set(out))

    def _check_zones(self):
        """TP di bawah minimal order dinaikkan, jadi porsi jual sebenarnya lebih besar dari sell_pct."""
        if self.cfg["profit_in"] != "coin":
            return
        for z in self.cfg["zones"]:
            usdc = max(float(z["usdc"]), MIN_NOTIONAL)
            if usdc * z["sell_pct"] / 100 < MIN_NOTIONAL:
                self.warn.add(f"zona {z['from']:g}-{z['to']:g}: jual {z['sell_pct']:g}% dari ${usdc:g} di bawah minimal "
                              f"order, jadi yang terjual ±{MIN_NOTIONAL / usdc * 100:.0f}%. Untuk {z['sell_pct']:g}% "
                              f"butuh usdc ≥ {math.ceil(MIN_NOTIONAL * 100 / z['sell_pct'])}")

    def zone(self, p):
        for z in self.cfg["zones"]:
            if z["from"] - 1e-9 <= p <= z["to"] + 1e-9:
                return z
        return None

    def tp_price(self, p):
        c = self.cfg
        return round_price((p + c["step"]) if c.get("step") else p * (1 + c["step_pct"] / 100))

    def floor_lot(self, x): return round(math.floor(x / self.lot + 1e-9) * self.lot, self.lot_dec)
    def ceil_lot(self, x): return round(math.ceil(x / self.lot - 1e-9) * self.lot, self.lot_dec)
    def round_lot(self, x): return round(round(x / self.lot) * self.lot, self.lot_dec)

    def buy_qty(self, p):
        usdc = float(self.zone(p)["usdc"])
        if usdc < MIN_NOTIONAL:
            self.warn.add(f"modal per level ${usdc} < ${MIN_NOTIONAL} (minimal order Hyperliquid)")
        return max(self.floor_lot(usdc / p), self.ceil_lot(MIN_NOTIONAL / p))

    # --- uang masuk ------------------------------------------------------------
    def deposit(self, usdc, price):
        self.cash += usdc
        self.invested += usdc

    # --- order -------------------------------------------------------------------
    def reserved(self):
        return sum(v["qty"] * p for p, v in self.lv.items() if v["state"] == "buy")

    def refresh(self, price):
        """Pasang/batal buy: target = level idle terdekat di bawah harga (dalam jendela) yang terdanai."""
        below = [p for p in self.levels if p < price * WINDOW_MARGIN]
        window = below[-int(self.cfg["max_layers"]):]
        free = self.cash + self.reserved()
        want = set()
        for p in reversed(window):                       # terdekat ke harga dulu
            v = self.lv[p]
            if v["state"] == "tp":
                continue
            need = (v["qty"] if v["state"] == "buy" else self.buy_qty(p)) * p
            if need > free + 1e-9:
                break
            want.add(p); free -= need
        for p, v in self.lv.items():
            if v["state"] == "buy" and p not in want:
                self.cash += v["qty"] * p; self.lv[p] = {"state": "idle"}
        for p in want:
            if self.lv[p]["state"] == "idle":
                q = self.buy_qty(p)
                self.cash -= q * p
                self.lv[p] = {"state": "buy", "qty": q}

    def _fill_buy(self, p):
        v = self.lv[p]
        qty, cost = v["qty"], v["qty"] * p
        received = qty * (1 - self.fee)
        self.coin += received
        self.buys += 1
        tp = self.tp_price(p)
        z = self.zone(p)
        if self.cfg["profit_in"] == "usdc":
            sell = self.floor_lot(received)
        else:
            self.carry += (z["sell_pct"] / 100) * cost / (tp * (1 - self.fee))
            sell = self.round_lot(self.carry)
        sell = max(sell, self.ceil_lot(MIN_NOTIONAL / tp))
        sell = min(sell, self.floor_lot(self.coin - self._tp_locked()))
        if self.cfg["profit_in"] == "coin":
            self.carry -= sell
        self.lv[p] = {"state": "tp", "tp": tp, "sell": sell, "cost": cost}

    def _tp_locked(self):
        return sum(v["sell"] for v in self.lv.values() if v["state"] == "tp")

    def _fill_tp(self, p):
        v = self.lv[p]
        proceeds = v["sell"] * v["tp"] * (1 - self.fee)
        self.coin -= v["sell"]
        self.cash += proceeds
        self.realized_usdc += proceeds - v["cost"] if self.cfg["profit_in"] == "usdc" else 0
        self.cycles += 1
        self.lv[p] = {"state": "idle"}

    def move(self, a, b):
        """Harga bergerak dari a ke b: isi order yang dilewati, berurutan sesuai arah."""
        if b < a:
            for p in sorted((p for p, v in self.lv.items() if v["state"] == "buy" and b <= p < a), reverse=True):
                self._fill_buy(p)
        elif b > a:
            for p in sorted((p for p, v in self.lv.items() if v["state"] == "tp" and a < v["tp"] <= b),
                            key=lambda p: self.lv[p]["tp"]):
                self._fill_tp(p)

    def value(self, price):
        return self.cash + self.reserved() + self.coin * price


class BuyAndHold:
    def __init__(self, fee=0.0004):
        self.name, self.fee = "beli langsung (hold)", fee
        self.cash = self.coin = self.invested = 0.0
        self.cycles = self.buys = 0
        self.realized_usdc = 0.0
        self.warn = set()

    def deposit(self, usdc, price):
        self.invested += usdc
        self.coin += usdc / price * (1 - self.fee)
        self.buys += 1

    def refresh(self, price): pass
    def move(self, a, b): pass
    def value(self, price): return self.coin * price
    def reserved(self): return 0.0


# ======================================================================= jalankan
def candle_path(o, h, l, c):
    """Urutan harga di dalam candle: candle naik O→L→H→C, candle turun O→H→L→C."""
    return [o, l, h, c] if c >= o else [o, h, l, c]


def run(strategies, candles, start_cash, deposit=0.0, deposit_every_days=7):
    t0 = candles[0][0]
    next_dep = t0 + deposit_every_days * 86_400_000 if deposit > 0 else None
    for s in strategies:
        s.deposit(start_cash, candles[0][1])
        s.curve = []
        s.worst = 0.0
    prev_close = None
    for t, o, h, l, c in candles:
        if prev_close is not None and o != prev_close:   # harga melompat antar candle: order yang dilewati tetap terisi
            for s in strategies:
                s.move(prev_close, o)
        prev_close = c
        while next_dep is not None and t >= next_dep:    # while: satu candle bisa mencakup beberapa jadwal setoran
            for s in strategies:
                s.deposit(deposit, o)
            next_dep += deposit_every_days * 86_400_000
        pts = candle_path(o, h, l, c)
        for s in strategies:
            s.refresh(pts[0])
            for a, b in zip(pts, pts[1:]):
                s.move(a, b)
                s.refresh(b)
                s.worst = min(s.worst, s.value(b) - s.invested)
            s.curve.append((t, s.value(c), s.invested, c, s.coin))
    return strategies


def summarize(s, last_price):
    v = s.value(last_price)
    coin = s.coin
    avg = (s.invested - s.cash - s.reserved()) / coin if coin > 1e-12 else None
    return {
        "strategi": s.name,
        "koin": coin,
        "usdc": s.cash + s.reserved(),
        "harga_rata2": avg,
        "nilai_akhir": v,
        "modal_masuk": s.invested,
        "hasil_pct": (v / s.invested - 1) * 100 if s.invested else 0.0,
        "rugi_terdalam": s.worst,
        "beli_terisi": s.buys,
        "siklus_tp": s.cycles,
    }


def fmt_money(x): return f"-${-x:,.2f}" if x < 0 else f"${x:,.2f}"


def fmt_price(x):
    """Harga koin murah butuh lebih banyak desimal: 0.0025697, bukan 0.00."""
    return f"${x:,.2f}" if x >= 1 else f"${x:.4g}"


def print_table(rows, base):
    print()
    hdr = ["Strategi", f"{base}", "USDC", "Harga rata2", "Nilai akhir", "Hasil", "Rugi terdalam", "Buy", "Siklus"]
    data = [[r["strategi"], f"{r['koin']:.4f}", fmt_money(r["usdc"]),
             fmt_price(r["harga_rata2"]) if r["harga_rata2"] and r["harga_rata2"] > 0 else "-", fmt_money(r["nilai_akhir"]),
             f"{r['hasil_pct']:+.1f}%", fmt_money(r["rugi_terdalam"]), str(r["beli_terisi"]), str(r["siklus_tp"])]
            for r in rows]
    w = [max(len(h), *(len(d[i]) for d in data)) for i, h in enumerate(hdr)]
    line = lambda cells: "  ".join(c.ljust(w[i]) if i == 0 else c.rjust(w[i]) for i, c in enumerate(cells))
    print(line(hdr)); print("  ".join("-" * x for x in w))
    for d in data:
        print(line(d))
    print()


# warna aman untuk buta warna; pola garis berbeda supaya garis yang berimpit tetap terlihat
COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
LINESTYLES = ["-", (0, (6, 2)), "-", (0, (2, 1.5))]


def save_outputs(strategies, rows, out_dir, title, base):
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "ringkasan.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    with open(os.path.join(out_dir, "kurva_nilai.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time", "harga"] + [s.name for s in strategies] + ["modal_masuk"])
        for i, (t, _, inv, price, _) in enumerate(strategies[0].curve):
            w.writerow([datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M"), price]
                       + [round(s.curve[i][1], 4) for s in strategies] + [round(inv, 2)])
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.dates as mdates
    except ImportError:
        print("ℹ️  matplotlib tidak terpasang -> grafik dilewati (pip install matplotlib)")
        return None
    ts = [datetime.fromtimestamp(x[0] / 1000, timezone.utc) for x in strategies[0].curve]
    fig, axes = plt.subplots(3, 1, figsize=(11, 9.5), sharex=True, gridspec_kw={"height_ratios": [2, 1.4, 1]})
    ax_value, ax_coin, ax_price = axes
    for i, s in enumerate(strategies):
        style = {"color": COLORS[i % len(COLORS)], "linestyle": LINESTYLES[i % len(LINESTYLES)], "linewidth": 1.6}
        ax_value.plot(ts, [x[1] for x in s.curve], label=s.name, **style)
        ax_coin.plot(ts, [x[4] for x in s.curve], **style)
    ax_value.plot(ts, [x[2] for x in strategies[0].curve], label="modal masuk", color="#888", linestyle="--", linewidth=1)
    ax_price.plot(ts, [x[3] for x in strategies[0].curve], color="#444", linewidth=1)
    ax_value.set_title(title, loc="left", pad=28)
    ax_value.set_ylabel("Nilai portofolio (USDC)")
    ax_coin.set_ylabel(f"Koin terkumpul ({base})")
    ax_price.set_ylabel("Harga (USDC)")
    ax_value.legend(loc="lower left", bbox_to_anchor=(0, 1), ncol=len(strategies) + 1, frameon=False, fontsize=9,
                    borderaxespad=0.2)
    for ax in axes:
        ax.grid(alpha=.25)
        ax.spines[["top", "right"]].set_visible(False)
    ax_price.xaxis.set_major_formatter(mdates.DateFormatter("%d %b %y"))
    fig.tight_layout()
    path = os.path.join(out_dir, "grafik.png")
    fig.savefig(path, dpi=130); plt.close(fig)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description="Backtest grid akumulasi per zona (format config SpotGrid).")
    ap.add_argument("--config", action="append", required=True, help="file config .yaml (boleh beberapa kali)")
    ap.add_argument("--coin", help="pair Hyperliquid, mis. HYPE/USDC (default: 'pair' di config pertama)")
    ap.add_argument("--csv", help="pakai data CSV sendiri (time,open,high,low,close)")
    ap.add_argument("--interval", default="1h", help="1h (default), 4h, 1d, ... (Hyperliquid: 5000 candle terakhir)")
    ap.add_argument("--days", type=float, default=180, help="berapa hari ke belakang (default 180)")
    ap.add_argument("--cash", type=float, help="modal awal USDC (default: budget_usdc config pertama)")
    ap.add_argument("--deposit", type=float, default=0.0, help="setoran rutin USDC (default 0)")
    ap.add_argument("--deposit-every", type=float, default=7, help="jarak setoran dalam hari (default 7)")
    ap.add_argument("--sz-decimals", type=int, help="desimal ukuran order (HYPE=2). Otomatis dari Hyperliquid kalau --coin")
    ap.add_argument("--no-baseline", action="store_true", help="jangan tambahkan grid standar & beli langsung")
    ap.add_argument("--out", default="results", help="folder hasil (default: results)")
    a = ap.parse_args(argv)

    if a.days <= 0 or a.deposit < 0 or a.deposit_every <= 0 or (a.cash is not None and a.cash <= 0):
        ap.error("--days, --cash dan --deposit-every harus lebih dari 0, --deposit tidak boleh negatif")

    cfgs = [load_config(p) for p in a.config]
    pair = a.coin or cfgs[0].get("pair", "HYPE/USDC")
    if a.csv:
        candles, szd = load_csv(a.csv), None
        src = os.path.basename(a.csv)
    else:
        print(f"Mengambil candle {pair} {a.interval} ({a.days:g} hari) dari Hyperliquid...")
        candles, szd = fetch_candles(pair, a.interval, a.days)
        src = f"Hyperliquid {pair} {a.interval}"
    if len(candles) < 10:
        raise SystemExit("data terlalu sedikit")
    szd = a.sz_decimals if a.sz_decimals is not None else (szd if szd is not None else 2)
    cash = a.cash if a.cash is not None else float(cfgs[0]["budget_usdc"])

    strategies = [ZoneGrid(c, szd) for c in cfgs]
    if not a.no_baseline:
        if cfgs[0]["profit_in"] != "usdc":           # config "usdc" sudah menjual 100%, hasilnya akan kembar
            strategies.append(ZoneGrid(standard_variant(cfgs[0]), szd))
        strategies.append(BuyAndHold(float(cfgs[0]["maker_fee"])))
    run(strategies, candles, cash, a.deposit, a.deposit_every)

    last = candles[-1][4]
    d0 = datetime.fromtimestamp(candles[0][0] / 1000, timezone.utc).strftime("%d %b %Y")
    d1 = datetime.fromtimestamp(candles[-1][0] / 1000, timezone.utc).strftime("%d %b %Y")
    base = pair.split("/")[0] if "/" in pair else pair
    print(f"\nData   : {src}, {len(candles)} candle, {d0} – {d1}")
    print(f"Harga  : {candles[0][1]:g} → {last:g}  ({(last / candles[0][1] - 1) * 100:+.1f}%)")
    print(f"Modal  : {fmt_money(cash)} awal" + (f" + {fmt_money(a.deposit)} tiap {a.deposit_every:g} hari" if a.deposit else ""))
    rows = [summarize(s, last) for s in strategies]
    print_table(rows, base)
    for s in strategies:
        for w in sorted(s.warn):
            print(f"⚠️  {s.name}: {w}")
    print("Catatan: 'Rugi terdalam' = selisih terburuk nilai portofolio vs modal yang sudah masuk.")
    print("         Simulasi pakai candle (bukan tick); hasil nyata bisa sedikit berbeda.")
    png = save_outputs(strategies, rows, a.out, f"{base}: {d0} – {d1}", base)
    print(f"\nHasil disimpan di folder '{a.out}': ringkasan.csv, kurva_nilai.csv" + (", grafik.png" if png else ""))
    return rows


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try: stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception: pass
    try:
        main()
    except RuntimeError as e:
        sys.exit(f"❌ {e}\n   Cek koneksi internet, atau pakai data sendiri dengan --csv file.csv")
