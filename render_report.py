# -*- coding: utf-8 -*-
"""
把 best_params_result.json 渲染成自包含 HTML 仪表盘（数据内联，无外部依赖）。
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "best_params_result.json")
OUT = os.path.join(HERE, "best_params_report.html")

with open(SRC, "r", encoding="utf-8") as f:
    R = json.load(f)

DATA_JSON = json.dumps(R, ensure_ascii=False)

HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>纸面测试 · 最佳参数寻优报告</title>
<style>
  :root{
    --bg:#0e1117; --panel:#161b22; --panel2:#1c232c; --border:#2a313c;
    --text:#e6edf3; --muted:#8b949e; --blue:#388bfd; --orange:#f0883e;
    --green:#3fb950; --red:#f85149; --yellow:#d29922; --purple:#a371f7;
  }
  *{box-sizing:border-box;margin:0;padding:0}
  body{background:var(--bg);color:var(--text);font-family:"Segoe UI","Microsoft YaHei",system-ui,sans-serif;line-height:1.6;padding:28px 20px 60px}
  .wrap{max-width:1120px;margin:0 auto}
  h1{font-size:26px;font-weight:700;letter-spacing:.5px}
  h2{font-size:18px;margin:30px 0 14px;padding-left:11px;border-left:4px solid var(--orange)}
  .sub{color:var(--muted);font-size:13px;margin-top:6px}
  .grid{display:grid;gap:16px}
  .g3{grid-template-columns:repeat(3,1fr)}
  .g4{grid-template-columns:repeat(4,1fr)}
  @media(max-width:840px){.g3,.g4{grid-template-columns:1fr 1fr}}
  .card{background:var(--panel);border:1px solid var(--border);border-radius:12px;padding:18px}
  .card.hl{border-color:var(--orange);box-shadow:0 0 0 1px rgba(240,136,62,.25)}
  .tag{display:inline-block;font-size:11px;padding:2px 9px;border-radius:20px;font-weight:600}
  .tag.best{background:rgba(240,136,62,.15);color:var(--orange);border:1px solid rgba(240,136,62,.4)}
  .tag.risk{background:rgba(163,113,247,.15);color:var(--purple);border:1px solid rgba(163,113,247,.4)}
  .tag.base{background:rgba(139,148,158,.15);color:var(--muted);border:1px solid var(--border)}
  .bignet{font-size:32px;font-weight:800;margin:8px 0 2px}
  .pos{color:var(--red)} .neg{color:var(--green)}
  .kv{display:flex;justify-content:space-between;font-size:13px;padding:3px 0;border-bottom:1px dashed rgba(255,255,255,.05)}
  .kv .k{color:var(--muted)} .kv .v{font-weight:600}
  .params{margin-top:12px;display:grid;grid-template-columns:1fr 1fr;gap:6px 14px}
  .p{display:flex;justify-content:space-between;font-size:12.5px;background:var(--panel2);padding:6px 10px;border-radius:7px}
  .p .pn{color:var(--muted)} .p .pv{font-weight:700;color:var(--orange)}
  table{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:6px}
  th,td{padding:8px 9px;text-align:right;border-bottom:1px solid var(--border);white-space:nowrap}
  th{color:var(--muted);font-weight:600;font-size:11.5px;position:sticky;top:0;background:var(--panel)}
  td:first-child,th:first-child{text-align:left}
  tr:hover td{background:rgba(255,255,255,.02)}
  .rowbest td{background:rgba(240,136,62,.08)}
  .tblwrap{overflow-x:auto;background:var(--panel);border:1px solid var(--border);border-radius:12px;padding:14px}
  canvas{width:100%;height:280px;display:block}
  .note{background:rgba(210,153,34,.08);border:1px solid rgba(210,153,34,.3);border-radius:10px;padding:14px 16px;font-size:13px;color:#d9c48a;margin-top:14px}
  .note b{color:var(--yellow)}
  .barrow{display:flex;align-items:center;gap:10px;margin:5px 0;font-size:12.5px}
  .barrow .lb{width:110px;color:var(--muted);text-align:right}
  .barrow .track{flex:1;background:var(--panel2);border-radius:5px;height:20px;position:relative;overflow:hidden}
  .barrow .fill{height:100%;border-radius:5px}
  .barrow .vl{width:120px;font-weight:600}
  .legend{display:flex;gap:18px;font-size:12px;color:var(--muted);margin:6px 0 2px}
  .dot{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:middle}
  .foot{color:var(--muted);font-size:12px;margin-top:34px;text-align:center}
</style>
</head>
<body>
<div class="wrap">
  <h1>🎯 纸面测试 · 最佳参数自动寻优报告</h1>
  <div class="sub" id="subline"></div>

  <h2>推荐参数一览</h2>
  <div class="grid g3" id="cards"></div>

  <h2>三方对比 · 关键指标</h2>
  <div class="tblwrap"><table id="cmp"></table></div>

  <h2>净收益最优组合 · 权益曲线</h2>
  <div class="card"><canvas id="eq"></canvas>
    <div class="legend">
      <span><span class="dot" style="background:var(--orange)"></span>净收益最优</span>
      <span><span class="dot" style="background:var(--muted)"></span>当前默认</span>
    </div>
  </div>

  <h2>单因子敏感性分析</h2>
  <div class="sub" style="margin-bottom:10px">其余参数固定为「净收益最优」，只改动单个维度，观察净收益边际变化（红=盈利，绿=亏损，中国习惯）。</div>
  <div class="grid g4" id="sens"></div>

  <h2>Top 10 组合（按净收益）</h2>
  <div class="tblwrap"><table id="top"></table></div>

  <div class="note" id="caveat"></div>

  <div class="foot">形态镜像策略 · 参数寻优引擎 · 忠实复刻纸面 PAPER 开平仓逻辑（硬止损/SBD/跟踪止盈/跟涨止损/周期强平）</div>
</div>

<script>
const R = __DATA__;
const money = v => (v>=0?'+':'') + v.toFixed(2) + 'u';
const cls = v => v>=0?'pos':'neg';   // 中国习惯：正=红(pos) 负=绿(neg)

// ---- 顶部信息 ----
const m = R.meta||{};
document.getElementById('subline').innerHTML =
  `生成时间 ${R.generated_at} ｜ 数据源 ${m.btc_source||'-'}（${m.btc_len||'-'} 根 1h，${(m.btc_first||0).toFixed(0)}→${(m.btc_last||0).toFixed(0)}）`+
  ` ｜ 股票宇宙 ${m.db_size||'-'} 只 ｜ 网格 ${R.grid_size} 组合 ｜ 固定 ${R.fixed.leverage}X × ${R.fixed.notional}u，持仓上限 ${R.fixed.H}h ｜ 样本量护栏 ≥${R.min_trades_guard} 笔`;

// ---- 参数中文名 ----
const PN = {min_corr:'开仓门槛 min_corr', sl_pct:'硬止损 %', tp_pct:'止盈激活 %',
            T:'SBD 乘数 T', trail_dist:'跟踪距离 ×σ', trailing:'移动跟踪', use_ratchet:'跟涨止损',
            ratchet_pct:'跟涨回撤 %'};
const PV = (k,v)=>{
  if(k==='trailing') return v?'开':'关';
  if(k==='use_ratchet') return v?'开':'关';
  return v;
};
const PORDER = ['min_corr','sl_pct','tp_pct','T','trail_dist','use_ratchet','ratchet_pct','trailing'];

function paramGrid(cfg){
  return '<div class="params">'+PORDER.filter(k=>k in cfg).map(k=>
    `<div class="p"><span class="pn">${PN[k]}</span><span class="pv">${PV(k,cfg[k])}</span></div>`).join('')+'</div>';
}
function statCard(r, tagHtml){
  if(!r){return `<div class="card">${tagHtml}<div class="sub" style="margin-top:12px">无满足样本量的组合</div></div>`;}
  const hl = tagHtml.includes('best')?' hl':'';
  return `<div class="card${hl}">${tagHtml}
    <div class="bignet ${cls(r.total_net)}">${money(r.total_net)}</div>
    <div class="sub">${r.n_trades} 笔 ｜ 单笔均净 ${money(r.mean_net)}</div>
    <div style="margin-top:10px">
      <div class="kv"><span class="k">胜率</span><span class="v">${r.winrate_pct}%</span></div>
      <div class="kv"><span class="k">方向准确率</span><span class="v">${r.dir_acc_pct}%</span></div>
      <div class="kv"><span class="k">最大回撤</span><span class="v neg">-${r.max_dd}u</span></div>
      <div class="kv"><span class="k">盈亏比 PF</span><span class="v">${r.profit_factor}</span></div>
      <div class="kv"><span class="k">夏普式(均净/波动)</span><span class="v">${r.sharpe}</span></div>
    </div>
    ${paramGrid(r.cfg)}</div>`;
}
document.getElementById('cards').innerHTML =
  statCard(R.best_by_net, '<span class="tag best">★ 净收益最优（推荐）</span>')+
  statCard(R.best_risk_adjusted, '<span class="tag risk">◆ 风险调整最优</span>')+
  statCard(R.default, '<span class="tag base">当前面板默认</span>');

// ---- 对比表 ----
function cmpTable(){
  const cols = [['指标',''],['当前默认','default'],['净收益最优','best_by_net'],['风险调整最优','best_risk_adjusted']];
  const rows = [
    ['净收益(u)', r=>money(r.total_net), true],
    ['开仓笔数', r=>r.n_trades],
    ['单笔均净(u)', r=>money(r.mean_net), true],
    ['胜率(%)', r=>r.winrate_pct],
    ['方向准确率(%)', r=>r.dir_acc_pct],
    ['最大回撤(u)', r=>'-'+r.max_dd],
    ['盈亏比 PF', r=>r.profit_factor],
    ['夏普式', r=>r.sharpe],
  ];
  const P = ['min_corr','sl_pct','tp_pct','T','trail_dist','use_ratchet','ratchet_pct'];
  let h = '<tr>'+cols.map(c=>`<th>${c[0]}</th>`).join('')+'</tr>';
  for(const [name,fn,color] of rows){
    h += '<tr><td>'+name+'</td>'+cols.slice(1).map(c=>{
      const r=R[c[1]]; if(!r) return '<td>-</td>';
      const v=fn(r); const cc=color?(' class="'+cls(r.total_net)+'"'):'';
      return `<td${cc}>${v}</td>`;
    }).join('')+'</tr>';
  }
  for(const k of P){
    h += '<tr><td style="color:var(--muted)">'+PN[k]+'</td>'+cols.slice(1).map(c=>{
      const r=R[c[1]]; if(!r||!r.cfg) return '<td>-</td>';
      return `<td>${PV(k,r.cfg[k])}</td>`;
    }).join('')+'</tr>';
  }
  return h;
}
document.getElementById('cmp').innerHTML = cmpTable();

// ---- Top10 ----
function topTable(){
  const P=['min_corr','sl_pct','tp_pct','T','trail_dist','use_ratchet'];
  let h='<tr><th>#</th><th>净收益</th><th>笔数</th><th>均净</th><th>胜率%</th><th>方向%</th><th>回撤</th><th>PF</th>'
       +P.map(k=>`<th>${PN[k]}</th>`).join('')+'</tr>';
  (R.top10_by_net||[]).forEach((r,i)=>{
    h+=`<tr class="${i===0?'rowbest':''}"><td>${i+1}</td>`+
       `<td class="${cls(r.total_net)}">${money(r.total_net)}</td>`+
       `<td>${r.n_trades}</td><td>${money(r.mean_net)}</td><td>${r.winrate_pct}</td>`+
       `<td>${r.dir_acc_pct}</td><td>-${r.max_dd}</td><td>${r.profit_factor}</td>`+
       P.map(k=>`<td>${PV(k,r.cfg[k])}</td>`).join('')+'</tr>';
  });
  return h;
}
document.getElementById('top').innerHTML = topTable();

// ---- 敏感性 ----
function sensCards(){
  const S=R.sensitivity||{}; let html='';
  for(const factor of Object.keys(S)){
    const rows=S[factor];
    const mx=Math.max(1,...rows.map(r=>Math.abs(r.total_net)));
    let bars=rows.map(r=>{
      const w=Math.max(3,Math.abs(r.total_net)/mx*100);
      const col=r.total_net>=0?'var(--red)':'var(--green)';
      return `<div class="barrow"><div class="lb">${PV(factor,r.value)}</div>
        <div class="track"><div class="fill" style="width:${w}%;background:${col}"></div></div>
        <div class="vl ${cls(r.total_net)}">${money(r.total_net)} <span style="color:var(--muted);font-weight:400">·${r.n_trades}笔</span></div></div>`;
    }).join('');
    html+=`<div class="card" style="grid-column:span 2"><div style="font-weight:600;margin-bottom:8px">${PN[factor]||factor}</div>${bars}</div>`;
  }
  return html;
}
document.getElementById('sens').innerHTML = sensCards();

// ---- 权益曲线 ----
function drawEquity(){
  const cv=document.getElementById('eq');
  const dpr=window.devicePixelRatio||1;
  const W=cv.clientWidth, H=280;
  cv.width=W*dpr; cv.height=H*dpr;
  const ctx=cv.getContext('2d'); ctx.scale(dpr,dpr);
  const a=(R.best_by_net&&R.best_by_net.curve)||[];
  const b=(R.default&&R.default.curve)||[];
  const all=a.concat(b); if(!all.length){ctx.fillStyle='#8b949e';ctx.fillText('无曲线数据',20,30);return;}
  let mn=Math.min(0,...all), mx=Math.max(0,...all); if(mx===mn)mx=mn+1;
  const pad=36, plotW=W-pad*2, plotH=H-pad*1.4;
  const X=i=>pad+ (a.length>1? i/(Math.max(a.length,b.length)-1)*plotW : 0);
  const Y=v=>pad*0.5 + (mx-v)/(mx-mn)*plotH;
  // 网格 + 0 线
  ctx.strokeStyle='rgba(255,255,255,.06)'; ctx.lineWidth=1;
  for(let g=0;g<=4;g++){const y=pad*0.5+g/4*plotH;ctx.beginPath();ctx.moveTo(pad,y);ctx.lineTo(W-pad,y);ctx.stroke();
    ctx.fillStyle='#8b949e';ctx.font='11px sans-serif';ctx.textAlign='right';
    ctx.fillText((mx-(mx-mn)*g/4).toFixed(0)+'u',pad-6,y+3);}
  const y0=Y(0); ctx.strokeStyle='rgba(139,148,158,.5)';ctx.setLineDash([4,4]);
  ctx.beginPath();ctx.moveTo(pad,y0);ctx.lineTo(W-pad,y0);ctx.stroke();ctx.setLineDash([]);
  function line(arr,color,wd){if(arr.length<2)return;ctx.strokeStyle=color;ctx.lineWidth=wd;ctx.beginPath();
    arr.forEach((v,i)=>{const x=pad+i/(arr.length-1)*plotW,y=Y(v);i?ctx.lineTo(x,y):ctx.moveTo(x,y);});ctx.stroke();}
  line(b,'#8b949e',1.6);
  line(a,'#f0883e',2.4);
}
drawEquity();
window.addEventListener('resize',drawEquity);

// ---- 提示 ----
document.getElementById('caveat').innerHTML =
  '<b>方法与口径</b>：本报告用<b>真实 BTC 1h</b> + <b>真实股票宇宙</b>，忠实复刻纸面 PAPER 引擎的逐根开平仓判定'+
  '（peak→跟涨止损→硬止损→SBD 共识清盘→移动跟踪止盈→周期强平），匹配器只跑两遍生成候选后对退出/过滤参数做全网格扫描。'+
  '「周期强平」在 1h 数据上以最大持仓 '+R.fixed.H+' 根 K 线近似；杠杆/仓位固定 '+R.fixed.leverage+'X×'+R.fixed.notional+'u。'+
  '绝对数值会随数据窗口与持仓上限变化，请以<b>相对排名与参数方向</b>为准，并在面板 PAPER 模式二次验证后再考虑实盘。';
</script>
</body>
</html>
"""

html = HTML.replace("__DATA__", DATA_JSON)
with open(OUT, "w", encoding="utf-8") as f:
    f.write(html)
print("[report] 已生成:", OUT)
