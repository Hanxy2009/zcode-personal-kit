---
name: storage-refactor
description: 全家庭/多设备存储重构固定流程（盘点→分类商讨→方案→白天实施→两轮验收→收尾/日历）。触发：存储重构、全家庭存储盘点、磁盘容量规划、换盘迁移、存储分层、存储优化、盘满清理规划。日常落盘规则用 storage-routing（本 skill 管一次完整重构）。
---

# 存储重构固定流程（storage-refactor）

> 固化来源：2026-12-15/16 WU 全家庭存储盘点 → 方案（opus-5.5/GLM-5.4 双咨询）→ 白天实施（混元脚本）→ verifier-deepseek 两轮验收 PASS。
> 分工：**storage-routing** = 日常「东西放哪/卷标定位」铁律；**本 skill** = 一次完整存储重构的 7 阶段流水线。
> 范本（可直接对照）：`workspace/<session>/存储重构方案-*.md`、`facts-盘点-*.md`、`白天实施方案-*.md`、`实施报告-*.md`、`复盘-*.md`、`consult.json`。

## 何时用
- 用户要求：存储重构 / 全家庭或全屋存储盘点 / 磁盘容量规划 / 存储分层/分类商讨 / 换盘·迁移·清理回收 的方案或实施。
- 只问「某个文件放哪」→ 用 `storage-routing`，不加载本 skill。

