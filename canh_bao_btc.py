#!/usr/bin/env python3
"""Bot cảnh báo BTC/ETH qua Telegram. CHỈ CẢNH BÁO, không đặt lệnh, không cần API sàn.

Chạy:
  python canh_bao_btc.py --thu       gửi 1 tin thử vào Telegram
  python canh_bao_btc.py --mot-lan   kiểm tra 1 lần rồi thoát (dùng cho GitHub Actions)
  python canh_bao_btc.py             chạy liên tục, mỗi 15 phút một lần
  python canh_bao_btc.py --bao-cao   gửi thống kê lệnh giả lập
  thêm --in                          in ra màn hình thay vì gửi Telegram

Cần 2 biến môi trường: TELEGRAM_TOKEN và TELEGRAM_CHAT_ID.
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# ---------------- PHẦN BẠN CHỈNH ĐƯỢC ----------------
COINS = {
    # "vung": các vùng giá bạn muốn canh, dạng [thấp, cao, "tên"]. Nhớ cập nhật khi giá đi xa.
    "BTC": {"kraken": "XBTUSD", "bitstamp": "btcusd", "vung": [
        [50200, 50700, "kháng cự 4H"],
        [48500, 48760, "bản lề (hỗ trợ cũ)"],
        [47450, 47900, "hỗ trợ 4H"],
    ]},
    "ETH": {"kraken": "ETHUSD", "bitstamp": "ethusd", "vung": [
        [1600, 1625, "kháng cự 4H"],
        [1523, 1533, "hỗ trợ 4H"],
    ]},
}
TP = 1.4             # % chốt lời của lệnh giả lập
SL = 1.2             # % cắt lỗ của lệnh giả lập
PHI = 0.12           # % phí + trượt giá cho cả vào và ra
GIU_TOI_DA = 12      # giờ, quá thì đóng lệnh giả lập
NGHI = 4             # giờ, không lặp lại cùng một cảnh báo
BIEN_DO_MANH = 3.0   # nến 15m dài gấp mấy lần trung bình thì báo
CHAY_4H = 1.5        # % giảm (tăng) so với đỉnh (đáy) 4 giờ gần nhất thì báo
BAO_LAI = 1.0        # % chạy thêm cùng hướng thì báo lại, không đợi hết NGHI giờ
BU_NEN = 12          # số nến 15m xử lý bù khi GitHub chạy trễ (12 nến = 3 giờ)
FILE_NHO = os.environ.get("FILE_NHO", "trang_thai.json")
# -----------------------------------------------------

VN = timezone(timedelta(hours=7))
M15 = 900


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "canh-bao-btc/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def nen(pair, phut):
    """Nến ĐÃ ĐÓNG từ Kraken: [thời gian mở, open, high, low, close, volume]."""
    d = get_json(f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval={phut}")
    if d.get("error"):
        raise RuntimeError(f"Kraken: {d['error']}")
    rows = next(v for k, v in d["result"].items() if k != "last")
    now = time.time()
    return [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[6])]
            for r in rows if int(r[0]) + phut * 60 <= now]


def nen_doi_chieu(pair, t):
    """Nến 15m cùng giờ trên Bitstamp, để loại râu chỉ có ở một sàn. Lỗi thì trả None."""
    try:
        d = get_json(f"https://www.bitstamp.net/api/v2/ohlc/{pair}/?step=900&limit=1&start={t}")
        r = d["data"]["ohlc"][0]
        return {"h": float(r["high"]), "l": float(r["low"])} if int(r["timestamp"]) == t else None
    except Exception:
        return None


def ema(x, n):
    k, e = 2 / (n + 1), sum(x[:n]) / n
    for v in x[n:]:
        e = v * k + e * (1 - k)
    return e


def rsi(x, n=14):
    d = [b - a for a, b in zip(x, x[1:])]
    g = sum(max(v, 0) for v in d[:n]) / n
    l = sum(max(-v, 0) for v in d[:n]) / n
    for v in d[n:]:
        g = (g * (n - 1) + max(v, 0)) / n
        l = (l * (n - 1) + max(-v, 0)) / n
    return 100.0 if l == 0 else 100 - 100 / (1 + g / l)


def so(p):
    return f"{p:,.0f}".replace(",", ".") if p >= 1000 else f"{p:.2f}".replace(".", ",")


def phan_tich(ten, m15, h1, h4, d1, vung, doi_chieu=None):
    """Trả về danh sách (mã, nội dung, hướng). hướng: 1 long, -1 short, 0 chỉ thông tin."""
    t, o, h, l, c, _ = m15[-1]
    truoc = m15[-96:-4]                      # khoảng 24h, bỏ 1 giờ gần nhất
    dinh, day = max(r[2] for r in truoc), min(r[3] for r in truoc)
    c4 = [r[4] for r in h4]
    e20, e50, d20 = ema(c4, 20), ema(c4, 50), ema([r[4] for r in d1], 20)
    r1, r4 = rsi([r[4] for r in h1]), rsi(c4)
    dai = sum((r[2] - r[3]) / r[4] for r in m15[-97:-1]) / 96
    xu_huong = "tăng" if e20 > e50 else "giảm"
    nen_tang = (f"RSI 1H {r1:.0f} · 4H {r4:.0f} · xu hướng 4H {xu_huong}\n"
                f"EMA20 4H {so(e20)} · EMA20 1D {so(d20)}")
    ra = []

    quet_day = l < day and c > day and c > o
    quet_dinh = h > dinh and c < dinh and c < o
    if quet_day or quet_dinh:
        x = doi_chieu(t) if doi_chieu else None
        rau_gia = x is not None and (x["l"] > day if quet_day else x["h"] < dinh)
        s = 1 if quet_day else -1
        moc = day if quet_day else dinh
        if rau_gia:
            ra.append(("rau", f"⚪ {ten}: râu nến chỉ có trên Kraken, sàn khác không chạm {so(moc)}. Bỏ qua.", 0))
        else:
            ra.append(("quet_day" if s > 0 else "quet_dinh",
                       f"{'🟢' if s > 0 else '🔴'} {ten}: vừa quét {'đáy' if s > 0 else 'đỉnh'} 24h "
                       f"({so(moc)}) rồi quay {'lên' if s > 0 else 'xuống'}\n"
                       f"Giá {so(c)}\n{nen_tang}\n"
                       f"Mốc tham khảo {'long' if s > 0 else 'short'}: "
                       f"SL {so(c * (1 - s * SL / 100))} · TP {so(c * (1 + s * TP / 100))}\n"
                       f"⚠️ Thử 5 năm: kiểu này thắng khoảng 47%, sau phí là LỖ. Đừng vào chỉ vì tin này.", s))
    for lo, hi, nhan in vung:
        if l <= hi and h >= lo:
            ra.append((f"vung_{lo}_{hi}", f"🟡 {ten}: chạm vùng {nhan} {so(lo)}–{so(hi)}\nGiá {so(c)}\n{nen_tang}", 0))
        c_truoc = m15[-2][4]
        if c < lo <= c_truoc:
            ra.append((f"thung_{lo}", f"❗ {ten}: nến 15m đóng DƯỚI vùng {nhan} {so(lo)}–{so(hi)}\nGiá {so(c)}, chờ nến 4H xác nhận\n{nen_tang}", 0))
        if c > hi >= c_truoc:
            ra.append((f"vuot_{hi}", f"❗ {ten}: nến 15m đóng TRÊN vùng {nhan} {so(lo)}–{so(hi)}\nGiá {so(c)}, chờ nến 4H xác nhận\n{nen_tang}", 0))
        n4, n4_truoc = h4[-1], h4[-2]
        if n4[0] + 14400 == t + M15:         # nến 4H vừa đóng
            if n4[4] > hi >= n4_truoc[4]:
                ra.append((f"pha_len_{hi}", f"🔵 {ten}: nến 4H đóng TRÊN {nhan} {so(hi)}\nGiá đóng {so(n4[4])}\n{nen_tang}", 0))
            if n4[4] < lo <= n4_truoc[4]:
                ra.append((f"pha_xuong_{lo}", f"🔵 {ten}: nến 4H đóng DƯỚI {nhan} {so(lo)}\nGiá đóng {so(n4[4])}\n{nen_tang}", 0))
    if (h - l) / c > BIEN_DO_MANH * dai:
        ra.append(("manh", f"⚡ {ten}: nến 15m biến động mạnh {(h - l) / c * 100:.1f}% "
                           f"({'xanh' if c > o else 'đỏ'})\n{so(l)} → {so(h)}, giá {so(c)}\n{nen_tang}", 0))
    return ra


def dang_chay(st, ten, m15, vung):
    """Báo khi giá đang giảm hoặc tăng liên tục, và báo lại mỗi khi chạy thêm BAO_LAI %."""
    t, _, _, _, c, _ = m15[-1]
    truoc = m15[-96:-1]
    day, dinh = min(r[3] for r in truoc), max(r[2] for r in truoc)
    giam = (1 - c / max(r[2] for r in m15[-16:])) * 100
    tang = (c / min(r[3] for r in m15[-16:]) - 1) * 100
    if c < day or (giam >= CHAY_4H and giam > tang):
        s, moc, chay = -1, day, giam
    elif c > dinh or tang >= CHAY_4H:
        s, moc, chay = 1, dinh, tang
    else:
        return None
    cu = st["chay"].get(ten)
    if cu and cu["s"] == s and t - cu["t"] < NGHI * 3600 and s * (c / cu["gia"] - 1) * 100 < BAO_LAI:
        return None
    st["chay"][ten] = {"s": s, "gia": c, "t": t}
    pha = c < moc if s < 0 else c > moc
    dong = [f"{'📉' if s < 0 else '📈'} {ten}: đang {'GIẢM' if s < 0 else 'TĂNG'} {chay:.1f}% "
            f"so với {'đỉnh' if s < 0 else 'đáy'} 4 giờ", f"Giá {so(c)}"]
    if pha:
        dong.append(f"{'Thủng đáy' if s < 0 else 'Vượt đỉnh'} 24h ({so(moc)})")
    xa = [v for v in vung if (v[1] < c if s < 0 else v[0] > c)]
    if xa:
        v = max(xa, key=lambda v: v[1]) if s < 0 else min(xa, key=lambda v: v[0])
        dong.append(f"Vùng kế tiếp: {v[2]} {so(v[0])}–{so(v[1])}")
    dong.append("Đang có lệnh ngược hướng thì kiểm tra stop loss ngay.")
    return "\n".join(dong)


def cap_nhat_gia_lap(st, ten, m15):
    """Đóng lệnh giả lập khi chạm SL/TP. Một nến chạm cả hai thì tính là thua. Trả về các tin."""
    con, tin = [], []
    for g in st["mo"]:
        if g["coin"] != ten:
            con.append(g)
            continue
        s, e, kq = g["s"], g["e"], None
        for t, o, h, l, c, _ in m15:
            if t < g["t"]:
                continue
            if (l <= e * (1 - SL / 100)) if s > 0 else (h >= e * (1 + SL / 100)):
                kq = -SL
            elif (h >= e * (1 + TP / 100)) if s > 0 else (l <= e * (1 - TP / 100)):
                kq = TP
            elif t + M15 - g["t"] >= GIU_TOI_DA * 3600:
                kq = s * (c / e - 1) * 100
            if kq is not None:
                st["dong"].append({"coin": ten, "s": s, "t": g["t"], "r": round(kq - PHI, 3)})
                tin.append(f"📒 {ten}: lệnh giả lập {'long' if s > 0 else 'short'} từ {so(e)} đã đóng, "
                           f"{'dính stop loss' if kq == -SL else 'chạm chốt lời' if kq == TP else 'hết giờ'} "
                           f"({kq - PHI:+.1f}% sau phí)")
                break
        if kq is None:
            con.append(g)
    st["mo"] = con
    return tin


def bao_cao(st):
    d = st["dong"]
    if not d:
        return "📒 Chưa có lệnh giả lập nào đóng."
    r = [x["r"] for x in d]
    thang = sum(v > 0 for v in r)
    return (f"📒 Lệnh giả lập: {len(r)} lệnh, thắng {thang} ({thang / len(r) * 100:.0f}%)\n"
            f"Tổng sau phí (chưa đòn bẩy): {sum(r):+.1f}% · trung bình {sum(r) / len(r):+.2f}%/lệnh\n"
            + ("Chưa đủ 100 lệnh nên chưa kết luận được." if len(r) < 100 else
               "Trung bình còn âm: không nên đánh tiền thật theo tín hiệu này." if sum(r) <= 0 else
               "Đang dương, nhưng hãy theo dõi thêm qua nhiều giai đoạn thị trường."))


def doc():
    st = {"mo": [], "dong": [], "bao": {}, "nen": {}, "chay": {}, "tuan": ""}
    try:
        with open(FILE_NHO, encoding="utf-8") as f:
            st.update(json.load(f))
    except FileNotFoundError:
        pass
    return st


def ghi(st):
    tam = FILE_NHO + ".tmp"
    with open(tam, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    os.replace(tam, FILE_NHO)


def gui(noi_dung):
    if "--in" in sys.argv:
        print(noi_dung, "\n")
        return
    token, chat = os.environ.get("TELEGRAM_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        sys.exit("Thiếu TELEGRAM_TOKEN hoặc TELEGRAM_CHAT_ID.")
    data = urllib.parse.urlencode({"chat_id": chat, "text": noi_dung}).encode()
    with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=20) as r:
        if not json.load(r).get("ok"):
            raise RuntimeError("Telegram không nhận tin.")


def xu_ly(st, ten, cf, m15, h1, h4, d1, doi_chieu):
    """Xử lý nến 15m mới nhất của một coin, trả về các tin cần gửi."""
    t = m15[-1][0]
    if st["nen"].get(ten) == t:
        return []
    gio = "\n🕐 " + datetime.fromtimestamp(t + M15, VN).strftime("%H:%M %d/%m")
    tin = [x + gio for x in cap_nhat_gia_lap(st, ten, m15)]
    chay = dang_chay(st, ten, m15, cf["vung"])
    if chay:
        tin.append(chay + gio)
    for ma, nd, s in phan_tich(ten, m15, h1, h4, d1, cf["vung"], doi_chieu):
        khoa = f"{ten}_{ma}"
        if t - st["bao"].get(khoa, 0) < NGHI * 3600:
            continue
        st["bao"][khoa] = t
        cu = st["chay"].get(ten)
        if s and cu and cu["s"] == -s and t - cu["t"] < NGHI * 3600:
            nd += f"\n🚫 Giá đang {'giảm' if s > 0 else 'tăng'} mạnh, tín hiệu này đi NGƯỢC đà."
        tin.append(nd + gio)
        if s and not any(g["coin"] == ten for g in st["mo"]):
            st["mo"].append({"coin": ten, "s": s, "e": m15[-1][4], "t": t + M15})
    st["nen"][ten] = t
    return tin


def mot_lan():
    st, loi = doc(), 0
    for ten, cf in COINS.items():
        try:
            k = cf["kraken"]
            m15, *lon = [nen(k, p) for p in (15, 60, 240, 1440)]
            # Lịch chạy có thể trễ, nên xử lý bù các nến 15m chưa xem
            chua = [i for i in range(len(m15) - BU_NEN, len(m15)) if m15[i][0] > st["nen"].get(ten, 0)]
            tin = []
            for i in chua if ten in st["nen"] else chua[-1:]:
                het = m15[i][0] + M15
                bo = [[r for r in x if r[0] + g <= het] for x, g in zip(lon, (3600, 14400, 86400))]
                tin += xu_ly(st, ten, cf, m15[:i + 1], *bo,
                             lambda t, p=cf["bitstamp"]: nen_doi_chieu(p, t))
            if tin:
                gui("\n\n".join(tin) + f"\n\nGiá {ten} mới nhất: {so(m15[-1][4])}")
        except Exception as e:
            loi += 1
            print(f"{ten}: lỗi {type(e).__name__}: {e}", file=sys.stderr)
    tuan = datetime.now(VN).strftime("%G-%V")
    if st["tuan"] and st["tuan"] != tuan:
        gui(bao_cao(st))
    st["tuan"] = tuan
    ghi(st)
    return loi


def main():
    if "--thu" in sys.argv:
        gui("✅ Bot cảnh báo BTC đã kết nối.")
    elif "--bao-cao" in sys.argv:
        gui(bao_cao(doc()))
    elif "--mot-lan" in sys.argv:
        sys.exit(1 if mot_lan() == len(COINS) else 0)
    else:
        while True:
            mot_lan()
            time.sleep(M15 - time.time() % M15 + 10)   # 10 giây sau khi nến 15m đóng


if __name__ == "__main__":
    main()
