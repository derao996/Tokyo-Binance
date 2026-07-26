# -*- coding: utf-8 -*-
"""
JsonStockDB: 从 JSON 文件加载「同频」股票宇宙（如 westock 1h 生成的 stock_db_1h.json），
使其与 GlobalStockDB 接口（db.stocks 每只含 code/name/market/closes）兼容，
供 MatrixMatcher / matcher 直接复用。
"""
import json
import numpy as np


class JsonStockDB:
    def __init__(self, path, min_points=61, name_from_code=True):
        """
        path       : JSON 文件（结构：{"meta": {...}, "stocks": [{code,name,market,closes}]}
                     或直接的 stocks 数组）。
        min_points : 序列最短长度（需 >= 2*N+1 才能做前/后周期匹配）。
        """
        self.path = path
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        stocks_raw = d["stocks"] if isinstance(d, dict) and "stocks" in d else d
        self.meta = d.get("meta") if isinstance(d, dict) else None
        out = []
        for s in stocks_raw:
            c = np.asarray(s["closes"], dtype=np.float64)
            if c.shape[0] < min_points:
                continue
            out.append({
                "code": s.get("code"),
                "name": s.get("name", s.get("code")),
                "market": s.get("market", "?"),
                "closes": c,
            })
        self.stocks = out

    def codes(self):
        return [s["code"] for s in self.stocks]

    @property
    def size(self):
        return len(self.stocks)
