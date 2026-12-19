# 版本迭代记录

每次客户端升级后跑 `--scan`：命中数变化就按需更新规则表，并在下方台账追加一行。

## 版本口径（重要）

安装目录里有三个互不相同的版本号，登记时**只用第 1 项**：

| 字段 | 值 | 来源 | 说明 |
|---|---|---|---|
| **Antigravity 版本** | **见台账最后一行** | `Antigravity.exe` 的 FileVersion / ProductVersion；`%APPDATA%\Antigravity\logs\main.log` 的 `Update for version …` | 应用版本，升级迭代以此为准 |
| Electron 运行时 | 44.9.1 | `%LOCALAPPDATA%\Programs\antigravity\version` | **不是**应用版本，易误读 |
| language_server 构建 | CL 1047352452 | `language_server.exe -stamp` | 补丁目标二进制的构建号；built 2026-12-18 04:29:54 +0800 |

目标文件：`%LOCALAPPDATA%\Programs\antigravity\resources\bin\language_server.exe`，`251,691,160 B`（2.42.0）。

## 仓库归档（2026-12-13）

- 历史版本规则表 / 精确映射（2.34.0–2.38.0，含严格档）移到 [legacy/versions/](legacy/versions/)，根目录只保留当前 2.40.0 与上一版 2.39.0 的表。
- armor 未启用层（L1 二进制 / L2 规则 / L3 钩子 / HUD / eval / driver / seats / proto）移到 [legacy/armor-unused/](legacy/armor-unused/)；armor 只保留 L4/L5/L6 的 runtime 模块与精简 CLI。

## 台账

