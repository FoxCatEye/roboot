# -*- coding: utf-8 -*-
"""生成 4 套高保真科幻风界面原型（HTML），并用 Edge 无头截图转 PNG。"""
import os
import subprocess

OUT = os.path.dirname(os.path.abspath(__file__))
os.makedirs(OUT, exist_ok=True)

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

# 公共 HTML 骨架（同一界面，主题 CSS 不同）
TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<style>
__CSS__
</style></head><body>
<div class="scan"></div>
<header class="top">
  <div class="brand"><span class="mark">&#9670;</span> 回放脚本生成器 <span class="ver">v1.4.1</span></div>
  <div class="hud">
    <span class="stat"><i class="dot"></i>3 台模拟器在线</span>
    <span class="stat">模板 43</span>
    <span class="stat">目标 192.168.31.227</span>
  </div>
</header>

<main class="wrap">
  <section class="panel left">
    <div class="panel-head"><span class="h">脚本参数</span><span class="line"></span></div>
    <div class="field">
      <label>脚本名称</label>
      <div class="input">回放_10003208</div>
    </div>
    <div class="field">
      <label>脚本类型</label>
      <div class="seg">
        <span class="seg-item">普通脚本</span>
        <span class="seg-item">通用脚本</span>
        <span class="seg-item on">回放脚本</span>
      </div>
    </div>
    <div class="row">
      <div class="field"><label>回放码</label><div class="input">10003208</div></div>
      <div class="field"><label>服务器</label><div class="input sel">测试服 <b>&#9662;</b></div></div>
    </div>
    <div class="row">
      <div class="field"><label>游戏</label><div class="input sel">麻将 <b>&#9662;</b></div></div>
      <div class="field"><label>提交服务器</label><div class="input sel">192.168.31.227 <b>&#9662;</b></div></div>
    </div>
    <div class="field">
      <label>操作描述 <em>回放分析自动填入</em></label>
      <div class="textarea">
        <span class="c">#003</span> step=1 座位1 七三七 出牌 7筒<br>
        <span class="c">#004</span> step=2 座位0 啊士大夫 摸牌 6条<br>
        <span class="c">#005</span> step=2 座位0 啊士大夫 出牌 9条<br>
        <span class="c">#012</span> step=5 座位0 啊士大夫 胡 炮胡 1筒
      </div>
    </div>
    <div class="actions"><button class="btn ghost">另存为</button><button class="btn primary">&#9654; 生成脚本</button></div>
  </section>

  <section class="panel right">
    <div class="panel-head"><span class="h">步骤预览</span><span class="badge">13</span><span class="line"></span></div>
    <table>
      <thead><tr><th>#</th><th>动作</th><th>描述</th><th>模板</th><th>等待</th><th>模拟器</th></tr></thead>
      <tbody>
        <tr><td>1</td><td><span class="tag t-deal">deal_cards</span></td><td>按回放牌库调配本局牌局</td><td>201300</td><td>0</td><td>&mdash;</td></tr>
        <tr><td>2</td><td><span class="tag t-bind">bind_role</span></td><td>识别庄家 / 闲家所在模拟器并绑定</td><td>庄 &rarr; 闲1</td><td>1</td><td>all</td></tr>
        <tr><td>3</td><td><span class="tag t-touch">touch</span></td><td>「庄」出牌 7筒</td><td>7tong</td><td>1</td><td>@庄</td></tr>
        <tr><td>4</td><td><span class="tag t-draw">draw_card</span></td><td>「闲1」摸牌 8条 · 摸牌区域识别</td><td>8tiao</td><td>1</td><td>@闲1</td></tr>
        <tr><td>5</td><td><span class="tag t-touch">touch</span></td><td>「闲1」出牌 8条</td><td>8tiao</td><td>1</td><td>@闲1</td></tr>
        <tr><td>6</td><td><span class="tag t-draw">draw_card</span></td><td>「庄」摸牌 3筒 · 摸牌区域识别</td><td>3tong</td><td>1</td><td>@庄</td></tr>
        <tr><td>7</td><td><span class="tag t-touch">touch</span></td><td>「庄」出牌 3筒</td><td>3tong</td><td>1</td><td>@庄</td></tr>
      </tbody>
    </table>
    <div class="panel-head sub"><span class="h">JSON</span><span class="muted">可编辑</span><span class="line"></span></div>
    <pre class="json">{
  <span class="k">"name"</span>: <span class="s">"回放_10003208"</span>,
  <span class="k">"script_type"</span>: <span class="s">"replay"</span>,
  <span class="k">"steps"</span>: [
    { <span class="k">"action"</span>: <span class="s">"deal_cards"</span>, <span class="k">"note"</span>: <span class="s">"调配本局牌局"</span> },
    { <span class="k">"action"</span>: <span class="s">"bind_role"</span>, <span class="k">"roles"</span>: [<span class="s">"庄"</span>, <span class="s">"闲1"</span>] },
    { <span class="k">"action"</span>: <span class="s">"touch"</span>, <span class="k">"template"</span>: <span class="s">"7tong"</span>, <span class="k">"emulator_index"</span>: <span class="s">"@庄"</span> }
  ]
}</pre>
  </section>
</main>

<footer class="foot">
  <span>STATE <b class="idle">IDLE</b></span><span class="sep"></span>
  <span>REPLAY 10003208 · 四川血战2人</span><span class="sep"></span>
  <span class="muted">v1.4.1</span>
</footer>
</body></html>"""

# ---- 主题 CSS ----
def css(theme):
    if theme == "cyber":
        return """
