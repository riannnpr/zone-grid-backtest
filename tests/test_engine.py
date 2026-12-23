import sys, os, random, math, importlib.util, tempfile, csv
spec = importlib.util.spec_from_file_location("bt", sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backtest.py")); bt = importlib.util.module_from_spec(spec); spec.loader.exec_module(bt)

ZONA = dict(name="zona 50/75/100", pair="HYPE/USDC", profit_in="coin", range_top=89, range_bottom=49, step=0.5,
            zones=[{"from": 49, "to": 65, "sell_pct": 50, "usdc": 22},
                   {"from": 65.5, "to": 75, "sell_pct": 75, "usdc": 15.5},
                   {"from": 75.5, "to": 89, "sell_pct": 100, "usdc": 12}],
            budget_usdc=1000, max_layers=25, maker_fee=0.0004)

def gbm(n, p0, vol, seed, drift=0.0):
    r = random.Random(seed); out = []; p = p0; t = 1_700_000_000_000
    for i in range(n):
        o = p
        path = [o]
        for _ in range(6):
            path.append(path[-1] * math.exp(r.gauss(drift / 6, vol / math.sqrt(6))))
        c = path[-1]; out.append((t, o, max(path), min(path), c)); p = c; t += 3_600_000
    return out

# --- 1) invarian akuntansi pada banyak seed
class Audit(bt.ZoneGrid):
    def __init__(s, *a, **k):
        super().__init__(*a, **k); s.spent = 0.0; s.got = 0.0; s.recv = 0.0; s.sold = 0.0
    def _fill_buy(s, p):
        q = s.lv[p]["qty"]; s.spent += q * p; s.recv += q * (1 - s.fee); super()._fill_buy(p)
        assert s.lv[p]["sell"] > 0
    def _fill_tp(s, p):
        v = s.lv[p]; s.got += v["sell"] * v["tp"] * (1 - s.fee); s.sold += v["sell"]; super()._fill_tp(p)
    def refresh(s, price):
        super().refresh(price)
        assert s.cash >= -1e-6, f"cash negatif {s.cash}"
        assert s.coin >= -1e-9, f"koin negatif {s.coin}"
        assert s._tp_locked() <= s.coin + 1e-6, "TP butuh koin lebih dari yang dimiliki"
        free = s.cash + s.reserved()
        assert abs(free - (s.invested - s.spent + s.got)) < 1e-6, "akuntansi USDC tidak cocok"
        assert abs(s.coin - (s.recv - s.sold)) < 1e-6, "akuntansi koin tidak cocok"
        n_buy = sum(1 for v in s.lv.values() if v["state"] == "buy")
        assert n_buy <= s.cfg["max_layers"]

for seed in range(8):
    cs = gbm(3000, 62, 0.012, seed, drift=random.Random(seed).choice([-0.0004, 0, 0.0004]))
    st = [Audit(ZONA, 2), Audit(bt.standard_variant(ZONA), 2), bt.BuyAndHold()]
    bt.run(st, cs, 1000, deposit=200, deposit_every_days=7)
    assert st[0].cycles > 0 and st[1].cycles > 0
print("1) invarian akuntansi 8 seed x 3000 candle + setoran mingguan: OK")

# --- 2) kasus tangan: turun 2 level lalu naik 2 level
cfg = dict(ZONA, zones=[{"from": 49, "to": 89, "sell_pct": 50, "usdc": 30}], max_layers=3)
g = bt.ZoneGrid(cfg, 2)
cs = [(0, 60.2, 60.2, 60.2, 60.2), (1, 60.2, 60.2, 59.0, 59.1), (2, 59.1, 60.6, 59.1, 60.6)]
bt.run([g], cs, 1000)
# buy 60.0, 59.5, 59.0 terisi; naik ke 60.6 melewati ketiga TP (59.5, 60.0, 60.5)
assert g.buys == 3, g.buys
assert g.cycles == 3, g.cycles
q60 = g.buy_qty(60.0); exp_sell = round((0.5 * q60 * 60.0 / (60.5 * (1 - 0.0004))) / 0.01) * 0.01
print(f"2) kasus tangan: {g.buys} buy, {g.cycles} TP, koin tersisa {g.coin:.4f} (> 0 karena jual 50%): OK")
assert g.coin > 0

# --- 3) coin 100% = modal kembali utuh dlm USDC, profit disimpan sbg koin; grid standar = profit USDC
c100 = dict(ZONA, zones=[dict(z, sell_pct=100) for z in ZONA["zones"]])
a, b = bt.ZoneGrid(c100, 2), bt.ZoneGrid(bt.standard_variant(ZONA), 2)
cs = [(0, 60.2, 60.2, 60.2, 60.2), (1, 60.2, 60.2, 59.95, 59.96), (2, 59.96, 60.6, 59.96, 60.6)]
bt.run([a, b], cs, 1000)
assert a.cycles == b.cycles == 1
assert a.coin > 0 and a.value(60.6) > 1000, (a.coin, a.cash)
assert b.coin < 0.02 and b.value(60.6) > 1000
print("3) coin 100% simpan profit sbg koin, grid standar sbg USDC: OK")

# --- 4) buy & hold: hitung tangan
h = bt.BuyAndHold(0.0)
bt.run([h], [(0, 10, 10, 10, 10), (8 * 86_400_000, 20, 20, 20, 20)], 100, deposit=100, deposit_every_days=7)
assert abs(h.coin - 15) < 1e-9, h.coin
print("4) beli langsung + setoran: OK")

# --- 5) CLI dengan CSV + config file + grafik
d = tempfile.mkdtemp()
p = os.path.join(d, "harga.csv")
cs = gbm(1500, 60, 0.012, 7)
bt.save_csv(cs, p)
import yaml
cp = os.path.join(d, "HYPE.yaml"); yaml.safe_dump(ZONA, open(cp, "w"))
rows = bt.main(["--config", cp, "--csv", p, "--deposit", "100", "--out", os.path.join(d, "out")])
assert len(rows) == 3 and os.path.exists(os.path.join(d, "out", "ringkasan.csv"))
assert os.path.exists(os.path.join(d, "out", "kurva_nilai.csv"))
print("5) CLI + CSV: OK", "(grafik ada)" if os.path.exists(os.path.join(d, "out", "grafik.png")) else "(tanpa grafik)")

# --- 6) config asli SpotGrid (render_config) bisa dibaca
spot = """# PENGATURAN GRID BOT (HYPE)
name: HYPE
pair: HYPE/USDC
profit_in: coin          # coin = akumulasi
range_top: 89
range_bottom: 49
step: 0.5                 # jarak
zones:
  - {from: 49, to: 65, sell_pct: 50, usdc: 22}
budget_usdc: 200        # max
max_layers: 25
alert_layers: 5
paused: false
dry_run: false
maker_fee: 0.0004
poll_seconds: 10
report_hour: 9
tz_offset: 8
"""
sp = os.path.join(d, "S.yaml"); open(sp, "w").write(spot)
assert bt.load_config(sp)["budget_usdc"] == 200
print("6) baca pairs/HYPE.yaml SpotGrid: OK")

# --- 7) pengambilan data Hyperliquid (respons tiruan sesuai format API resmi)
calls = []
def fake_post(payload):
    calls.append(payload)
    if payload["type"] == "spotMeta":
        return {"tokens": [{"name": "USDC", "index": 0, "szDecimals": 8}, {"name": "HYPE", "index": 150, "szDecimals": 2}],
                "universe": [{"name": "PURR/USDC", "tokens": [1, 0]}, {"name": "@107", "tokens": [150, 0]}]}
    r = payload["req"]; assert r["coin"] == "@107" and r["interval"] == "1h"
    step = 3_600_000; start = r["startTime"] - r["startTime"] % step
    ts = [t for t in range(start, r["endTime"], step)][:5000]
    return [{"t": t, "T": t + step - 1, "s": "@107", "i": "1h", "o": "60", "c": "61", "h": "62", "l": "59", "v": "1", "n": 3} for t in ts]
bt._post = fake_post
cwd = os.getcwd(); os.chdir(d)
cs, szd = bt.fetch_candles("HYPE/USDC", "1h", 30)
os.chdir(cwd)
assert szd == 2 and 715 <= len(cs) <= 721 and cs[0][1] == 60.0
assert os.path.exists(os.path.join(d, "data", "HYPE-USDC_1h.csv"))
assert bt.resolve_spot("HYPE") == ("HYPE", None)
print("7) ambil data Hyperliquid (tiruan): HYPE/USDC -> @107, szDecimals 2, cache CSV: OK")

# --- 8) harga melompat antar candle: order yang dilewati tetap terisi
g = bt.ZoneGrid(cfg, 2)
bt.run([g], [(0, 60.2, 60.2, 59.9, 59.95), (1, 61, 61, 61, 61)], 1000)
assert (g.buys, g.cycles) == (1, 1), (g.buys, g.cycles)
g = bt.ZoneGrid(cfg, 2)
bt.run([g], [(0, 60.2, 60.2, 60.1, 60.2), (1, 59.7, 59.7, 59.7, 59.7)], 1000)
assert g.buys == 1, g.buys
print("8) harga melompat antar candle: buy & TP yang dilewati terisi: OK")

# --- 9) setoran lebih sering dari candle tidak ada yang hilang
h = bt.BuyAndHold(0.0)
bt.run([h], [(i * 86_400_000, 10, 10, 10, 10) for i in range(10)], 100, deposit=10, deposit_every_days=0.5)
assert abs(h.invested - 280) < 1e-9, h.invested
print("9) setoran tiap 0,5 hari di candle harian: OK")

# --- 10) rugi terdalam memakai titik terendah candle, bukan hanya harga penutupan
h = bt.BuyAndHold(0.0)
bt.run([h], [(0, 10, 10, 10, 10), (1, 10, 11, 5, 10)], 100)
assert abs(h.worst + 50) < 1e-9, h.worst
print("10) rugi terdalam dihitung di titik terendah candle: OK")

# --- 11) config salah ditolak, porsi jual di bawah minimal order diperingatkan
def rejected(**ubah):
    q = os.path.join(d, "salah.yaml")
    with open(q, "w") as f:
        yaml.safe_dump(dict(ZONA, **ubah), f)
    try:
        bt.load_config(q)
    except SystemExit:
        return True
    return False
zona1 = ZONA["zones"][0]
assert not rejected()
assert rejected(range_top=40) and rejected(step=-0.5) and rejected(step="abc") and rejected(profit_in="koin")
assert rejected(zones=[]) and rejected(zones=[dict(zona1, sell_pct=150)]) and rejected(zones=[{"from": 49, "to": 65}])
kecil = bt.ZoneGrid(dict(ZONA, zones=[dict(zona1, to=89, sell_pct=30)]), 2)
assert any("butuh usdc ≥ 34" in w for w in kecil.warn), kecil.warn
assert not bt.ZoneGrid(ZONA, 2).warn, "contoh bawaan tidak boleh memunculkan peringatan"
print("11) config salah ditolak, porsi jual terlalu kecil diperingatkan: OK")

# --- 12) harga koin murah & aturan 5 angka penting
assert bt.round_price(0.00224509) == 0.0022451 and bt.round_price(100512.4) == 100512
assert bt.fmt_price(0.0025697) == "$0.00257" and bt.fmt_money(-0.42) == "-$0.42"
usdc_rows = bt.main(["--config", cp, "--csv", p, "--out", os.path.join(d, "out2")])
with open(cp, "w") as f:
    yaml.safe_dump(dict(ZONA, profit_in="usdc"), f)
assert len(bt.main(["--config", cp, "--csv", p, "--out", os.path.join(d, "out3")])) == len(usdc_rows) - 1
print("12) format harga kecil & grid standar tidak kembar: OK")
print("SEMUA LULUS")