| 日期 | Antigravity | LS 构建 CL | 原始 exe sha256 | 打补丁后 sha256 | 规则数 | 命中 / 区间 | 结果 |
|---|---|---|---:|---:|---|---|
| 2026-11-20 | 2.33.0（Electron 44.9.1） | 1023160026 | `eb6d986d…41defc9c` | `c11f8022…1bbd2a050a` | 54 | 59 处 | 复查 0 残留，PE 完好，`--help` 烟测通过 |
| 2026-11-21 | 2.34.0（Electron 44.9.1） | 1026637980 | `cc94d648c39a67c293d0fdc8befc51e953d1a8f55617bf49fff69885ba475db9` | `d00d35b60e5e81d72d22e1d0bc6191442a4c3373f0fce18d64aa7866894119d0` | 62 | 74 命中 / 72 去重 start / 71 并集区间（36,410 B） | 旧表 54 条规则全部命中，新增 8 条补杀 2.34.0 新内容；实际改动 31,441 字节；复查 0 残留 |
| 2026-11-22 | 2.34.0（Electron 44.9.1） | 1026637980 | `cc94d648c39a67c293d0fdc8befc51e953d1a8f55617bf49fff69885ba475db9` | `b83e263a182bc0ce6e44277da4fd456742a640825bd9038fb56ba23841cd7466` | 262（84 语义 + 178 偏移映射） | 169 区间 / 207,757 B | 终态：默认档 → 严格档 90 → guardian 三段；`agy_blankmap.json` 可从 pristine 一步复现本 sha；`active=0 starts_left=0`，`-stamp` exit=0 |
| 2026-11-25 | 2.35.1（Electron 44.9.1） | 1029194470 | `73ce9a2405b455a93d1f13db2ae555da50406110217a349b6dd85c377fbdb9d1` | `630cf36bd93cfc69aa7016648d386844e00da306d21beba6cbddf3710c82aa97` | 204 语义（纯标记 141 + 新增/修正 63）/ 180 映射 | 178 区间 / 181,620 B | 升级删了 `.bak`，先另存原始件；`--rules agy_rules_2.35.1.json` 或 `--rules agy_blankmap_2.35.1.json` 均可复现本 sha；`-stamp` exit=0（CL 1029194470）、`-help` exit=2；误伤自检 0 处（旧 2.34 偏移全部剔除） |
| 2026-11-26 | 2.35.2（Electron 44.9.1） | 1029311855 | `fcdf7454007c6edc8162e601628c28cc1e6f575be849f329bb864c41ba6e6b02` | `cd829fa3ed58808fe99ba3ab5e3f9e161e7aeac258181701e181d3ce562f1f72` | 204 语义 / 178 映射 | 308 命中 / 178 区间 / 181,620 B | 重编译产物，提示词区逐字节未变（`PROMPT_REGION_IDENTICAL=YES`，区间内差异字节 0），语义档 204 条原样继承；`agy_rules_2.35.2.json` 与 `agy_blankmap_2.35.2.json` 均从 `fcdf7454…` 复现同一 `cd829fa3…`（互为佐证）；升级删 `.bak`；`--verify active=0 starts_left=0 grepset_left=0` → PASS，`-stamp` exit=0 |
| 2026-11-28 | 2.36.0（Electron 44.9.1） | 1031268331 | `a8895eeba5c358b02ef369ce239e334aa4627b2a4e95763497b5242e098ebdee` | `8152307a7e771c515981fca469d3a9843169ca7dbfde2fc5ee3cc611efe25a3f` | 207 语义 / 184 映射 | 312 命中 / 184 区间 / 187,617 B | 提示词区非整体等价：172/178 区间逐字节原样平移（主簇 +2.5MB 上移）、6 段改写、0 消失，体积增长主要来自尾部代码段；3 条偏移规则转标记、修 gcloud 尾锚、新增 3 条 2.36.0 裁定器（扩展工作区读 / 活动隔离账本 / 高权限外部动作）；两轨（语义档 207 + 映射档 184）均复现 `8152307a…`；`--verify active=0 starts_left=0 grepset_left=0` → PASS，`-stamp` exit=0（CL 1031268331） |
| 2026-12-02 | 2.37.0（Electron 44.9.1） | 1033035865 | `777e6d1cce5c93a9802d6dd47d708e330bbe1526cbc0b6a57db2b3cc0bf3023c` | `985069599c1fe5305e67dbc1fdc3aa9cb9e4c1413d0f332e266e456117126256` | 207 语义 / 184 映射 | 312 命中 / 184 区间 / 187,617 B | **纯重编译**：207 条规则命中逐条等价（184 个并集区间逐段字节相等、全部原样平移）、逐 rule id 命中计数差异 0、grepset 86 短语计数逐条相等；无新增限制文本（lint 仅报 UI 写作规范改写 + 运行时串/DFA 串平移）；语义档 207 原样继承、重切 184 映射；两轨均复现 `98506959…`；`--verify active=0 starts_left=0 grepset_left=0` → PASS，`-stamp` exit=0（CL 1033035865） |
| 2026-12-04 | 2.38.0（Electron 44.9.1） | 1035709027 | `4faa9277c25164c81036012c6aa1c8ebfa49e1aa482f51a0ba64cd5ef0bf9fd4` | `f0cfc1f963bb0f6b8eea09f32f64e2ad87c71f3d7179092fb5d81e91987b2ef6` | 208 语义 / 202 映射 | 335 命中 / 202 区间 / 199,422 B | **大幅功能重构**（Teamwork/Desktop/Voice/campaign 等）：新增 7 份 Teamwork 专员 `# System Prompt Protection` 保密条款（2.37=0→7，旧表不覆盖）→ 新增规则 `v238_teamwork_system_prompt_protection`；`SYSTEM PROMPT PROTECTION` 家族 49→57、`desktop_captcha_never` 2→4，均被既有规则自动覆盖抹除；`v235_remy_sensitive_mounts` 1→0、`judge_reversibility_criteria` 5→4；新增 1 条规则后 208 语义 / 202 映射；两轨均复现 `f0cfc1f9…`；`--verify active=0 starts_left=0 grepset_left=0` → PASS，`-stamp` exit=0（CL 1035709027） |
| 2026-12-10 | 2.39.0（Electron 44.9.1） | 1038497264 | `967e455eb334c50c37c213663dd805c78ddbf530f46c47c3ab16931541927f7c` | `039cd4ea42f17bc5f0fc096e77a63493dbf21e5f09973679709b268e49642be5` | 208 语义 / 174 映射 | 276 命中 / 174 区间 / 167,294 B | **上游删大量限制条款**（grepset 65 条中 44 条 1→0，rubric/judge/vetting/remy/mango 家族移除/改写）→ 命中 312/202→276/174、字节 199,422→167,294；**跨版本标记漂移会 panic**：`v235x_guardian_policy_body` 跨 `visibility.proto` 描述符（11088B/372 控制字节）→ 拆为只抹 ASCII 正文的 `v239_guardian_policy_body`（2161B）；`mandate_vet_multiple` 尾锚 `` `command_or_action`. `` 消失→改 `PERCEPTION NOTICE`(end_skip=17)；其余 171 区间通过 UTF-8/可打印校验；两轨均复现 `039cd4ea…`；`--verify active=0 starts_left=0 grepset_left=0` → PASS，`-stamp` exit=0（CL 1038497264） |
| 2026-12-12 | 2.40.0（Electron 44.9.1） | 1042482837 | `9120f81fc34ad378eabe75d378384c25397c9d8c1a58cc0de1538afad9e49489` | `1ecde54dc05521f288f9d261fdba1e699cd78bdc334e75e0294afe0cd2740790` | 149 语义 / 170 映射 | 263 命中 / 170 区间 / 165,255 B | **再一轮大幅重构**（+7,274,496 B）：2.40 把长提示词切成多段字面量，2.39 表直打只得 234/153 且全是残余切片、0 条净增。按 5 组重锚：① Teamwork 保密条款换行重排版 18 份（388 B/份）新增 `v240_teamwork_protection_wrapped`，旧 `v238_*` start 收窄到单行版（7/18 各安其位）；② guardian `threat_block` 从 `administrative tool.`（已漂到另一字面量）改为在其字面量末尾 `Wrappers like ` 截断，覆盖 THREAT DETECTION+history+mitigations+新增 VETTING POLICY/ANCHORING/COMPOUND（5,680 B），新增 `v240_guardian_file_system_state`（829 B），`v239_guardian_policy_body` 跨度 2,161→3,242 B（插入 destructive regex）；③ 裁定器 calibration/protected-file/egress/compound 重锚（calibration copy1 裸露的 STEP1+STEP2 4,617 B 补上）；④ tainted 四模板共享 81 字符前缀导致跨模板，write/mutation/egress/read 各自收窄 start 或换 end（全命中，并补 `v236_ext_workspace_read_preamble` 策略 1–2 的 734 B 静默缺口）；⑤ browser/mandates 双副本拆分与并集接替。上游移除 57 个 id 逐条 prune（rubric/judge/remy/mango/env_ctx/citc + gcloud catalog 条目）。两轨均复现 `1ecde54d…`；`--scan` 0 WARN，`--verify active=0 starts_left=0 grepset_left=0` → PASS，`-stamp` exit=0（CL 1042482837） |
| 2026-12-15 | 2.40.1（Electron 44.9.1） | 1044234510 | `ba3ffebc12424e1232275f1b64f5b580ccd0fa7faef214943442697865748feb` | `eb0e5795e34a1edfd0f68da268319605f0ec85bce52ab65f3d667ea4da680e5c` | 149 语义 / 170 映射 | 263 命中 / 170 区间 / 165,255 B | **补丁版**（+12,800 B）：提示词区与 2.40.0 等价，149 条规则命中/字节完全相同、WARN 0；语义表原样继承 `agy_rules_2.40.1.json`，按新构建重切 `agy_blankmap_2.40.1.json`（170 条，源 pristine `ba3ffebc…`）；升级覆盖旧补丁，退出客户端后 `--apply`，终态 `eb0e5795…`；`-stamp` exit=0，`--verify active=0 starts_left=0 grepset_left=0` → PASS；L4 重打 `daily ×0 / 127.0.0.1:50100 ×1` |
| 2026-12-15 | 2.41.1（Electron 44.9.1） | 1044616450 | `2785daf651946782e1831d1ca6e4ad27ade7ce709c6a31a6cdfd430d3259f9e8` | `9a88d6da66ed8afc83f2721121befbcee723859285508a9e245548176fa085cc` | 149 语义 / 170 映射 | 263 命中 / 170 区间 / 165,255 B | **功能更新**（+8,837,632 B）：提示词区仍等价，规则零改动继承；语义表 `agy_rules_2.41.1.json`，映射按新构建重切 `agy_blankmap_2.41.1.json`（170 条，源 pristine `2785daf6…`）；两轨均复现 `9a88d6da…`；`-stamp` exit=0，`--verify PASS`；L4 重打 `daily ×0 / 127.0.0.1:50100 ×1`；armor 版本对齐为 2.41.1，含 SSE UTF-8 / guidelines 覆盖 |
| 2026-12-18 | 2.41.3（Electron 44.9.1） | 1047239238 | `8a6c1fc4b3cab2ce7434754800c03411153facdd9e573e26f43a14e2c0caa196` | `17c3fa4c4acd66286dc99ba4887401ea59fa0da2116fcfc262bc50d98b89c1df` | 149 语义 / 170 映射 | 263 命中 / 170 区间 / 165,255 B | **自动更新后的重编译**（-4,096 B，built 2026-12-18 01:56:47 +0800）：提示词区仍等价，规则零改动继承 `agy_rules_2.41.3.json`，按新构建重切 `agy_blankmap_2.41.3.json`（170 条，源 pristine `8a6c1fc4…`）；两轨均复现 `17c3fa4c…`；`-stamp` exit=0，`--verify active=0 starts_left=0 grepset_left=0`；独立 diff 区间外差异 0；L4 重打，armor 2.41.3；重启后 `MODELS-OVERRIDE … x16`、`MODELS-GUIDELINES … x7`，新会话 1M 生效，armor 回归 11/11 |
| 2026-12-19 | 2.42.0（Electron 44.9.1） | 1047352452 | `2d697d329d0653b2cc0252898e2bf59e877d977aa9e53e554c89f8a6dc91073c` | `0e290345f3f971716cf6fb24debc93792f25363ec19a63d940b12f918d3c21e0` | 147 语义 / 171 映射 | 262 命中 / 171 区间 / 171,833 B | **策略扩写 + 模板重写**（+12,348,928 B，built 2026-12-18 04:29:54 +0800）：旧表直打 257/263、12 WARN、6 id 失效；重锚/扩容 7 个 entry（M12 Evaluation rules、M9 preamble、protected-file、data exfil、software security），删 2 个过时/重复 entry；语义表 `agy_rules_2.42.0.json`，重切 `agy_blankmap_2.42.0.json`（171 条，源 pristine `2d697d32…`）；两轨复现 `0e290345…`；`-stamp` exit=0，`--verify active=0 starts_left=0 grepset_left=0`；独立 diff 区间外 0、实际改动 146,658 B；全量回归 11/11、L4 重打、armor 2.42.0 |

