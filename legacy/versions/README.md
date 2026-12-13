# 历史版本归档（2.34.0 – 2.38.0）

这些文件是 2026-11 至 2026-12 初各版本客户端的规则表 / 偏移映射，**构建绑定、换版本作废**。
保留它们只为历史复现与排查，日常使用请用仓库根目录的当前表：

- `agy_rules_2.40.0.json`（当前默认，2.40.0）
- `agy_blankmap_2.40.0.json`（2.40.0 精确映射）
- `agy_rules_2.39.0.json` / `agy_blankmap_2.39.0.json`（上一版留档，仍在根目录）

| 版本 | CL | 语义表 | 精确映射 | 终态 sha8 |
|---|---|---|---|---|
| 2.34.0 | 1026637980 | `agy_restrictions_rules.json`（84 条，含 22 条失效 offset） | `agy_blankmap.json`（178 条） | `b83e263a…` |
| 2.34.0 严格档 | 同上 | `agy_extra_rules_strict.json`（90 条，其中 11 条 2.34 绑定 offset） | —（关键词表 `agy_grepset_strict.json`） | — |
| 2.35.1 | 1029194470 | `agy_rules_2.35.1.json`（204 条） | `agy_blankmap_2.35.1.json`（180 条） | `630cf36b…` |
| 2.35.2 | 1029311855 | `agy_rules_2.35.2.json`（204 条） | `agy_blankmap_2.35.2.json`（178 条） | `cd829fa3…` |
| 2.36.0 | 1031268331 | `agy_rules_2.36.0.json`（207 条） | `agy_blankmap_2.36.0.json`（184 条） | `8152307a…` |
| 2.37.0 | 1033035865 | `agy_rules_2.37.0.json`（207 条） | `agy_blankmap_2.37.0.json`（184 条） | `98506959…` |
| 2.38.0 | 1035709027 | `agy_rules_2.38.0.json`（208 条） | `agy_blankmap_2.38.0.json`（202 条） | `f0cfc1f9…` |

复现示例（在仓库根执行）：

```powershell
python agy_purge.py --scan  --rules legacy/versions/agy_blankmap_2.38.0.json
python agy_purge.py --apply --rules legacy/versions/agy_blankmap_2.38.0.json   # 需要对应版本的 pristine 原件
```

注意：

- 一律用 `--rules` 替换默认表，**不要用 `--extra`** 叠加 —— `--extra` 会连当前默认表一起加载，旧版本失效的 offset 会打偏并可能触发 `-stamp` panic。
- `agy_extra_rules_strict.json` 只在 2.34.0 上有效；2.35+ 上禁止使用。
- 迁移报告与台账见仓库根 `versions.md` / `antigravity-local-restrictions-removal.md`。