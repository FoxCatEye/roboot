# 其余麻将项目的占位配置

以下项目已加入占位，方便后续按需在 robot/knowledge_base/projects/ 下新增完整 config.json：

| 项目 | 中文名 | 规则要点 | 备注 |
|---|---|---|---|
| xuezhan_mahjong | 血战麻将 | 3 人筒条，血战到底，多胡 | **已完成**：rules 里 blood_battle/continue_after_hu 控制胡牌后本局继续 |
| (待补) xuezhan_yaoji_mahjong | 血战幺鸡麻将 | 血战 + 幺鸡（无 1/9） | 需要禁用 kind in {0,8,18,26} |
| (待补) qijiang_mahjong | 綦江麻将 | 川渝变体 | 待补规则 |
| (待补) myyang_mahjong | 绵阳麻将 | 川渝变体 | 待补规则 |
| (待补) yibin_mahjong | 宜宾麻将 | 川渝变体 | 待补规则 |
| (待补) yaoji_mahjong | 幺鸡麻将 | 无幺九 | 禁用 kind 0/8/18/26 |
| (待补) 公共 | 麻将公共知识库 | 通用术语/流程 | 参考文档，不做 config |

新增一个项目 = 拷贝一份 `rongchang_mahjong.json` 改字段即可。