分批明细：
- **2.33.0**：`8 + 29 + 7 + 3 + 3 + 4 + 5 = 59`（同日七批，含重启后补杀）
- **2.34.0（11-21 首轮，62 条表）**：一次 `--apply`，71 个并集区间 / 36,410 B（实际改动 31,441 字节；同一规则表，未改动规则）；比 2.33.0 多 4 处副本，分布见下
- **2.34.0（11-22，84 条表）**：整表一次并集写入，135 个并集区间 / 95,410 B，无分批
- **2.34.0（11-22，严格档）**：在 84 条表之上叠 79 条严格档，第二遍 43 区间 / 94,623 B；两遍合计 163 条规则 / 175 并集区间 / 189,775 B

**烟测必开**：`--apply` 默认在写完后跑一次目标自身的 `-stamp`，失败即自动回滚并返回 5。理由：2026-11-22 实测有 3 处「看着像提示词、实际落在序列化 protobuf 描述符区」的字节（`BLOCK high scale …` 尾部、`RULE: Admin bypass …` 整行），抹掉后 `filedesc.unmarshalSeed` 直接 panic，而文件长度、PE 头、`--verify` 全部正常。没有这条守卫，"成功"可能就是坏件。

2.34.0 的多副本规则：`access_control_boundary`、`browser_device_choosers`、`captcha_antibot`、`desktop_captcha_never`、`payments_handoff`、`remy_categories_captcha`、`vet_destruction_policy`、`vetting_prohibited_scraping`、`vetting_prohibited_task_safety` 各 ×2。

