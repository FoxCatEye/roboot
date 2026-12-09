# -*- coding: utf-8 -*-
"""pick_discard 加诊断日志（用户 12-09，纯加日志不改逻辑）。"""
import io
P = "robot/stats/ydr_strategy.py"
s = io.open(P, encoding="utf-8").read()
orig = len(s)
def rep(old, new, tag):
    global s
    assert s.count(old) == 1, "%s: 锚点不唯一(命中%d次)" % (tag, s.count(old))
    s = s.replace(old, new, 1)
    print("  OK", tag)

# 入口：记录完整手牌/碰牌区/软杀吐/理论卯
rep('''    tex = C.hand_to_tex(hand)
    cnt = C.counts_of(tex)
    s = _A.analyze([str(x) for x in tex], is_zhuang=is_zhuang, mode="play")
    melds = s.get("melds") or []
    need_mao, need_tuo = 7, (34 if is_zhuang else 33)''',
    '''    tex = C.hand_to_tex(hand)
    cnt = C.counts_of(tex)
    s = _A.analyze([str(x) for x in tex], is_zhuang=is_zhuang, mode="play")
    melds = s.get("melds") or []
    need_mao, need_tuo = 7, (34 if is_zhuang else 33)
    # **诊断**（用户 12-09）：记录出牌决策输入，定位选牌问题
    try:
        _hand_names = "+".join(C.card_name(t) for t in tex)
        _logger.info("[出牌诊断] 输入 手牌(%d)=%s | %s | 理论卯=%d 坨=%s | 门槛=%d卯%d坨",
                     len(tex), _hand_names,
                     "庄" if is_zhuang else "闲",
                     int(s.get("mao", 0) or 0), s.get("tuo"),
                     need_mao, need_tuo)
    except Exception:
        pass''',
    "D1: pick_discard 入口")

# 出口：每个 return 前记录选牌+理由（统一包裹）
rep('''    if _xj_cands:
        _xj_cands.sort(key=lambda x: (x[0], x[1], x[2], x[3], x[4]))
        t = _xj_cands[0][5]
        _ln = {0: "纯单牌", 1: "拆理论吃卯", 2: "拆实际吃卯",
               3: "拆理论碰卯"}
        return str(t), ("下叫导向（%s：打%s，坨%d充足，"
                        "等实际化+1理论卯成型 → 下叫）"
                        % (_ln.get(_xj_cands[0][0], ""),
                           C.card_name(t), _total_tuo0))''',
    '''    if _xj_cands:
        _xj_cands.sort(key=lambda x: (x[0], x[1], x[2], x[3], x[4]))
        t = _xj_cands[0][5]
        _ln = {0: "纯单牌", 1: "拆理论吃卯", 2: "拆实际吃卯",
               3: "拆理论碰卯"}
        _logger.info("[出牌诊断] 下叫导向候选排序: %s",
                     ["%s(层%d)" % (C.card_name(x[5]), x[0])
                      for x in _xj_cands[:6]])
        return str(t), ("下叫导向（%s：打%s，坨%d充足，"
                        "等实际化+1理论卯成型 → 下叫）"
                        % (_ln.get(_xj_cands[0][0], ""),
                           C.card_name(t), _total_tuo0))''',
    "D2: 下叫导向候选排序")

io.open(P, "w", encoding="utf-8").write(s)
print("[ydr_strategy] %d -> %d bytes (+%d)" % (orig, len(s), len(s) - orig))
