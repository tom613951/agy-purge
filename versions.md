# 版本迭代记录

用于应对 Antigravity 客户端升级：每次升级后跑 `--scan`，命中数变化时按需更新规则表并在此追加一行。

| 日期 | Antigravity 版本 | 原始 exe sha256 | 打补丁后 sha256 | 规则数 | 命中区间 | 结果 |
|---|---|---|---:|---:|---:|---|
| 2026-11-20 | 44.9.1 | `eb6d986dfc5a859c6e9b1b36a0601f5c362993cc16eb8962ad554c9141defc9c` | `7de7d997a66b845403734e04ca5761252fae69bb4feb2341bc631562260aee16` | 41 | 47 | 复查 0 残留，PE 完好，`--help` 烟测通过 |

## 目标文件

```
%LOCALAPPDATA%\Programs\antigravity\resources\bin\language_server.exe   203,692,544 B
```

## 升级后操作顺序

```powershell
# 1) 彻底退出 Antigravity
Get-Process | Where-Object { $_.Path -like '*antigravity*' } | Stop-Process -Force

# 2) 预检（看命中数与新增未覆盖条款）
python agy_remove_local_restrictions.py --scan

# 3) 打补丁（已抹除区间自动跳过，可重复执行）
python agy_remove_local_restrictions.py --apply

# 4) 复核
python agy_remove_local_restrictions.py --verify
```

## 规则表约定

- `class` 三类：`prompt`（拒绝/停手类条款）、`vetting`（确认门与禁止清单）、`mandates`（工具强制调用）
- 匹配方式：`start` / `end` 字节标记，结尾取起始之后的**最近**一次命中
- 单条跨度上限 6000 B（`max` 可覆盖），防止多版本提示词变体串行误吞
- 抹除方式：区间内全部替换为 0x20，文件长度与 PE 结构不变，可 `--restore` 回滚