## 铁律（摘自实战，违反返工）
1. **先证第二份再动**；删除永远是最后一步，优先 `改名 ._pend_YYYYMMDD` → 观察 3 个重启周期（D/F 类）或 7 天（E 归档类）→ 再真删；日历写清待删日期。
2. **门禁硬失败**：G0 任一不满足即停并写报告（不「先做着看看」）。`ls <空目录>` 会假成功 → 挂载探活一律 `mountpoint -q` 或 grep `/proc/mounts`。
3. **卷标不盘符**：脚本一律按卷标解析（`storageroute.py`），未挂载 exit 3 不回退。
4. **介质匹配**：NVMe/SSD 随机读（活跃工程/DB/索引/scratch）；HDD 顺序读（大文件/归档/备份/媒体）；exFAT 不存唯一副本；SD/eMMC 不做存储节点；**同 USB 盒的两块盘不得互为备份**。
5. **慢介质不全量哈希**：USB HDD 上 sha256 仅 10–13MB/s。搬迁校验 = 路径+大小集合全等 + `robocopy /L /E /NJH /NJS /NDL /NP /XX` 元数据 0 差异 + ≤20 个 ≤2MB 小文件抽样 SHA256 → 全 0 才删源；全量哈希仅用于可信快速盘（restic check 等）。
6. **长路径**：Windows Python 任何 walk/stat/open/remove 先包 `\\?\` 前缀，否则 >260 字符 WinError 3（会让整目录校验报错/漏计）。
7. **不可逆命令由主代理执行**：ren / 删源 / 停服务 / 改 fstab；混元只做脚本草稿/报告草稿；强模型咨询只做小 turn 裁决。
8. **窗口**：大批量 09:05–11:00 黄窗；08:50–09:05（09:00 重启）不启动；23:30–06:40 不做非开发高负载；MSI 23:00–06:40 禁开机；不碰红线（MSI 电源/<phone> 重启/黑苹果盘/03:30 备份）除非用户拍板。
9. **口径写清**：卷容量 GiB（Get-Volume）vs 文件级 10^9 GB，差 ~7%；文档标注测量时间与「实测/记录」。
10. **偏差如实记**：方法变了（如 SHA256→robocopy/L+抽样）必须写进报告偏差节，不把抽样说成全量。

## 固定 7 阶段（每阶段产物 + 门禁）

| 阶段 | 做什么 | 产物 | 退出判据 |
|---|---|---|---|
| **P0 上下文** | 读 memory `hardware-status.md`；`<cloud-cli> recall "存储 盘点 规划"`；pull 最近存储报告（11-30/12-05/12-11/12-13…）；确认设备表/在线/策略窗口 | 上下文清单（写进 facts 头部） | 设备清单与旧结论拿全 |
| **P1 实测盘点** | 在线探测（ping/ssh直连/tailnet/adb）；`Get-Volume/Get-Disk/Get-Partition/Get-PhysicalDisk`；WU/MSI/<pi-node>/<nas-device>/手机逐台：容量·已用·余量·介质·文件系统；`scripts/scan_sizes.py` 扫 Top 目录（跳过 reparse、支持长路径、带时间戳）；与卷用量对账（偏差>10% 先怀疑工具）；链路速率（ping/scp 记录/实测）；不可达设备用带日期记录并标「未验证」 | `facts-盘点-<日期>.md` + `work/*.txt` 原始扫描 | 设备/容量/介质/在线/链路/内容分布六项齐全；不可达有依据+日期 |
| **P2 分类商讨** | 数据归类：热/温/共享/冷备/端侧；列 ≥4 个实质取舍（每项：选项/推荐/最大风险/回退）；双咨询 `consult-opus55`（产品/取舍）与 `consult-glm54`（架构/成本）——失败重试/降级显式写 `consult.json`；分歧列出两方理由采其一；**用户拍板记录** | `consult.json`（含 choice/confidence/reversible + 分歧与采纳） | 用户拍板 1–5 项写入方案 §8 |
| **P3 方案定稿** | 目标架构=4 层+2 闸（L0 热=L0 C；L1 随机读 SSD；L2 温/归档/共享；L3 异地/离线 + 端侧）；「数据类别→主副本→第二副本→禁止落点」映射表；可回收清单 A（低风险有第二份）/B（需拍板）；分批执行表（窗口/前置/门禁/验收/回退）；3-2-1、监控水位、日历待删 | `存储重构方案-<日期>.md`（含 §8 拍板） | verifier PASS（见 P5） |
| **P4 实施** | 白天 09:05–11:00；G0 门禁 → Step A/B/C → G9；可拆分子任务（脚本草稿/报告草稿）派 `wb-hunyuan`（核对 STATUS/MODEL 首两行）；见下「实施清单」 | `白天实施方案-<日期>.md` + `实施报告-<日期>.md` + work 证据 | G9 数值与门禁全过 |
| **P5 验收** | `acceptance.py start --kind general --task ... --criteria ...` 预注册判据；`verifier-deepseek` 独立验收（nonce 原样带回）；FAIL→修复→复验（≤2 轮）；报告含 nonce+verdict → `finish --verdict PASS`；报告 output push | `.zcode/acceptance/<task>.report.md` + verdict.json | acceptance `pending_status: done` |
| **P6 收尾** | 四段式复盘（技术流程/难点坑/抽象方法/一般经验）→ `<cloud-cli> context save`；文档 `output push`；更新 memory `hardware-status.md` + `publish-memory`；坑表进 `storage-routing` + `publish-skill`；待删 `_pend_` 写日历 | 复盘 MD、上云回执、memory/skill 更新 | 上云成功 + 日历写明 |

## 实施清单（P4 细化）

**G0 门禁（全过才动手）**
```powershell
python <home>\bin\storageroute.py check                 # 三卷 YES
Get-Volume | Where-Object DriveLetter                        # 余量快照
fsutil dirty query E: ; fsutil dirty query F:               # 无损坏
# chkdsk /scan 需管理员：UAC 静默 RunAs + 写日志（不 -Wait）；F 466G 约 66s、E 44s
# 近 24h Ntfs140/disk51/153 = 0；restic snapshots --no-lock 可读
# 挂载探活（<nas-device> ocssh）: mountpoint -q <dir>（不要 ls 空目录！）
```
**Step 模式**
- **只改名待删（rescue/过期镜像）**：先 robocopy /L 双向差异 → `新文件`（D-only）复制保留到 `<盘>:\rescue-keep-<日期>\` → 其余标 `较旧的`（对方更新，过时）随 `_pend_` 观察；`ren x x._pend_YYYYMMDD`；保留约定不动的小目录（如 meta）。
- **整目录搬迁（F→E 等）**：`work/scripts/move_msi_backup.py` 同款：robocopy 复制 → 路径+大小集合相等 + robocopy /L 元数据 0 差异 + ≤20 小文件抽样 sha256 → 逐项删源 → 去掉空源目录 → 更新 README（用 Python 写文本时防 `\a`/`\b` 控制字符，写后扫描 ord<32）。
- **restic 仓库核对**：`restic check --no-lock`（10s 级）；覆盖=全部快照 `paths` 并集（**不是 latest**；分批快照一定要并集）；`os.walk` 要加 `lp()` 长路径前缀否则漏计；uncovered 隔离到 `*-delta-<日期>` 不删；restore 抽样会带原 ACL/UtimesNano 权限错（属正常，注明）。
- **停被 watchdog 守护的服务**：停进程 + 改启动脚本名（如 `run-bhouse.cmd`→`.retired-YYYYMMDD`）+ 撤 SMB 共享（需提权 `Remove-SmbShare`）+ 撤对端挂载/注释 fstab（先备份 `/etc/fstab.bak-YYYYMMDD-*`）。
- **CIFS**：SMB3.1.1 新挂载即 Stale → fstab 加 `vers=3.0`（wu-backup / 题库 两行都已加）；`/proc/mounts` 或 `mountpoint -q` 复核。

**G9 收尾快照**：storageroute 三卷 YES；Get-Volume 差值；fsutil dirty；24h 事件 0；端口/挂载；`_pend_`/keep/delta 存在；写报告。

## 脚本与工具（本机）
- `scripts/scan_sizes.py`（本 skill 附带）：递归扫顶层目录体积/文件数；跳过 reparse；`\\?\` 长路径；用法 `python scan_sizes.py D:\ E:\`。
- `<home>\bin\storageroute.py`：卷标/类别路由（storage-routing）。
- `<home>\bin\restic\restic_0.17.3_windows_amd64.exe` + `~/.config/cloud-auth/bhouse_repo_pass`（<site-b> restic）。
- <nas-device> SSH：`workspace/1793809115297-.../ocssh.py run|get|put`（SFTP stat 坏，走 exec cat）。
- 验收：`~/.zcode/skills/dual-model-acceptance/scripts/acceptance.py`。
- 混元：`wb-hunyuan`（`STATUS: DONE / MODEL: hy4flash-free`；只回传文本/脚本，不改文件）。

## 坑表（实战）
1. **扫描器静默漏数**：深度截断/不跳 reparse/无 `\\?\` → 与卷用量对账发现（D rescue 94G 误报 2.88G；coverage 漏 4 个长路径文件）。
2. **ls 空目录假阳性**：`timeout 5 ls /mnt/usb/题库` rc=0 但未挂载 → 用 `mountpoint -q`。
3. **USB HDD 全量 SHA256 10–13MB/s** → 改 robocopy /L 元数据 + 小文件抽样。
4. **长路径 WinError 3**：Python walk/stat 加 `\\?\`（`lp()`），否则校验报错或漏计。
5. **抽样别抽大文件**：top10 最大文件哈希会拖数十分钟 → 只抽 ≤2MB。
6. **Git Bash heredoc 吃反斜杠**：`\\a`→BEL、`\\b`→BS、`\\U`→UnicodeError → 用 raw/chr(92)；写文档后扫描控制字符。
7. **改名不释放空间**：`_pend_` 只是可回退观察；真正释放靠观察期后删除（写日历）。
8. **中文输出/编码**：PowerShell 重定向为 UTF-16LE；restic 输出 decode('utf-8','replace')；Python `PYTHONIOENCODING=utf-8`。
9. **restore 日志 Fatal**：UtimesNano Access denied（父目录时间戳）≠ 数据失败；描述时注明。
10. **报告数字必须回到原始 JSON/日志**：verifier 会逐项对照（文件数/大小/耗时/挂载数）；生成后回读一遍。

## 与其他 skill 关联
`storage-routing`（日常落盘铁律/类别/坑表）、`wu-private-cloud`（备份脚本）、`wky-agent-cloud`（上云）、`dual-model-acceptance`（咨询/验收状态机）、`remote-wake-control`（MSI 电源窗口）、`safe-cleanup`（清理口径）。
