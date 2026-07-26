# -*- coding: utf-8 -*-
"""
从本地真实 53k 股票宇宙（btc_match_cache npz）采样，生成 stock_db.json
=========================================================================
把独立面板内置的「合成 36 股」升级为「真实股票采样」。

设计要点
--------
- 沿用合成版 10 个市场（HK/US/JP/UK/SG/DE/FR/BR/CN/TW），每个市场采样若干只，
  凑成约 36 只，使升级后的面板在「市场结构」上与旧版一致、但数据是真实的。
- 每只取**最近 520 个日收盘价**（与合成版的 L=520 对齐），四舍五入 4 位。
- 仅加载被选中的 ~36 个 npz，绝不全量扫描 53k，秒级完成。
- 输出 stock_db.json，schema 与 stock_db.StockDB.load_json 完全兼容：
  {"stocks":[{"code","name","market","closes":[...]}], "meta":{...}}

运行
----
  python make_real_stock_db.py                 # 默认 10 市场 × 4 = 40（截到 36）
  python make_real_stock_db.py --per 3         # 每市场 3 只
  python make_real_stock_db.py --markets US,CN,HK --per 5
"""
import os
import sys
import json
import glob
import argparse
import datetime
import numpy as np

CACHE_DEFAULT = os.environ.get(
    "BTC_MIRROR_CACHE_DIR",
    r"C:/Users/diaoli/WorkBuddy/2026-06-28-13-48-25/btc_match_cache"
)

# 与合成版 buildStockDB 一致的市场顺序（保证升级后结构可对照）
DEFAULT_MARKETS = ["HK", "US", "JP", "UK", "SG", "DE", "FR", "BR", "CN", "TW"]
TARGET_N = 36          # 目标总数（与合成 36 对齐）
WIN_LEN = 520          # 与合成版 L=520 对齐
MIN_POINTS = 200       # 单只最短序列要求
PER_DEFAULT = 4        # 每市场默认采样数（10×4=40，截到 36）


def parse_code(base):
    """kline_2025__CN_000001.csv.npz -> ('CN_000001','CN')"""
    if base.endswith(".csv.npz"):
        core = base[:-len(".csv.npz")]
    elif base.endswith(".npz"):
        core = base[:-len(".npz")]
    else:
        return None, None
    rest = core.split("__", 1)[1] if "__" in core else core
    if "_" not in rest:
        return None, None
    market = rest.split("_", 1)[0]
    return rest, market


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache-dir", default=CACHE_DEFAULT)
    ap.add_argument("--markets", default=",".join(DEFAULT_MARKETS),
                    help="逗号分隔市场前缀，默认沿用合成 10 市场")
    ap.add_argument("--per", type=int, default=PER_DEFAULT,
                    help="每个市场最多采样几只")
    ap.add_argument("--target", type=int, default=TARGET_N)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "stock_db.json"))
    args = ap.parse_args()

    markets = [m.strip().upper() for m in args.markets.split(",") if m.strip()]
    files = sorted(glob.glob(os.path.join(args.cache_dir, "*__*.npz")))
    if not files:
        print("[ERR] 未在 %s 找到 *__*.npz" % args.cache_dir, file=sys.stderr)
        sys.exit(1)

    # 按市场分组（只收集路径，先不加载 npz）
    by_mkt = {m: [] for m in markets}
    for fp in files:
        code, mkt = parse_code(os.path.basename(fp))
        if mkt in by_mkt:
            by_mkt[mkt].append(fp)

    stocks = []
    for mkt in markets:
        paths = by_mkt.get(mkt, [])
        if not paths:
            print("[warn] 市场 %s 无可用文件，跳过" % mkt)
            continue
        taken = 0
        for fp in paths:
            if taken >= args.per or len(stocks) >= args.target:
                break
            try:
                d = np.load(fp, allow_pickle=True)
                closes = np.asarray(d["closes"], dtype=np.float64)
            except Exception:
                continue
            if closes is None or len(closes) < MIN_POINTS:
                continue
            seq = closes[-WIN_LEN:] if len(closes) > WIN_LEN else closes
            seq = [round(float(x), 4) for x in seq]
            code = os.path.basename(fp).split("__", 1)[1].split(".npz")[0].replace(".csv", "")
            stocks.append({
                "code": code,
                "name": code,
                "market": mkt,
                "closes": seq,
            })
            taken += 1
        if len(stocks) >= args.target:
            break

    if not stocks:
        print("[ERR] 未能采样到任何股票，请检查 --markets / --cache-dir", file=sys.stderr)
        sys.exit(1)

    meta = {
        "source": "real_53k_universe",
        "cache_dir": args.cache_dir,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "markets": markets,
        "per_market": args.per,
        "n_stocks": len(stocks),
        "win_len": WIN_LEN,
        "note": "真实股票日K线采样，最近 %d 个收盘价；替代合成 36 股" % WIN_LEN,
    }
    out = {"stocks": stocks, "meta": meta}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)

    # 统计
    from collections import Counter
    cnt = Counter(s["market"] for s in stocks)
    print("[ok] 已生成 %s" % args.out)
    print("     共 %d 只真实股票，按市场分布：%s" % (len(stocks), dict(cnt)))
    print("     样例代码：%s" % ", ".join(s["code"] for s in stocks[:6]))


if __name__ == "__main__":
    main()
