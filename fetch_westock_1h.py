# -*- coding: utf-8 -*-
"""
fetch_westock_1h.py —— 生成「同频 1h」股票库 stock_db_1h.json（供独立面板「同频1h·westock」加载）

============================================================================
用途
----------------------------------------------------------------------------
独立面板 BTC_Stock_Mirror_Standalone.html 的「同频1h·westock」选项，需要一份
与 BTC 1h K 线**同频（1 小时一根）**的股票收盘价序列，做真正的同频镜像匹配。
本脚本产出与之兼容的 stock_db_1h.json（schema 与 stock_db.json 完全一致：
{"meta":{...}, "stocks":[{"code","name","market","closes":[...]}]}）。

============================================================================
两种用法
----------------------------------------------------------------------------
1) 真实 1h（推荐，需 westock-data MCP 已连接）
   - 在 Agent 会话里调用 westock-data 的行情/分时工具（例如按市场批量拉取 1h K 线），
     把每只股票的 1h 收盘价列表收集成 records=[(code,name,market,closes_1h), ...]，
     然后调用本模块的 build_stock_db_1h(records, "stock_db_1h.json") 写出文件。
   - 或直接准备一个中间 JSON（[{"code","name","market","closes":[...]}]），
     运行：python fetch_westock_1h.py --from-records records_1h.json
   - 在面板里切到「同频1h·westock」并选择生成的 stock_db_1h.json 即可。

2) 离线占位 Demo（当前 westock 未连通时的可测路径）
   - 从本地真实 53k npz 缓存（生产桥接同源真实日 K）抽 N 只，写 stock_db_1h.json，
     但 meta.frequency 明确标为 "1d-placeholder"（日线冒充 1h，仅用于验证加载器/匹配管线，
     **不代表真实同频**）。运行：
       python fetch_westock_1h.py --from-cache --out stock_db_1h.json --per-market 4
   - 待 westock 接通后，用上面的真实 1h 流程覆盖同名文件即可无缝切换。

============================================================================
注意
----------------------------------------------------------------------------
- 同频是核心：股票序列与 BTC 必须同一根轴（都 1h）。用日线冒充 1h 会破坏「同频」语义，
  仅作管线验证。真实优势需在 westock 接通后用真实 1h 分时重建。
"""
import os, sys, json, argparse

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DEFAULT = r"C:/Users/diaoli/WorkBuddy/2026-06-28-13-48-25/btc_match_cache"
# 与独立面板合成宇宙一致的市场集合，便于覆盖多市场
MARKETS = ["HK", "US", "JP", "UK", "SG", "DE", "FR", "BR", "CN", "TW"]


def build_stock_db_1h(records, out_path, frequency="1h", source="westock-data"):
    """records: list of dict(code,name,market,closes) 或 list of [code,name,market,closes]"""
    stocks = []
    for r in records:
        if isinstance(r, dict):
            code, name, market, closes = r["code"], r.get("name", ""), r.get("market", ""), r["closes"]
        else:
            code, name, market, closes = r[0], r[1], r[2], r[3]
        stocks.append({
            "code": str(code), "name": str(name), "market": str(market),
            "closes": [float(x) for x in closes],
        })
    meta = {
        "source": source,
        "frequency": frequency,          # 真实 1h；占位 demo 为 "1d-placeholder"
        "generated_by": "fetch_westock_1h.py",
        "n_stocks": len(stocks),
    }
    obj = {"meta": meta, "stocks": stocks}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    return obj


def from_cache(per_market=4, out_path="stock_db_1h.json", cache_dir=CACHE_DEFAULT, min_points=120):
    """离线占位：从真实 npz 日 K 抽 N 只，标为 1d-placeholder。"""
    try:
        import numpy as np
        import glob
    except Exception as e:
        print("缺少 numpy：", e); sys.exit(1)

    files = sorted(glob.glob(os.path.join(cache_dir, "*.npz")))
    print(f"缓存目录: {cache_dir}  共 {len(files)} 只")
    buckets = {m: [] for m in MARKETS}
    for fp in files:
        base = os.path.basename(fp)[:-4]          # 去 .npz
        if "__" not in base:
            continue
        # 形如 kline_2025__CN_000001.csv -> 市场在 __ 之后、.csv 之前
        code_raw = base.split("__", 1)[1].split(".")[0]   # CN_000001
        market = code_raw.split("_")[0]                    # CN
        if market in buckets:
            buckets[market].append(fp)
    for m in buckets:
        buckets[m] = buckets[m][:per_market] if buckets[m] else []

    stocks = []
    for m, fps in buckets.items():
        for fp in fps:
            try:
                d = np.load(fp, allow_pickle=True)
                closes = None
                for k in ("closes", "c", "close"):
                    if k in d.files:
                        closes = d[k]; break
                if closes is None:
                    continue
                closes = list(float(x) for x in closes[-min_points:])
                if len(closes) < 30:
                    continue
                stocks.append({"code": code_raw, "name": f"{m} 样本股",
                               "market": m, "closes": closes})
            except Exception:
                continue
    if not stocks:
        print("未抽到任何股票，检查缓存目录/格式"); sys.exit(1)
    build_stock_db_1h(stocks, out_path, frequency="1d-placeholder", source="npz-cache(daily-placeholder)")
    print(f"已写出(占位) {out_path}：{len(stocks)} 只，meta.frequency=1d-placeholder（日线冒充，仅验证管线）")


def from_records(in_json, out_path="stock_db_1h.json"):
    """从中间 JSON（[{code,name,market,closes}]）生成真实同频 1h 库。"""
    with open(in_json, "r", encoding="utf-8") as f:
        data = json.load(f)
    records = data if isinstance(data, list) else data.get("stocks", [])
    if not records:
        print("中间 JSON 无有效记录"); sys.exit(1)
    obj = build_stock_db_1h(records, out_path, frequency="1h", source="westock-data")
    print(f"已写出(真实1h) {out_path}：{obj['meta']['n_stocks']} 只，meta.frequency=1h")


def main():
    ap = argparse.ArgumentParser(description="生成同频1h股票库 stock_db_1h.json")
    ap.add_argument("--from-cache", action="store_true", help="离线占位：从 npz 日K抽样（标1d-placeholder）")
    ap.add_argument("--from-records", metavar="JSON", help="从 westock 拉取后的中间JSON生成真实1h库")
    ap.add_argument("--per-market", type=int, default=4)
    ap.add_argument("--cache-dir", default=CACHE_DEFAULT)
    ap.add_argument("--out", default="stock_db_1h.json")
    args = ap.parse_args()

    if args.from_records:
        from_records(args.from_records, args.out)
    elif args.from_cache:
        from_cache(args.per_market, args.out, args.cache_dir)
    else:
        print(__doc__)
        print("\n用法示例：")
        print("  真实1h: python fetch_westock_1h.py --from-records records_1h.json --out stock_db_1h.json")
        print("  占位demo: python fetch_westock_1h.py --from-cache --out stock_db_1h.json --per-market 4")


if __name__ == "__main__":
    main()
