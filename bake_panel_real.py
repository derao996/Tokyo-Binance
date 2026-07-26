# -*- coding: utf-8 -*-
"""
把真实股票采样烘焙进独立面板 BTC_Stock_Mirror_Standalone.html
=============================================================
幂等脚本：可重复运行。
- 读取 stock_db.json（真实 36 只），注入为 REAL_STOCK_DB 常量
- 新增 loadStockDB()：真实优先，缺失/失败时回退 buildStockDB() 合成库
- 引擎初始化由 buildStockDB() 改为 loadStockDB()
- 头部新增「数据」徽标，实时显示 真实53k采样 / 合成36
"""
import os
import json

HERE = os.path.dirname(os.path.abspath(__file__))
HTML = os.path.join(HERE, "BTC_Stock_Mirror_Standalone.html")
JSON = os.path.join(HERE, "stock_db.json")

START = "/*__REALDB_START__*/"
END = "/*__REALDB_END__*/"
ANCHOR = "/* ==================== matcher.py 移植 ==================== */"


def inject_block(text, content):
    """在 START/END 标记间放入 content；首次则插入到 ANCHOR 之前。"""
    if START in text and END in text:
        pre = text.split(START, 1)[0]
        post = text.split(END, 1)[1]
        return pre + START + "\n" + content + "\n" + END + post
    if ANCHOR in text:
        return text.replace(ANCHOR, START + "\n" + content + "\n" + END + "\n\n" + ANCHOR)
    raise RuntimeError("找不到注入锚点 %s" % ANCHOR)


def main():
    stocks = json.load(open(JSON, encoding="utf-8"))["stocks"]
    js_data = json.dumps(stocks, ensure_ascii=False, separators=(",", ":"))

    block = (
        "const REAL_STOCK_DB = %s;\n"
        "function loadStockDB(){\n"
        "  let src='synthetic', db=null;\n"
        "  try{ if(Array.isArray(REAL_STOCK_DB)&&REAL_STOCK_DB.length){\n"
        "    db={stocks:REAL_STOCK_DB, size:REAL_STOCK_DB.length}; src='real';\n"
        "  } }catch(e){ db=null; }\n"
        "  if(!db){ db=buildStockDB(); src='synthetic'; }\n"
        "  window.DATA_SOURCE=src;\n"
        "  const el=document.getElementById('dsBadge');\n"
        "  if(el){ el.textContent='数据: '+(src==='real'?'真实53k采样':'合成36');\n"
        "          el.style.color=src==='real'?'#3fb950':'#d29922'; }\n"
        "  return db;\n"
        "}\n"
    ) % js_data

    html = open(HTML, encoding="utf-8").read()

    # 1) 注入 REAL_STOCK_DB + loadStockDB
    html = inject_block(html, block)

    # 2) 引擎初始化改用 loadStockDB
    html = html.replace("this.db=buildStockDB();", "this.db=loadStockDB();")

    # 3) 头部新增 dsBadge
    if 'id="dsBadge"' not in html:
        html = html.replace(
            '<span class="badge" id="runBadge">未启动</span>',
            '<span class="badge" id="runBadge">未启动</span>\n  <span class="badge" id="dsBadge">数据: --</span>'
        )

    # 4) update() 同步数据源徽标
    if "dsBadge" not in html:
        anchor_line = "$('runBadge').className='badge '+(s.running?'paper':'');"
        ds_code = (
            "\n  const dsb=$('dsBadge'); if(dsb){ const ds=window.DATA_SOURCE||'synthetic';"
            " dsb.textContent='数据: '+(ds==='real'?'真实53k采样':'合成36');"
            " dsb.style.color=ds==='real'?'#3fb950':'#d29922'; }"
        )
        if anchor_line in html:
            html = html.replace(anchor_line, anchor_line + ds_code)

    open(HTML, "w", encoding="utf-8").write(html)
    print("[ok] 已烘焙真实数据进面板：%d 只真实股票" % len(stocks))
    print("     REAL_STOCK_DB 注入：%s" % (START in html and END in html))
    print("     初始化改为 loadStockDB：%s" % ("this.db=loadStockDB();" in html))
    print("     数据源徽标 dsBadge：%s" % ('id="dsBadge"' in html))


if __name__ == "__main__":
    main()
