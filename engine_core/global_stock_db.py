# -*- coding: utf-8 -*-
"""
GlobalStockDB: 全局股票形态数据库适配器
=========================================
把 BTC 镜像匹配系统接入全局 5 万+ 只股票日 K 线库。

数据源：btc_match_cache 下已处理好的 npz 缓存
  C:/Users/diaoli/WorkBuddy/2026-06-28-13-48-25/btc_match_cache/
  kline_history__<市场>_<代码>.csv.npz  (33,640 个文件)
每个 npz 含 opens/highs/lows/closes(1D float64)、dates、version/mtime/size。

接口目标：matcher.match() / match_np() 只需要 db.stocks 中每只股票有
  {"code","name","market","closes":[...]}，本适配器据此构造。

用法：
  from global_stock_db import GlobalStockDB
  db = GlobalStockDB(limit=3000)           # 加载前 3000 只（试点用）
  db = GlobalStockDB(markets=["US","HK"])  # 仅美股/港股
  print(db.size, db.codes()[:3])

注意：日 K 线 vs BTC 1h 时间尺度不同，但 matcher 用 z-score 只比形状，
故日线形态可直接作为 BTC 小时走势的「形状镜像」候选（vol_ratio 做波动率投影）。
"""
import os
import glob
import numpy as np

# 默认缓存目录（与现有 BTC 形态匹配系统共用同一份全局库）
# 部署到服务器时，用环境变量 BTC_MIRROR_CACHE_DIR 覆盖即可，无需改代码。
DEFAULT_CACHE = os.environ.get(
    "BTC_MIRROR_CACHE_DIR",
    r"C:/Users/diaoli/WorkBuddy/2026-06-28-13-48-25/btc_match_cache"
)


class GlobalStockDB:
    def __init__(self, cache_dir: str = DEFAULT_CACHE, limit: int = None,
                 markets: list = None, min_points: int = 121,
                 name_from_code: bool = True):
        """
        cache_dir : npz 缓存目录
        limit     : 最多加载前 N 只（按文件名排序），None=全部
        markets   : 仅加载指定市场前缀（如 ["US","HK"]），None=全部
        min_points: 序列最短长度（需 >= 2*N+1 才能做「前周期+后周期」匹配）
        """
        self.cache_dir = cache_dir
        self.name_from_code = name_from_code
        self.stocks = self._load(limit, markets, min_points)

    def _load(self, limit, markets, min_points):
        # 兼容两种命名：旧 kline_history__US_AAPL.csv.npz / 新 kline_2025__CN_000001.csv.npz
        pat = os.path.join(self.cache_dir, "*__*.npz")
        files = sorted(glob.glob(pat))
        if not files:
            raise RuntimeError(
                "未在 %s 找到 *__*.npz；请检查 BTC_MIRROR_CACHE_DIR / DEFAULT_CACHE 与文件名"
                % self.cache_dir)

        out = []
        mset = set(markets) if markets else None
        for fp in files:
            base = os.path.basename(fp)
            # 去后缀：*.csv.npz 或 *.npz
            if base.endswith(".csv.npz"):
                core = base[:-len(".csv.npz")]
            elif base.endswith(".npz"):
                core = base[:-len(".npz")]
            else:
                continue
            # 去掉 "kline_..." 前缀（到第一个 "__" 为止）：kline_2025__CN_000001 -> CN_000001
            rest = core.split("__", 1)[1] if "__" in core else core
            if "_" not in rest:
                continue
            market = rest.split("_", 1)[0]
            if mset and market not in mset:
                continue
            try:
                d = np.load(fp, allow_pickle=True)
                closes = d["closes"]
            except Exception:
                continue
            if closes is None or len(closes) < min_points:
                continue
            out.append({
                "code": rest,
                "name": rest,
                "market": market,
                "closes": np.asarray(closes, dtype=np.float64),
            })
            if limit and len(out) >= limit:
                break
        if out:
            sample = ", ".join(s["code"] for s in out[:5])
            print("[GlobalStockDB] 已加载 %d 只（前5: %s）" % (len(out), sample), flush=True)
        return out

    # ---------- 访问接口（与 StockDB 兼容） ----------
    def codes(self):
        return [s["code"] for s in self.stocks]

    def get(self, code):
        for s in self.stocks:
            if s["code"] == code:
                return s
        return None

    @property
    def size(self):
        return len(self.stocks)


if __name__ == "__main__":
    import time
    t0 = time.time()
    db = GlobalStockDB(limit=2000)
    print("加载 %d 只，耗时 %.1fs" % (db.size, time.time() - t0))
    s = db.stocks[0]
    print("首只:", s["code"], s["market"], "closes=", len(s["closes"]))
