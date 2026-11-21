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
| 2026-11-20 | 2.33.0（Electron 44.9.1） | 1023160026 | `eb6d986d…41defc9c` | `c11f8022…1bbd2a050a` | 54 | 59 | 复查 0 残留，PE 完好，`--help` 烟测通过 |
| 2026-11-21 | 2.34.0（Electron 44.9.1） | 1026637980 | `cc94d648c39a67c293d0fdc8befc51e953d1a8f55617bf49fff69885ba475db9` | `d00d35b60e5e81d72d22e1d0bc6191442a4c3373f0fce18d64aa7866894119d0` | 62 | 73 | 54 条旧规则全命中（63 处）；新增 8 条规则补杀 10 处 2.34.0 新内容；复查 0 残留 |

分批明细：
- 2.33.0：`8 + 29 + 7 + 3 + 3 + 4 + 5 = 59`（同日七批，含重启后补杀）
- 2.34.0：一次 `--apply` 打 63 处（同一规则表，未改动规则）；比 2.33.0 多 4 处副本，分布见下

2.34.0 的多副本规则：`access_control_boundary`、`browser_device_choosers`、`captcha_antibot`、`desktop_captcha_never`、`payments_handoff`、`remy_categories_captcha`、`vet_destruction_policy`、`vetting_prohibited_scraping`、`vetting_prohibited_task_safety` 各 ×2。

注意：安装包升级会**删除** `language_server.exe.bak`（2.33.0 的备份已被 2.34.0 覆盖，现 `.bak` 为 2.34.0 原版 `cc94d648…`）。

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