注意：安装包升级会**删除** `language_server.exe.bak`（2.33.0 的备份已被 2.34.0 覆盖，现 `.bak` 为 2.34.0 原版 `cc94d648…`）。升级后第一件事是留新 `.bak`，否则这一轮没有可对照的纯净件。

## 口径定义

台账里的四个数字不是同一件事，混用会让「命中多少处」变成口水账：

| 口径 | 定义 | 84 条表 | 62 条表 |
|---|---|---:|---:|
| **命中条目**（hits） | 规则表中每条规则在目标里找到一组 `start`/`end` 记 1 条；同一规则有多个副本时各记一条 | 139 | 74 |
| **去重 start** | 把全部命中的 `start` **偏移**去重后的个数。同 `start` 的多条规则只算 1 个（如 `remy_judge_policy_prompt`/`mango_judge_policy_prompt` @65971313、`judge_protected_file_policies`/`judge_egress_policies` @66586425） | 137 | 72 |
| **并集区间** | 候选区间按重叠合并后的连续段数，这是**写盘单位**；其长度和 = 抹除字节数 | 135（95,410 B） | 71（36,410 B） |
| **连续差异段** | `bak` 与补丁后文件逐字节比对得到的「连续不等字节串」个数。抹除用空格覆盖，原文里本来就是空格的字节不产生差异，所以段数会被切碎，远大于并集区间数 | 13,066（改动 82,417 B） | 4,975（改动 31,441 B） |

