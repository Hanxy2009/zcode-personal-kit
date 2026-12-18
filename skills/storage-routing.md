---
name: storage-routing
description: 本地编排机存储分流总闸——按数据类型自动选 C/U397(SSD)/KESU2(云盘HDD)/KESU1(归档HDD)，卷标定位绝不按盘符。任何任务要落盘产物、建索引库、做备份、迁大文件、清盘前先加载本 skill。触发：存哪/落盘/分流/迁移/归档/备份落点/C盘瘦身/索引库放哪/HDD随机读。
---

# 存储分流（本地编排机 · 2026-12-13 定版）

## 一、铁律

| 介质 | 卷标（唯一锚点） | 只放 |
|---|---|---|
| C: NVMe 237G | —（系统） | 热工作集：活跃会话/工程、`.zcode`、`db.sqlite`、软件安装、WPS 挂载区 |
| D: 固态U盘 238G | **U397** | **随机读密集专用**：SQLite/FTS 索引库、filehub DB、活跃小文件集、rescue 热副本、解包/渲染缓存 |
| F: 移动硬盘 466G | **KESU2** | **顺序读写**：`clouddisk\share`（高中资源/产物库/收发）、`clouddisk\backup`（备份汇聚）、日镜像 |
| E: 移动硬盘 466G | **KESU1** | 静态归档：`archive\`（历史会话产物/冷备）、`b-house-data`（<site-b>镜像层） |

- **绝对禁止**：按盘符（<data-drive>:/<data-drive>:/F:）硬编码定位——盘符会漂移（2026-12-11 事故：KESU1↔KESU2 对调，备份脚本静默写错盘）。一律卷标或本 skill 脚本。
- **HDD 禁止随机读密集负载**：把 DB/索引/频繁小文件扫描放 KESU1/KESU2 = 异响与慢查询的直接来源。
- 大批量迁移只在 **09:05–11:00 黄窗**；23:30–06:40 夜间不跑大批量；08:50 前收口（09:00 定时重启）。

## 二、自动分流脚本（唯一入口）

`<home>\bin\storageroute.py`

```bash
python <home>\bin\storageroute.py check            # 三卷挂载状态（挂载=YES + 盘符）
python <home>\bin\storageroute.py resolve index     # -> D:\indexes（无该卷则 exit 3）
python <home>\bin\storageroute.py where "filehub 索引"  # 关键词 -> 类别
python <home>\bin\storageroute.py list              # 全部类别
```

类别：`hot / workspace / index / db / rescue / scratch / active-small / share / output / backup / meta / archive / bhouse / cold`

**调用纪律**
- 落盘前先 `resolve`；**退出码 3 = 目标卷未挂载**，任务必须失败退出并报告，**不得回退到任意盘符**（回退=静默写错盘，历史事故根因）。
- 脚本只读卷标不改分区；挂载判定用 Win32 `GetVolumeInformationW`，无 powershell 依赖。

## 三、典型任务 → 落点

| 任务 | 落点 |
|---|---|
| 新建 FTS/SQLite 索引、filehub 检索库 | `resolve index` → D:\indexes |
| 渲染缓存、解包、中间产物 | `resolve scratch` → D:\scratch |
| 交付物/对外共享/高中资源 | `resolve output|share` → F:\clouddisk\share |
| 备份汇聚、ZCode 日镜像 | `resolve backup` → F:\clouddisk\backup |
| 历史会话归档、冷备 | `resolve archive` → E:\archive |
| <site-b>机镜像层 | `resolve bhouse` → E:\b-house-data |
| 活跃工程/会话 | 留 C，不路由 |

## 四、开工前置检查（必做）

```bash
python <home>\bin\storageroute.py check
```
- 期望 `ssd/cloud/archive` 全 YES。若 `cloud/archive` = NO：**先查物理层**（硬盘电源/USB 线/盘盒），不得改盘符硬编码绕过。
- **09:00 定时重启后必查**：2026-12-13 09:02 实测两块 KESU 硬盘在关机瞬间掉盘（NTFS 140「设备不存在」刷屏），重启后未重新枚举；物理重插才恢复。此类掉线不得当成"盘坏了"或"数据丢了"。
- **2026-12-15 补充**：KESU1/KESU2 是**同一个 USB3.0 双盘位盒**（VID_2109&PID_0561，UASP，端口 19）的 LUN0/1，整盒 reset 会一起掉盘（UASPStor 129、disk 153/51、Ntfs 140 刷屏）。已关 USB 选择性暂停/硬盘休眠/PCIe ASPM 并写 `EnhancedPowerManagementEnabled=0`；若备份时仍 reset，优先换 USB 口/线/盘盒。详见 skill `wu-hardware-stability-audit`。
- 掉盘期间：**禁止**删除/迁移任何仅存于该盘的唯一副本（如 rescue 清理、备份轮转）。

## 五、坑表

1. **盘符漂移**：12-11 KESU1/KESU2 对调 → `backup-local.ps1` 硬编码 E: 静默写到空盘（rc=0）。修复=卷标解析。任何脚本新增落盘逻辑必须卷标化。
2. **rc=0 不等于成功**：备份后必须抽验落点文件数/最新 mtime。
3. **robocopy 退出码 1 = 有文件复制成功**（非失败）；计划任务 LastTaskResult=1 可能只是 robocopy 语义，需看日志确认。
4. **元数据小文件**：`clouddisk\meta` 只放清单/指针，不放 DB（随机读）。
5. **rescue 包**：`D:\rescue-20261211` 属 SSD 冷备；清理前必须确认源盘（KESU2）在线且校验完好。
6. **WU 每日 09:00 重启打断 CIFS 会话**（2026-12-15 实测）：<nas-device> fstab 的 5 条 cifs 挂载中 `/mnt/usb/wu-backup` 报 `Stale file handle`（其余 5 条 live；不是 IP 变化，WLAN DHCP 在 .116/.216 间漂移）。修复=`umount -l <挂载点> && mount <挂载点>`；长期=systemd automount 或 09:10 remount timer + `ls` 探活。不要用 `du -sh /mnt/*` 测（会卡在 stale cifs 上 600s+），用 `du -x` 或逐挂载 `timeout 8 ls`。
7. **同盒不互备**（2026-12-15 盘点固化）：E=KESU1、F=KESU2 同属一个 USB3.0 双盘位盒（VID_2109&PID_0561，UASP）→ 盒 reset 会一起掉盘；F 上的备份汇聚不能把 E 当第二份，关键数据须另有异机/异地副本（<site-b> restic / MSI HDD）。全家庭分层/落点总表见 workspace `存储重构方案-20261215.md`（12-15 实测）。
8. **CIFS 3.1.1 新挂载即 Stale**（2026-12-16 实测）：<nas-device> fstab `//<lan-ip>/wu-backup` 默认协商 SMB3.1.1 时 `mount` rc=0 但 `ls` 立刻 Stale file handle；改加 **`vers=3.0`** 后正常（备份 `/etc/fstab.bak-20261216-wu-backup`）。排查顺序：WU 侧 `net use` 测共享本身 → <nas-device> `dmesg|grep CIFS` → 换 vers。**探活必用 `mountpoint -q <dir>` 或 grep /proc/mounts——`ls <空目录>` 对未挂载点也返回 0（12-16 `题库` 未挂载被 ls 误判 OK，12:05 已 `mount` 补挂；现 5/5 MOUNTED）**。
9. **大目录搬迁/校验别用全量 SHA256**（2026-12-16 实测）：USB HDD 上 Python sha256 随机读仅 ~10–13MB/s，143G×2 会跑数小时。可接受门禁=①路径+大小集合全等 ②`robocopy src dest /L /E /NJH /NJS /NDL /NP /XX` 元数据 0 差异 ③抽样 ≤20 个小文件（≤2MB）SHA256 0 mismatch；通过后才删源。Python 处理 >260 字符路径要加 `\\?\` 前缀（否则 WinError 3 让校验中途报错）。
10. **12-16 落地后的布局变化**：`F:\clouddisk\backup\msi`（156.71GB）已迁 `E:\archive\cold\backup-msi`；`E:\b-house-data` → `E:\b-house-data._pend_20261216`（delta 在 `E:\b-house-data-delta-20261216`，meta 在 `E:\b-house-data-meta`）；8096 filehub 已停且 `run-bhouse.cmd` 已改名 `.retired-20261216`；SMB 共享 `wu-bhouse-data` 已删、<nas-device>对应挂载已撤（fstab 注释）；<nas-device>现 5/5 MOUNTED（题库 12:05 补挂）。`D:\rescue-20261211\backup/share` 已改名 `*._pend_20261216`（18 个 D 独有文件在 `D:\rescue-keep-20261216`）。待 2026-12-19 后删 D 侧 `_pend_`、7 天后删 E 侧 `_pend_`。

## 六、关联

- `wu-private-cloud`（云盘运维/备份脚本细节）、`safe-cleanup`（清理口径）、`remote-wake-control`（无关电源纪律）
- 事实源：memory `hardware-status.md` 存储段（每次状态变化即更新）
