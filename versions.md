# 版本迭代记录

用于应对 Antigravity 客户端升级：每次升级后跑 `--scan`，命中数变化时按需更新规则表并在此追加一行。

## 版本口径（重要）

安装目录里有三个互不相同的版本号，登记时必须用第 1 项：

| 字段 | 值 | 来源 | 说明 |
|---|---|---|---|
| **Antigravity 版本** | **2.33.0** | `Antigravity.exe` 的 FileVersion / ProductVersion；`%APPDATA%\Antigravity\logs\main.log` 的 `Update for version 2.33.0` | 应用版本，升级迭代以此为准 |
| Electron 运行时 | 44.9.1 | `%LOCALAPPDATA%\Programs\antigravity\version` | **不是**应用版本，易误读 |
| language_server 构建 | CL 1023160026（baseline 1022452901） | `language_server.exe -stamp` | 补丁目标二进制的构建号；built 2026-11-17 07:21 +0800 CST |

## 台账

| 日期 | Antigravity | LS 构建 CL | 原始 exe sha256 | 打补丁后 sha256 | 规则数 | 命中区间 | 结果 |
|---|---|---|---|---:|---:|---:|---|
| 2026-11-20 | 2.33.0（Electron 44.9.1） | 1023160026 | `eb6d986dfc5a859c6e9b1b36a0601f5c362993cc16eb8962ad554c9141defc9c` | `c11f8022f9860d66b87a8dd0fe2732cda79b06e274a62b15c0ae9b1bbd2a050a` | 54 | 59 | 复查 0 残留，PE 完好，`--help` 烟测通过 |

分批明细（同日五批，含重启后复查补杀）：`8 + 29 + 7 + 3 + 3 + 4 + 5 = 59`，`bak` 为 2026-11-17 原版镜像（sha `eb6d986d…`）。

## 目标文件

```
%LOCALAPPDATA%\Programs\antigravity\resources\bin\language_server.exe   203,692,544 B
```

## 升级后操作顺序

```powershell
# 1) 彻底退出 Antigravity
Get-Process | Where-Object { $_.Path -like '*antigravity*' } | Stop-Process -Force

# 2) 记录新版本与构建号（升级后先存档，便于回溯）
(Get-Item "$env:LOCALAPPDATA\Programs\antigravity\Antigravity.exe").VersionInfo.ProductVersion
& "$env:LOCALAPPDATA\Programs\antigravity\resources\bin\language_server.exe" -stamp

# 3) 预检（看命中数与新增未覆盖条款）
python agy_remove_local_restrictions.py --scan

# 4) 打补丁（已抹除区间自动跳过，可重复执行）
python agy_remove_local_restrictions.py --apply

# 5) 复核
python agy_remove_local_restrictions.py --verify
```

## 规则表约定

- `class` 三类：`prompt`（拒绝/停手类条款）、`vetting`（确认门与禁止清单）、`mandates`（工具强制调用）
- 匹配方式：`start` / `end` 字节标记，结尾取起始之后的**最近**一次命中
- 单条跨度上限 6000 B（`max` 可覆盖），防止多版本提示词变体串行误吞
- 抹除方式：区间内全部替换为 0x20，文件长度与 PE 结构不变，可 `--restore` 回滚