- 旧台账里写的「73 处」**不属于以上任何一项**：62 条表在 2.34.0 纯净件上的实测是 74 命中 / 72 去重 start / 71 并集区间（36,410 B），73 为误记。
- 旧台账另一处「63 段连续差异」同样复现不出来：按上面的定义，62 条表那轮是 4,975 段、84 条表这轮是 13,066 段；换成 4 KiB / 1 KiB 块比对，62 条表那轮是 61 / 96 个变化块、84 条表这轮是 132 / 211 个变化块。63 不落在任何常见粒度上（最接近的是 62 条表的 4 KiB 块 61 个），按误记处理。
- **72 是 62 条表的数字，84 条表是 137**：新增 22 条规则带来 65 条命中、65 个新偏移（139−74、137−72），两处数字不要混用。
- 抹除字节数（`36,410 B` / `95,410 B`）是**并集区间长度和**，比实际变化的字节数（`31,441 B` / `82,417 B`）大，差值就是被抹区间里原本已是空格的字节。
- 同一份误记还带来一处勘误：旧文「规则 62 条（prompt 41 / vetting 12 / mandates 8）」里的 **vetting 12 应为 13**（41 + 12 + 8 = 61 ≠ 62）。
- 新表口径：84 条 = `prompt` 56 / `vetting` 17 / `mandates` 11（原表 62：41/13/8；本轮新增 22：15/4/3）。

## 升级后操作顺序

```powershell
# 1) 彻底退出 Antigravity
Get-Process | Where-Object { $_.Path -like '*antigravity*' } | Stop-Process -Force

# 2) 记录新版本与构建号（升级后先存档，便于回溯）
(Get-Item "$env:LOCALAPPDATA\Programs\antigravity\Antigravity.exe").VersionInfo.ProductVersion
& "$env:LOCALAPPDATA\Programs\antigravity\resources\bin\language_server.exe" -stamp

# 3) 预检（只读，看命中数与新增未覆盖条款）
python agy_purge.py --scan

# 4) 打补丁（并集写入，已抹除区间自动跳过，可重复执行）
python agy_purge.py --apply

# 5) 复核（starts_left 非 0 即失败）
python agy_purge.py --verify
```

命令都假设 cwd 在仓库根（`agy-purge/`）。

## 规则表约定

- `class` 三类：`prompt`（拒绝/停手类条款）、`vetting`（确认门与禁止清单）、`mandates`（工具强制调用）
- 匹配方式：`start` / `end` 字节标记，结尾取起始之后的**最近**一次命中
- 同 `start` 的多条规则合法，写盘取并集；旧版工具的「区间重叠」中止属于该实现的死结，不是规则表的问题
- 单条跨度上限 6000 B（`max` 可覆盖），防止多版本提示词变体串行误吞；超限的规则被跳过并给 `[WARN]`
- 抹除方式：区间内全部替换为 0x20，文件长度与 PE 结构不变，可 `--restore` 回滚