*{margin:0;padding:0;box-sizing:border-box}
body{background:radial-gradient(1200px 700px at 20% -10%,#16133a 0%,#0b0b14 45%,#05050a 100%);color:#dfe6f5;
 font-family:"Segoe UI","Microsoft YaHei",sans-serif;height:100vh;display:flex;flex-direction:column;overflow:hidden}
.scan{position:fixed;inset:0;pointer-events:none;opacity:.5;
 background:repeating-linear-gradient(0deg,transparent 0 2px,rgba(0,240,255,.025) 2px 3px)}
.top{display:flex;justify-content:space-between;align-items:center;padding:18px 34px 14px}
.brand{font-size:19px;font-weight:600;letter-spacing:1px;color:#9df6ff;text-shadow:0 0 18px rgba(0,240,255,.55)}
.mark{color:#ff2d78;text-shadow:0 0 14px #ff2d78;font-size:16px}
.ver{font-size:12px;color:#ff2d78;border:1px solid rgba(255,45,120,.5);border-radius:10px;padding:1px 8px;margin-left:8px;text-shadow:none}
.hud{display:flex;gap:22px;font-size:12.5px;color:#8be9ff}
.stat{display:flex;align-items:center;gap:7px;opacity:.85}
.dot{width:8px;height:8px;border-radius:50%;background:#00ff9c;box-shadow:0 0 10px #00ff9c;animation:p 2s infinite}
@keyframes p{0%,100%{opacity:1}50%{opacity:.35}}
.wrap{flex:1;display:grid;grid-template-columns:400px 1fr;gap:18px;padding:4px 34px 14px;min-height:0}
.panel{background:rgba(13,16,30,.62);border:1px solid rgba(0,240,255,.22);border-radius:14px;
 backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);padding:20px 22px;overflow:hidden;
 box-shadow:0 0 0 1px rgba(0,240,255,.05),0 20px 50px rgba(0,0,0,.5)}
.panel.left{display:flex;flex-direction:column;gap:13px}
.panel-head{display:flex;align-items:center;gap:10px;margin-bottom:14px}
.panel-head .h{font-size:14px;font-weight:600;letter-spacing:3px;color:#9df6ff;text-shadow:0 0 12px rgba(0,240,255,.5)}
.panel-head .line{flex:1;height:1px;background:linear-gradient(90deg,rgba(0,240,255,.5),transparent)}
.panel-head.sub{margin-top:16px;margin-bottom:8px}
.badge{font-size:11px;color:#ff2d78;border:1px solid rgba(255,45,120,.5);border-radius:10px;padding:1px 9px}
.muted{color:#5b6b8c;font-size:11px;letter-spacing:0}
.field{display:flex;align-items:center;gap:10px}
.field label{width:76px;font-size:12px;color:#7f9fd4;letter-spacing:1px;flex-shrink:0}
.field label em{display:block;font-style:normal;color:#4a5a78;font-size:10px;letter-spacing:0}
.input{flex:1;height:32px;background:rgba(8,10,20,.7);border:1px solid rgba(0,240,255,.18);border-radius:8px;
 padding:0 12px;font-size:13px;display:flex;align-items:center;color:#c9e8ff;font-family:"Consolas",monospace}
.input.sel{justify-content:space-between}
.input.sel b{font-size:10px;color:#00f0ff;opacity:.7}
.row{display:flex;gap:10px}
.row .field{flex:1}
.seg{flex:1;display:flex;gap:6px}
.seg-item{flex:1;text-align:center;font-size:12px;padding:6px 0;border-radius:7px;border:1px solid rgba(0,240,255,.15);color:#5f7ea6}
.seg-item.on{background:linear-gradient(135deg,rgba(0,240,255,.22),rgba(255,45,120,.18));border-color:rgba(0,240,255,.6);color:#9df6ff;box-shadow:0 0 14px rgba(0,240,255,.25)}
.textarea{flex:1;min-height:92px;background:rgba(8,10,20,.7);border:1px solid rgba(0,240,255,.18);border-radius:8px;
 padding:10px 12px;font-size:12px;line-height:1.75;color:#7e9cc2;font-family:"Consolas",monospace}
.textarea .c{color:#ff2d78;opacity:.85}
.actions{display:flex;justify-content:flex-end;gap:10px;margin-top:auto}
.btn{height:34px;padding:0 20px;border-radius:8px;font-size:13px;border:1px solid rgba(0,240,255,.3);background:transparent;color:#8be9ff;cursor:pointer}
.btn.primary{background:linear-gradient(135deg,#00e5ff,#ff2d78);border:none;color:#fff;font-weight:600;box-shadow:0 0 20px rgba(0,229,255,.4)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;padding:9px 10px;font-size:11px;letter-spacing:1px;color:#5f8bc0;border-bottom:1px solid rgba(0,240,255,.15)}
td{padding:9px 10px;border-bottom:1px solid rgba(0,240,255,.07);color:#a9c4e8}
td:first-child{color:#00f0ff;font-family:"Consolas",monospace}
.tag{font-size:10.5px;padding:2px 8px;border-radius:5px;font-family:"Consolas",monospace;letter-spacing:.5px}
.t-deal{background:rgba(255,45,120,.15);color:#ff6b9d;border:1px solid rgba(255,45,120,.4)}
.t-bind{background:rgba(0,255,156,.12);color:#3dffb8;border:1px solid rgba(0,255,156,.35)}
.t-touch{background:rgba(255,214,0,.12);color:#ffd76b;border:1px solid rgba(255,214,0,.35)}
.t-draw{background:rgba(0,240,255,.12);color:#6ff0ff;border:1px solid rgba(0,240,255,.35)}
.json{background:rgba(8,10,20,.7);border:1px solid rgba(0,240,255,.14);border-radius:10px;padding:14px 16px;
 font-family:"Consolas",monospace;font-size:12px;line-height:1.7;color:#7ea0cc;overflow:hidden}
.json .k{color:#9df6ff}.json .s{color:#ff8fb0}
.foot{display:flex;align-items:center;gap:14px;padding:10px 34px 16px;font-size:11.5px;color:#5b7aa8;font-family:"Consolas",monospace;letter-spacing:1px}
.foot b.idle{color:#00ff9c;text-shadow:0 0 8px #00ff9c;font-weight:600}
.sep{width:1px;height:12px;background:rgba(0,240,255,.2)}
.foot .muted{color:#3d5175}
"""
    if theme == "space":
        return """
*{margin:0;padding:0;box-sizing:border-box}
body{background:radial-gradient(1100px 700px at 70% 5%,#2c5186 0%,#1b3860 45%,#12243e 100%);color:#eaf2fc;
 font-family:"Segoe UI","Microsoft YaHei",sans-serif;height:100vh;display:flex;flex-direction:column;overflow:hidden}
body:before{content:"";position:fixed;inset:0;background-image:radial-gradient(1px 1px at 15% 25%,rgba(190,225,255,.85),transparent 100%),
 radial-gradient(1px 1px at 80% 15%,rgba(190,225,255,.6),transparent 100%),radial-gradient(1.5px 1.5px at 50% 60%,rgba(200,220,255,.5),transparent 100%);opacity:.7}
.top{display:flex;justify-content:space-between;align-items:center;padding:18px 34px 14px}
.brand{font-size:19px;font-weight:300;letter-spacing:4px;color:#bfd9ff}
.mark{color:#4da6ff;font-size:16px;text-shadow:0 0 12px #4da6ff}
.ver{font-size:11px;color:#7dd3fc;letter-spacing:2px;margin-left:10px}
.hud{display:flex;gap:22px;font-size:12.5px;color:#8fb8e8;font-weight:300}
.stat{display:flex;align-items:center;gap:7px;opacity:.9}
.dot{width:7px;height:7px;border-radius:50%;background:#4da6ff;box-shadow:0 0 10px #4da6ff;animation:p 2.5s infinite}
@keyframes p{0%,100%{opacity:1}50%{opacity:.3}}
.wrap{flex:1;display:grid;grid-template-columns:400px 1fr;gap:18px;padding:4px 34px 14px;min-height:0}
.panel{background:linear-gradient(160deg,rgba(30,50,85,.45),rgba(10,18,35,.55));border:1px solid rgba(125,211,252,.18);
 border-radius:16px;backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);padding:20px 22px;overflow:hidden;
 box-shadow:0 25px 60px rgba(0,0,0,.45),inset 0 1px 0 rgba(255,255,255,.05)}
.panel.left{display:flex;flex-direction:column;gap:13px}
.panel-head{display:flex;align-items:center;gap:10px;margin-bottom:14px}
.panel-head .h{font-size:13px;font-weight:300;letter-spacing:4px;color:#bfd9ff}
.panel-head .line{flex:1;height:1px;background:linear-gradient(90deg,rgba(125,211,252,.4),transparent)}
.panel-head.sub{margin-top:16px;margin-bottom:8px}
.badge{font-size:11px;color:#7dd3fc;border:1px solid rgba(125,211,252,.4);border-radius:10px;padding:1px 9px}
.muted{color:#55739a;font-size:11px;letter-spacing:0}
.field{display:flex;align-items:center;gap:10px}
.field label{width:76px;font-size:12px;color:#8fb8e8;letter-spacing:1px;flex-shrink:0}
.field label em{display:block;font-style:normal;color:#4d6588;font-size:10px;letter-spacing:0}
.input{flex:1;height:32px;background:rgba(8,14,28,.55);border:1px solid rgba(125,211,252,.15);border-radius:8px;
 padding:0 12px;font-size:13px;display:flex;align-items:center;color:#c9defa;font-family:"Consolas",monospace}
.input.sel{justify-content:space-between}
.input.sel b{font-size:10px;color:#7dd3fc;opacity:.7}
.row{display:flex;gap:10px}
.row .field{flex:1}
.seg{flex:1;display:flex;gap:6px}
.seg-item{flex:1;text-align:center;font-size:12px;padding:6px 0;border-radius:7px;border:1px solid rgba(125,211,252,.12);color:#6b8db8}
.seg-item.on{background:linear-gradient(135deg,rgba(77,166,255,.25),rgba(125,211,252,.12));border-color:rgba(125,211,252,.55);color:#e8f2ff;box-shadow:0 0 16px rgba(77,166,255,.3)}
.textarea{flex:1;min-height:92px;background:rgba(8,14,28,.55);border:1px solid rgba(125,211,252,.15);border-radius:8px;
 padding:10px 12px;font-size:12px;line-height:1.75;color:#8ba9d0;font-family:"Consolas",monospace}
.textarea .c{color:#7dd3fc}
.actions{display:flex;justify-content:flex-end;gap:10px;margin-top:auto}
.btn{height:34px;padding:0 20px;border-radius:8px;font-size:13px;border:1px solid rgba(125,211,252,.25);background:transparent;color:#bfd9ff;cursor:pointer}
.btn.primary{background:linear-gradient(135deg,#4da6ff,#7dd3fc);border:none;color:#04121f;font-weight:600;box-shadow:0 0 22px rgba(77,166,255,.45)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;padding:9px 10px;font-size:11px;letter-spacing:1px;color:#6d94c2;border-bottom:1px solid rgba(125,211,252,.12)}
td{padding:9px 10px;border-bottom:1px solid rgba(125,211,252,.06);color:#b3cdea}
td:first-child{color:#7dd3fc;font-family:"Consolas",monospace}
.tag{font-size:10.5px;padding:2px 8px;border-radius:5px;font-family:"Consolas",monospace;letter-spacing:.5px}
.t-deal{background:rgba(125,211,252,.12);color:#9ddcfc;border:1px solid rgba(125,211,252,.3)}
.t-bind{background:rgba(77,166,255,.14);color:#8cc4ff;border:1px solid rgba(77,166,255,.35)}
.t-touch{background:rgba(168,200,255,.12);color:#c4d8ff;border:1px solid rgba(168,200,255,.3)}
.t-draw{background:rgba(125,211,252,.1);color:#a8d8fc;border:1px solid rgba(125,211,252,.28)}
.json{background:rgba(8,14,28,.55);border:1px solid rgba(125,211,252,.12);border-radius:10px;padding:14px 16px;
 font-family:"Consolas",monospace;font-size:12px;line-height:1.7;color:#8ba9d0;overflow:hidden}
.json .k{color:#bfd9ff}.json .s{color:#9ddcfc}
.foot{display:flex;align-items:center;gap:14px;padding:10px 34px 16px;font-size:11.5px;color:#5b7ca6;font-family:"Consolas",monospace;letter-spacing:1px}
.foot b.idle{color:#4da6ff;text-shadow:0 0 8px #4da6ff;font-weight:600}
.sep{width:1px;height:12px;background:rgba(125,211,252,.15)}
.foot .muted{color:#3b5478}
"""
    if theme == "emerald":
        return """
*{margin:0;padding:0;box-sizing:border-box}
body{background:radial-gradient(1100px 650px at 25% -10%,#0a241a 0%,#06100b 48%,#020503 100%);color:#d6efe2;
 font-family:"Segoe UI","Microsoft YaHei",sans-serif;height:100vh;display:flex;flex-direction:column;overflow:hidden}
body:before{content:"";position:fixed;inset:0;background-image:linear-gradient(rgba(0,255,156,.03) 1px,transparent 1px),linear-gradient(90deg,rgba(0,255,156,.03) 1px,transparent 1px);background-size:44px 44px;opacity:.6}
.top{display:flex;justify-content:space-between;align-items:center;padding:18px 34px 14px}
.brand{font-size:19px;font-weight:600;letter-spacing:2px;color:#7dffc9;font-family:"Consolas",monospace;text-shadow:0 0 14px rgba(0,255,156,.4)}
.mark{color:#ffb800;text-shadow:0 0 12px #ffb800}
.ver{font-size:11px;color:#5a9478;letter-spacing:1px;margin-left:8px}
.hud{display:flex;gap:22px;font-size:12.5px;color:#6fc89e;font-family:"Consolas",monospace}
.stat{display:flex;align-items:center;gap:7px;opacity:.9}
.dot{width:8px;height:8px;border-radius:2px;background:#00ff9c;box-shadow:0 0 10px #00ff9c;animation:p 2s infinite}
@keyframes p{0%,100%{opacity:1}50%{opacity:.3}}
.wrap{flex:1;display:grid;grid-template-columns:400px 1fr;gap:18px;padding:4px 34px 14px;min-height:0}
.panel{background:rgba(6,18,12,.72);border:1px solid rgba(0,255,156,.16);border-radius:4px;
 backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);padding:20px 22px;overflow:hidden;
 box-shadow:0 20px 50px rgba(0,0,0,.5)}
.panel.left{display:flex;flex-direction:column;gap:13px}
.panel-head{display:flex;align-items:center;gap:10px;margin-bottom:14px}
.panel-head .h{font-size:13px;font-weight:600;letter-spacing:3px;color:#7dffc9;font-family:"Consolas",monospace}
.panel-head .line{flex:1;height:1px;background:repeating-linear-gradient(90deg,rgba(0,255,156,.4) 0 8px,transparent 8px 14px)}
.panel-head.sub{margin-top:16px;margin-bottom:8px}
.badge{font-size:11px;color:#ffb800;border:1px solid rgba(255,184,0,.4);border-radius:3px;padding:1px 9px;font-family:"Consolas",monospace}
.muted{color:#46705a;font-size:11px;letter-spacing:0}
.field{display:flex;align-items:center;gap:10px}
.field label{width:76px;font-size:12px;color:#6fc89e;letter-spacing:1px;flex-shrink:0;font-family:"Consolas",monospace}
.field label em{display:block;font-style:normal;color:#3f624e;font-size:10px;letter-spacing:0}
.input{flex:1;height:32px;background:rgba(2,10,6,.7);border:1px solid rgba(0,255,156,.15);border-radius:4px;
 padding:0 12px;font-size:13px;display:flex;align-items:center;color:#b8ecd4;font-family:"Consolas",monospace}
.input.sel{justify-content:space-between}
.input.sel b{font-size:10px;color:#00ff9c;opacity:.6}
.row{display:flex;gap:10px}
.row .field{flex:1}
.seg{flex:1;display:flex;gap:6px}
.seg-item{flex:1;text-align:center;font-size:12px;padding:6px 0;border-radius:4px;border:1px solid rgba(0,255,156,.12);color:#4f7a62;font-family:"Consolas",monospace}
.seg-item.on{background:rgba(0,255,156,.14);border-color:rgba(0,255,156,.5);color:#8cffd2;box-shadow:0 0 12px rgba(0,255,156,.2)}
.textarea{flex:1;min-height:92px;background:rgba(2,10,6,.7);border:1px solid rgba(0,255,156,.15);border-radius:4px;
 padding:10px 12px;font-size:12px;line-height:1.75;color:#7db99a;font-family:"Consolas",monospace}
.textarea .c{color:#ffb800;opacity:.8}
.actions{display:flex;justify-content:flex-end;gap:10px;margin-top:auto}
.btn{height:34px;padding:0 20px;border-radius:4px;font-size:13px;border:1px solid rgba(0,255,156,.25);background:transparent;color:#8cffd2;cursor:pointer;font-family:"Consolas",monospace}
.btn.primary{background:#00c97e;border:none;color:#03130b;font-weight:700;box-shadow:0 0 18px rgba(0,255,156,.35)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;padding:9px 10px;font-size:11px;letter-spacing:1px;color:#4f8a6c;border-bottom:1px solid rgba(0,255,156,.12);font-family:"Consolas",monospace}
td{padding:9px 10px;border-bottom:1px solid rgba(0,255,156,.06);color:#a4d6be}
td:first-child{color:#00ff9c;font-family:"Consolas",monospace}
.tag{font-size:10.5px;padding:2px 8px;border-radius:3px;font-family:"Consolas",monospace;letter-spacing:.5px}
.t-deal{background:rgba(255,184,0,.1);color:#ffd26b;border:1px solid rgba(255,184,0,.3)}
.t-bind{background:rgba(0,255,156,.1);color:#6bffbe;border:1px solid rgba(0,255,156,.3)}
.t-touch{background:rgba(120,220,180,.1);color:#9fe8c8;border:1px solid rgba(120,220,180,.28)}
.t-draw{background:rgba(0,200,150,.1);color:#7de0b4;border:1px solid rgba(0,200,150,.28)}
.json{background:rgba(2,10,6,.7);border:1px solid rgba(0,255,156,.12);border-radius:4px;padding:14px 16px;
 font-family:"Consolas",monospace;font-size:12px;line-height:1.7;color:#7db99a;overflow:hidden}
.json .k{color:#8cffd2}.json .s{color:#ffd26b}
.foot{display:flex;align-items:center;gap:14px;padding:10px 34px 16px;font-size:11.5px;color:#4f8a6c;font-family:"Consolas",monospace;letter-spacing:1px}
.foot b.idle{color:#00ff9c;text-shadow:0 0 8px #00ff9c;font-weight:600}
.sep{width:1px;height:12px;background:rgba(0,255,156,.15)}
.foot .muted{color:#315842}
"""
    if theme == "amber":
        return """
*{margin:0;padding:0;box-sizing:border-box}
body{background:radial-gradient(1100px 650px at 75% -10%,#3a2408 0%,#160d04 48%,#070302 100%);color:#f0e4d0;
 font-family:"Segoe UI","Microsoft YaHei",sans-serif;height:100vh;display:flex;flex-direction:column;overflow:hidden}
.top{display:flex;justify-content:space-between;align-items:center;padding:18px 34px 14px}
.brand{font-size:19px;font-weight:600;letter-spacing:2px;color:#ffd166;text-shadow:0 0 16px rgba(255,184,0,.45)}
.mark{color:#ffb800;text-shadow:0 0 14px #ffb800;font-size:16px}
.ver{font-size:11px;color:#c98a2e;border:1px solid rgba(255,184,0,.35);border-radius:10px;padding:1px 8px;margin-left:8px}
.hud{display:flex;gap:22px;font-size:12.5px;color:#d6a95c}
.stat{display:flex;align-items:center;gap:7px;opacity:.9}
.dot{width:8px;height:8px;border-radius:50%;background:#ffb800;box-shadow:0 0 10px #ffb800;animation:p 2s infinite}
@keyframes p{0%,100%{opacity:1}50%{opacity:.3}}
.wrap{flex:1;display:grid;grid-template-columns:400px 1fr;gap:18px;padding:4px 34px 14px;min-height:0}
.panel{background:rgba(28,16,4,.6);border:1px solid rgba(255,184,0,.22);border-radius:14px;
 backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);padding:20px 22px;overflow:hidden;
 box-shadow:0 20px 55px rgba(0,0,0,.5)}
.panel.left{display:flex;flex-direction:column;gap:13px}
.panel-head{display:flex;align-items:center;gap:10px;margin-bottom:14px}
.panel-head .h{font-size:14px;font-weight:600;letter-spacing:3px;color:#ffd166;text-shadow:0 0 12px rgba(255,184,0,.4)}
.panel-head .line{flex:1;height:1px;background:linear-gradient(90deg,rgba(255,184,0,.5),transparent)}
.panel-head.sub{margin-top:16px;margin-bottom:8px}
.badge{font-size:11px;color:#ffb800;border:1px solid rgba(255,184,0,.45);border-radius:10px;padding:1px 9px}
.muted{color:#7a5a2c;font-size:11px;letter-spacing:0}
.field{display:flex;align-items:center;gap:10px}
.field label{width:76px;font-size:12px;color:#d6a95c;letter-spacing:1px;flex-shrink:0}
.field label em{display:block;font-style:normal;color:#6b4d22;font-size:10px;letter-spacing:0}
.input{flex:1;height:32px;background:rgba(16,9,2,.7);border:1px solid rgba(255,184,0,.18);border-radius:8px;
 padding:0 12px;font-size:13px;display:flex;align-items:center;color:#f2d9ae;font-family:"Consolas",monospace}
.input.sel{justify-content:space-between}
.input.sel b{font-size:10px;color:#ffb800;opacity:.7}
.row{display:flex;gap:10px}
.row .field{flex:1}
.seg{flex:1;display:flex;gap:6px}
.seg-item{flex:1;text-align:center;font-size:12px;padding:6px 0;border-radius:7px;border:1px solid rgba(255,184,0,.14);color:#8a652e}
.seg-item.on{background:linear-gradient(135deg,rgba(255,184,0,.22),rgba(255,209,102,.1));border-color:rgba(255,184,0,.55);color:#ffd166;box-shadow:0 0 14px rgba(255,184,0,.25)}
.textarea{flex:1;min-height:92px;background:rgba(16,9,2,.7);border:1px solid rgba(255,184,0,.18);border-radius:8px;
 padding:10px 12px;font-size:12px;line-height:1.75;color:#b9915a;font-family:"Consolas",monospace}
.textarea .c{color:#ffb800;opacity:.85}
.actions{display:flex;justify-content:flex-end;gap:10px;margin-top:auto}
.btn{height:34px;padding:0 20px;border-radius:8px;font-size:13px;border:1px solid rgba(255,184,0,.3);background:transparent;color:#ffd166;cursor:pointer}
.btn.primary{background:linear-gradient(135deg,#ffb800,#ffd166);border:none;color:#1a0e02;font-weight:600;box-shadow:0 0 20px rgba(255,184,0,.4)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;padding:9px 10px;font-size:11px;letter-spacing:1px;color:#9a7438;border-bottom:1px solid rgba(255,184,0,.14)}
td{padding:9px 10px;border-bottom:1px solid rgba(255,184,0,.07);color:#d9bd8a}
td:first-child{color:#ffb800;font-family:"Consolas",monospace}
.tag{font-size:10.5px;padding:2px 8px;border-radius:5px;font-family:"Consolas",monospace;letter-spacing:.5px}
.t-deal{background:rgba(255,184,0,.12);color:#ffd26b;border:1px solid rgba(255,184,0,.32)}
.t-bind{background:rgba(255,209,102,.1);color:#ffe39a;border:1px solid rgba(255,209,102,.3)}
.t-touch{background:rgba(240,180,80,.1);color:#efc47d;border:1px solid rgba(240,180,80,.28)}
.t-draw{background:rgba(255,200,100,.1);color:#f5d089;border:1px solid rgba(255,200,100,.28)}
.json{background:rgba(16,9,2,.7);border:1px solid rgba(255,184,0,.14);border-radius:10px;padding:14px 16px;
 font-family:"Consolas",monospace;font-size:12px;line-height:1.7;color:#b9915a;overflow:hidden}
.json .k{color:#ffd166}.json .s{color:#ffd26b}
.foot{display:flex;align-items:center;gap:14px;padding:10px 34px 16px;font-size:11.5px;color:#9a7438;font-family:"Consolas",monospace;letter-spacing:1px}
.foot b.idle{color:#ffb800;text-shadow:0 0 8px #ffb800;font-weight:600}
.sep{width:1px;height:12px;background:rgba(255,184,0,.18)}
.foot .muted{color:#5f421e}
"""

# ---- 亮色主题 ----
def css_light(theme):
    if theme == "glass":
        return """
*{margin:0;padding:0;box-sizing:border-box}
body{background:linear-gradient(135deg,#eef2f8 0%,#e3eaf5 45%,#dbe6f2 100%);color:#253047;
 font-family:"Segoe UI","Microsoft YaHei",sans-serif;height:100vh;display:flex;flex-direction:column;overflow:hidden}
.top{display:flex;justify-content:space-between;align-items:center;padding:18px 34px 14px}
.brand{font-size:19px;font-weight:600;letter-spacing:1px;color:#1d3557}
.mark{color:#2563eb;font-size:16px}
.ver{font-size:12px;color:#2563eb;background:#dbeafe;border-radius:10px;padding:1px 8px;margin-left:8px}
.hud{display:flex;gap:22px;font-size:12.5px;color:#5a6b8a}
.stat{display:flex;align-items:center;gap:7px}
.dot{width:8px;height:8px;border-radius:50%;background:#22c55e;box-shadow:0 0 8px rgba(34,197,94,.6)}
.wrap{flex:1;display:grid;grid-template-columns:400px 1fr;gap:18px;padding:4px 34px 14px;min-height:0}
.panel{background:rgba(255,255,255,.72);border:1px solid rgba(255,255,255,.9);border-radius:16px;
 backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px);padding:20px 22px;overflow:hidden;
 box-shadow:0 18px 45px rgba(30,50,90,.12),inset 0 1px 0 rgba(255,255,255,.9)}
.panel.left{display:flex;flex-direction:column;gap:13px}
.panel-head{display:flex;align-items:center;gap:10px;margin-bottom:14px}
.panel-head .h{font-size:14px;font-weight:600;letter-spacing:2px;color:#1d3557}
.panel-head .line{flex:1;height:1px;background:linear-gradient(90deg,#c7d4e8,transparent)}
.panel-head.sub{margin-top:16px;margin-bottom:8px}
.badge{font-size:11px;color:#2563eb;background:#e0eaff;border-radius:10px;padding:1px 9px}
.muted{color:#9aa8c0;font-size:11px;letter-spacing:0}
.field{display:flex;align-items:center;gap:10px}
.field label{width:76px;font-size:12px;color:#5a6b8a;letter-spacing:1px;flex-shrink:0}
.field label em{display:block;font-style:normal;color:#a8b4c8;font-size:10px;letter-spacing:0}
.input{flex:1;height:32px;background:#f5f8fc;border:1px solid #d8e2f0;border-radius:8px;
 padding:0 12px;font-size:13px;display:flex;align-items:center;color:#33405a;font-family:"Consolas",monospace}
.input.sel{justify-content:space-between}
.input.sel b{font-size:10px;color:#2563eb;opacity:.7}
.row{display:flex;gap:10px}
.row .field{flex:1}
.seg{flex:1;display:flex;gap:6px}
.seg-item{flex:1;text-align:center;font-size:12px;padding:6px 0;border-radius:7px;border:1px solid #d8e2f0;color:#7c8ba5}
.seg-item.on{background:linear-gradient(135deg,#3b82f6,#60a5fa);border-color:#3b82f6;color:#fff;box-shadow:0 4px 14px rgba(59,130,246,.35)}
.textarea{flex:1;min-height:92px;background:#f5f8fc;border:1px solid #d8e2f0;border-radius:8px;
 padding:10px 12px;font-size:12px;line-height:1.75;color:#64758f;font-family:"Consolas",monospace}
.textarea .c{color:#2563eb;opacity:.8}
.actions{display:flex;justify-content:flex-end;gap:10px;margin-top:auto}
.btn{height:34px;padding:0 20px;border-radius:8px;font-size:13px;border:1px solid #c7d4e8;background:#fff;color:#33405a;cursor:pointer}
.btn.primary{background:linear-gradient(135deg,#3b82f6,#2563eb);border:none;color:#fff;font-weight:600;box-shadow:0 6px 18px rgba(37,99,235,.35)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;padding:9px 10px;font-size:11px;letter-spacing:1px;color:#8b9bb4;border-bottom:1px solid #e2e9f3}
td{padding:9px 10px;border-bottom:1px solid #edf1f7;color:#44536e}
td:first-child{color:#2563eb;font-family:"Consolas",monospace}
.tag{font-size:10.5px;padding:2px 8px;border-radius:5px;font-family:"Consolas",monospace;letter-spacing:.5px}
.t-deal{background:#fce8e6;color:#d1495b;border:1px solid #f6c6cc}
.t-bind{background:#e6f7ee;color:#198754;border:1px solid #b8e6cc}
.t-touch{background:#fff4d6;color:#b07d10;border:1px solid #f2dfa8}
.t-draw{background:#e0edff;color:#2563eb;border:1px solid #bed7fb}
.json{background:#f5f8fc;border:1px solid #e2e9f3;border-radius:10px;padding:14px 16px;
 font-family:"Consolas",monospace;font-size:12px;line-height:1.7;color:#64758f;overflow:hidden}
.json .k{color:#2563eb}.json .s{color:#d1495b}
.foot{display:flex;align-items:center;gap:14px;padding:10px 34px 16px;font-size:11.5px;color:#8b9bb4;font-family:"Consolas",monospace;letter-spacing:1px}
.foot b.idle{color:#22c55e;font-weight:600}
.sep{width:1px;height:12px;background:#d3dcea}
.foot .muted{color:#b3bfd2}
"""
    if theme == "mint":
        return """
*{margin:0;padding:0;box-sizing:border-box}
body{background:linear-gradient(160deg,#ecfbf4 0%,#dcf5ea 45%,#d0eee0 100%);color:#1e3a2e;
 font-family:"Segoe UI","Microsoft YaHei",sans-serif;height:100vh;display:flex;flex-direction:column;overflow:hidden}
.top{display:flex;justify-content:space-between;align-items:center;padding:18px 34px 14px}
.brand{font-size:19px;font-weight:600;letter-spacing:1px;color:#14532d}
.mark{color:#10b981;font-size:16px}
.ver{font-size:12px;color:#059669;background:#d1fae5;border-radius:10px;padding:1px 8px;margin-left:8px}
.hud{display:flex;gap:22px;font-size:12.5px;color:#5b7c6a}
.stat{display:flex;align-items:center;gap:7px}
.dot{width:8px;height:8px;border-radius:50%;background:#10b981;box-shadow:0 0 8px rgba(16,185,129,.6)}
.wrap{flex:1;display:grid;grid-template-columns:400px 1fr;gap:18px;padding:4px 34px 14px;min-height:0}
.panel{background:rgba(255,255,255,.7);border:1px solid rgba(255,255,255,.9);border-radius:16px;
 backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px);padding:20px 22px;overflow:hidden;
 box-shadow:0 18px 45px rgba(16,80,50,.1),inset 0 1px 0 rgba(255,255,255,.9)}
.panel.left{display:flex;flex-direction:column;gap:13px}
.panel-head{display:flex;align-items:center;gap:10px;margin-bottom:14px}
.panel-head .h{font-size:14px;font-weight:600;letter-spacing:2px;color:#14532d}
.panel-head .line{flex:1;height:1px;background:linear-gradient(90deg,#a7dcc2,transparent)}
.panel-head.sub{margin-top:16px;margin-bottom:8px}
.badge{font-size:11px;color:#059669;background:#d1fae5;border-radius:10px;padding:1px 9px}
.muted{color:#9db8aa;font-size:11px;letter-spacing:0}
.field{display:flex;align-items:center;gap:10px}
.field label{width:76px;font-size:12px;color:#5b7c6a;letter-spacing:1px;flex-shrink:0}
.field label em{display:block;font-style:normal;color:#a8c5b6;font-size:10px;letter-spacing:0}
.input{flex:1;height:32px;background:#f2fbf7;border:1px solid #cdeade;border-radius:8px;
 padding:0 12px;font-size:13px;display:flex;align-items:center;color:#2e5541;font-family:"Consolas",monospace}
.input.sel{justify-content:space-between}
.input.sel b{font-size:10px;color:#10b981;opacity:.7}
.row{display:flex;gap:10px}
.row .field{flex:1}
.seg{flex:1;display:flex;gap:6px}
.seg-item{flex:1;text-align:center;font-size:12px;padding:6px 0;border-radius:7px;border:1px solid #cdeade;color:#7fa393}
.seg-item.on{background:linear-gradient(135deg,#10b981,#34d399);border-color:#10b981;color:#fff;box-shadow:0 4px 14px rgba(16,185,129,.35)}
.textarea{flex:1;min-height:92px;background:#f2fbf7;border:1px solid #cdeade;border-radius:8px;
 padding:10px 12px;font-size:12px;line-height:1.75;color:#648572;font-family:"Consolas",monospace}
.textarea .c{color:#059669;opacity:.8}
.actions{display:flex;justify-content:flex-end;gap:10px;margin-top:auto}
.btn{height:34px;padding:0 20px;border-radius:8px;font-size:13px;border:1px solid #cdeade;background:#fff;color:#2e5541;cursor:pointer}
.btn.primary{background:linear-gradient(135deg,#10b981,#059669);border:none;color:#fff;font-weight:600;box-shadow:0 6px 18px rgba(5,150,105,.35)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;padding:9px 10px;font-size:11px;letter-spacing:1px;color:#8aa99b;border-bottom:1px solid #e0f0e8}
td{padding:9px 10px;border-bottom:1px solid #e9f4ee;color:#41604f}
td:first-child{color:#059669;font-family:"Consolas",monospace}
.tag{font-size:10.5px;padding:2px 8px;border-radius:5px;font-family:"Consolas",monospace;letter-spacing:.5px}
.t-deal{background:#fce8e6;color:#d1495b;border:1px solid #f6c6cc}
.t-bind{background:#d1fae5;color:#047857;border:1px solid #a7f3d0}
.t-touch{background:#fef3c7;color:#b45309;border:1px solid #fde68a}
.t-draw{background:#ccfbf1;color:#0f766e;border:1px solid #99f6e4}
.json{background:#f2fbf7;border:1px solid #e0f0e8;border-radius:10px;padding:14px 16px;
 font-family:"Consolas",monospace;font-size:12px;line-height:1.7;color:#648572;overflow:hidden}
.json .k{color:#059669}.json .s{color:#d1495b}
.foot{display:flex;align-items:center;gap:14px;padding:10px 34px 16px;font-size:11.5px;color:#8aa99b;font-family:"Consolas",monospace;letter-spacing:1px}
.foot b.idle{color:#10b981;font-weight:600}
.sep{width:1px;height:12px;background:#d3e9dc}
.foot .muted{color:#b5cdc0}
"""
    if theme == "violet":
        return """
*{margin:0;padding:0;box-sizing:border-box}
body{background:linear-gradient(135deg,#f3effc 0%,#eae4f7 50%,#e0d9f2 100%);color:#33294d;
 font-family:"Segoe UI","Microsoft YaHei",sans-serif;height:100vh;display:flex;flex-direction:column;overflow:hidden}
.top{display:flex;justify-content:space-between;align-items:center;padding:18px 34px 14px}
.brand{font-size:19px;font-weight:600;letter-spacing:1px;color:#4c1d95}
.mark{color:#7c3aed;font-size:16px}
.ver{font-size:12px;color:#7c3aed;background:#ede9fe;border-radius:10px;padding:1px 8px;margin-left:8px}
.hud{display:flex;gap:22px;font-size:12.5px;color:#6f6290}
.stat{display:flex;align-items:center;gap:7px}
.dot{width:8px;height:8px;border-radius:50%;background:#8b5cf6;box-shadow:0 0 8px rgba(139,92,246,.6)}
.wrap{flex:1;display:grid;grid-template-columns:400px 1fr;gap:18px;padding:4px 34px 14px;min-height:0}
.panel{background:rgba(255,255,255,.7);border:1px solid rgba(255,255,255,.9);border-radius:16px;
 backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px);padding:20px 22px;overflow:hidden;
 box-shadow:0 18px 45px rgba(76,29,149,.12),inset 0 1px 0 rgba(255,255,255,.9)}
.panel.left{display:flex;flex-direction:column;gap:13px}
.panel-head{display:flex;align-items:center;gap:10px;margin-bottom:14px}
.panel-head .h{font-size:14px;font-weight:600;letter-spacing:2px;color:#4c1d95}
.panel-head .line{flex:1;height:1px;background:linear-gradient(90deg,#d6c9f2,transparent)}
.panel-head.sub{margin-top:16px;margin-bottom:8px}
.badge{font-size:11px;color:#7c3aed;background:#ede9fe;border-radius:10px;padding:1px 9px}
.muted{color:#a99fbe;font-size:11px;letter-spacing:0}
.field{display:flex;align-items:center;gap:10px}
.field label{width:76px;font-size:12px;color:#6f6290;letter-spacing:1px;flex-shrink:0}
.field label em{display:block;font-style:normal;color:#b5acc9;font-size:10px;letter-spacing:0}
.input{flex:1;height:32px;background:#f7f4fd;border:1px solid #e0d8f2;border-radius:8px;
 padding:0 12px;font-size:13px;display:flex;align-items:center;color:#4a3f6b;font-family:"Consolas",monospace}
.input.sel{justify-content:space-between}
.input.sel b{font-size:10px;color:#7c3aed;opacity:.7}
.row{display:flex;gap:10px}
.row .field{flex:1}
.seg{flex:1;display:flex;gap:6px}
.seg-item{flex:1;text-align:center;font-size:12px;padding:6px 0;border-radius:7px;border:1px solid #e0d8f2;color:#8f84aa}
.seg-item.on{background:linear-gradient(135deg,#7c3aed,#a78bfa);border-color:#7c3aed;color:#fff;box-shadow:0 4px 14px rgba(124,58,237,.35)}
.textarea{flex:1;min-height:92px;background:#f7f4fd;border:1px solid #e0d8f2;border-radius:8px;
 padding:10px 12px;font-size:12px;line-height:1.75;color:#756894;font-family:"Consolas",monospace}
.textarea .c{color:#7c3aed;opacity:.8}
.actions{display:flex;justify-content:flex-end;gap:10px;margin-top:auto}
.btn{height:34px;padding:0 20px;border-radius:8px;font-size:13px;border:1px solid #e0d8f2;background:#fff;color:#4a3f6b;cursor:pointer}
.btn.primary{background:linear-gradient(135deg,#7c3aed,#6d28d9);border:none;color:#fff;font-weight:600;box-shadow:0 6px 18px rgba(109,40,217,.35)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;padding:9px 10px;font-size:11px;letter-spacing:1px;color:#9b90b5;border-bottom:1px solid #eae4f7}
td{padding:9px 10px;border-bottom:1px solid #f0ecfa;color:#554970}
td:first-child{color:#7c3aed;font-family:"Consolas",monospace}
.tag{font-size:10.5px;padding:2px 8px;border-radius:5px;font-family:"Consolas",monospace;letter-spacing:.5px}
.t-deal{background:#fce8e6;color:#d1495b;border:1px solid #f6c6cc}
.t-bind{background:#e6f7ee;color:#198754;border:1px solid #b8e6cc}
.t-touch{background:#fff4d6;color:#b07d10;border:1px solid #f2dfa8}
.t-draw{background:#ede9fe;color:#7c3aed;border:1px solid #ddd6fe}
.json{background:#f7f4fd;border:1px solid #eae4f7;border-radius:10px;padding:14px 16px;
 font-family:"Consolas",monospace;font-size:12px;line-height:1.7;color:#756894;overflow:hidden}
.json .k{color:#7c3aed}.json .s{color:#d1495b}
.foot{display:flex;align-items:center;gap:14px;padding:10px 34px 16px;font-size:11.5px;color:#9b90b5;font-family:"Consolas",monospace;letter-spacing:1px}
.foot b.idle{color:#8b5cf6;font-weight:600}
.sep{width:1px;height:12px;background:#e2daf2}
.foot .muted{color:#c3bad8}
"""
    if theme == "sky":
        return """
*{margin:0;padding:0;box-sizing:border-box}
body{background:linear-gradient(160deg,#eaf6fd 0%,#dceefb 45%,#d2e8f8 100%);color:#1e3a52;
 font-family:"Segoe UI","Microsoft YaHei",sans-serif;height:100vh;display:flex;flex-direction:column;overflow:hidden}
.top{display:flex;justify-content:space-between;align-items:center;padding:18px 34px 14px}
.brand{font-size:19px;font-weight:600;letter-spacing:1px;color:#0c4a6e}
.mark{color:#0284c7;font-size:16px}
.ver{font-size:12px;color:#0369a1;background:#e0f2fe;border-radius:10px;padding:1px 8px;margin-left:8px}
.hud{display:flex;gap:22px;font-size:12.5px;color:#5b7d99}
.stat{display:flex;align-items:center;gap:7px}
.dot{width:8px;height:8px;border-radius:50%;background:#0ea5e9;box-shadow:0 0 8px rgba(14,165,233,.6)}
.wrap{flex:1;display:grid;grid-template-columns:400px 1fr;gap:18px;padding:4px 34px 14px;min-height:0}
.panel{background:rgba(255,255,255,.72);border:1px solid rgba(255,255,255,.9);border-radius:16px;
 backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px);padding:20px 22px;overflow:hidden;
 box-shadow:0 18px 45px rgba(12,74,110,.1),inset 0 1px 0 rgba(255,255,255,.9)}
.panel.left{display:flex;flex-direction:column;gap:13px}
.panel-head{display:flex;align-items:center;gap:10px;margin-bottom:14px}
.panel-head .h{font-size:14px;font-weight:600;letter-spacing:2px;color:#0c4a6e}
.panel-head .line{flex:1;height:1px;background:linear-gradient(90deg,#b9dcef,transparent)}
.panel-head.sub{margin-top:16px;margin-bottom:8px}
.badge{font-size:11px;color:#0369a1;background:#e0f2fe;border-radius:10px;padding:1px 9px}
.muted{color:#9db8ca;font-size:11px;letter-spacing:0}
.field{display:flex;align-items:center;gap:10px}
.field label{width:76px;font-size:12px;color:#5b7d99;letter-spacing:1px;flex-shrink:0}
.field label em{display:block;font-style:normal;color:#a9c2d3;font-size:10px;letter-spacing:0}
.input{flex:1;height:32px;background:#f4fafd;border:1px solid #d3e7f3;border-radius:8px;
 padding:0 12px;font-size:13px;display:flex;align-items:center;color:#31556e;font-family:"Consolas",monospace}
.input.sel{justify-content:space-between}
.input.sel b{font-size:10px;color:#0284c7;opacity:.7}
.row{display:flex;gap:10px}
.row .field{flex:1}
.seg{flex:1;display:flex;gap:6px}
.seg-item{flex:1;text-align:center;font-size:12px;padding:6px 0;border-radius:7px;border:1px solid #d3e7f3;color:#83a3ba}
.seg-item.on{background:linear-gradient(135deg,#0ea5e9,#38bdf8);border-color:#0ea5e9;color:#fff;box-shadow:0 4px 14px rgba(14,165,233,.35)}
.textarea{flex:1;min-height:92px;background:#f4fafd;border:1px solid #d3e7f3;border-radius:8px;
 padding:10px 12px;font-size:12px;line-height:1.75;color:#66859c;font-family:"Consolas",monospace}
.textarea .c{color:#0284c7;opacity:.8}
.actions{display:flex;justify-content:flex-end;gap:10px;margin-top:auto}
.btn{height:34px;padding:0 20px;border-radius:8px;font-size:13px;border:1px solid #d3e7f3;background:#fff;color:#31556e;cursor:pointer}
.btn.primary{background:linear-gradient(135deg,#0ea5e9,#0284c7);border:none;color:#fff;font-weight:600;box-shadow:0 6px 18px rgba(2,132,199,.35)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;padding:9px 10px;font-size:11px;letter-spacing:1px;color:#8da8bd;border-bottom:1px solid #e2eef6}
td{padding:9px 10px;border-bottom:1px solid #eaf3f8;color:#44637a}
td:first-child{color:#0284c7;font-family:"Consolas",monospace}
.tag{font-size:10.5px;padding:2px 8px;border-radius:5px;font-family:"Consolas",monospace;letter-spacing:.5px}
.t-deal{background:#fce8e6;color:#d1495b;border:1px solid #f6c6cc}
.t-bind{background:#e6f7ee;color:#198754;border:1px solid #b8e6cc}
.t-touch{background:#fff4d6;color:#b07d10;border:1px solid #f2dfa8}
.t-draw{background:#e0f2fe;color:#0369a1;border:1px solid #bae6fd}
.json{background:#f4fafd;border:1px solid #e2eef6;border-radius:10px;padding:14px 16px;
 font-family:"Consolas",monospace;font-size:12px;line-height:1.7;color:#66859c;overflow:hidden}
.json .k{color:#0284c7}.json .s{color:#d1495b}
.foot{display:flex;align-items:center;gap:14px;padding:10px 34px 16px;font-size:11.5px;color:#8da8bd;font-family:"Consolas",monospace;letter-spacing:1px}
.foot b.idle{color:#0ea5e9;font-weight:600}
.sep{width:1px;height:12px;background:#d8e8f1}
.foot .muted{color:#bcd2df}
"""

PLANS = [
    ("light-glass",  "方案1_亮色玻璃", "亮色玻璃 Glass — 白玻璃拟态 + 蓝"),
    ("light-mint",   "方案2_薄荷清新", "薄荷清新 Mint — 浅绿 + 白面板"),
    ("light-violet", "方案3_亮紫",     "亮紫 Violet — 浅紫 + 渐变"),
    ("light-sky",    "方案4_天蓝",     "天蓝 Sky — 浅蓝 + 玻璃"),
]

for key, name, desc in PLANS:
    if key.startswith("light-"):
        style = css_light(key.split("-", 1)[1])
    else:
        style = css(key)
    html = TEMPLATE.replace("__CSS__", style)
    html_path = os.path.join(OUT, key + ".html")
    png_path = os.path.join(OUT, "concept_" + key + ".png")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    # Edge 无头截图
    url = "file:///" + html_path.replace("\\", "/")
    cmd = [EDGE, "--headless=new", "--disable-gpu", "--hide-scrollbars",
           "--window-size=1280,800", "--force-device-scale-factor=2",
           "--virtual-time-budget=2500",
           "--screenshot=" + png_path.replace("\\", "/"), url]
    try:
        subprocess.run(cmd, timeout=40, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        print("screenshot err:", key, e)
    print("done:", name, "->", os.path.exists(png_path) and os.path.getsize(png_path))

print("ALL DONE")
