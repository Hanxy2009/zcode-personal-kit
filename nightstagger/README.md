# nightstagger — WU 午夜任务错峰排程工具

把 23:00–24:00 分配的夜间任务按「重要性优先、紧急性次之」排序，并错峰到整夜时段，
避免 7–8 个 ZCode 会话挤在 00:00–01:00 把 `shared-local-tasks` 共享运行时压到
RPC 180s 超时而触发 `watchdog_recycle`（2026-12-16 00:06 事故）。

## 文件

| 文件 | 作用 |
|---|---|
| `policy.json` | 唯一参数真源：并发≤3、23:30/23:45 各 1 个（非 heavy）、**heavy 最早 01:00**、00:00–01:00 静默、01:00–07:30 每 30 分钟 1 个、08:50 硬停、准入阈值、`reclaim` 修剪参数 |
| `stagger.py` | 排程 + 准入检查 CLI |
| `reclaim.py` | 启动内存修剪（空闲浏览器 + 孤儿进程，只 EmptyWorkingSet）与结束清理本任务进程树（`--cleanup-own`） |
| `test_stagger.py` / `test_reclaim.py` | 回归测试 |
| `example_tasks.json` | 示例任务 JSON |

## 用法

```bash
# 1) 23:00-23:30 排程（任务 JSON 字段：id,title,importance 1-5,urgency 1-5,est_min[,deadline"HH:MM"]）
python <home>\bin\nightstagger\stagger.py --tasks tasks.json --out NIGHT-PLAN-20261216.md --json-out NIGHT-PLAN-20261216.json

# 2) 每次启动前做准入检查：exit 0=GO；exit 2=WAIT（看 reasons）
python <home>\bin\nightstagger\stagger.py --admit

# 3) 启动时修剪别人内存（空闲浏览器+孤儿进程，只 EmptyWorkingSet）
python <home>\bin\nightstagger\reclaim.py --list
python <home>\bin\nightstagger\reclaim.py --start

# 4) 任务结束清理本任务进程树（先用账本记录 PID）
python <home>\bin\nightstagger\reclaim.py --cleanup-own "1234,5678"

# 5) 回归测试
python <home>\bin\nightstagger\test_stagger.py
python <home>\bin\nightstagger\test_reclaim.py
```

排序公式：`score = importance × 10 + urgency`（重要性优先、紧急性次之）。
同分按重要性、紧急性、预估时长、id 排序。最高分非 heavy 任务在 23:30/23:45 启动（各 1 个），
其余从 01:00 起每 30 分钟 1 个；**`heavy:true`（或 `compute:"high"`）高算力任务最早 01:00 启动**；
任意时刻并发 ≤3；所有任务结束 ≤08:50。
任务 `est_min > 240` 会提醒拆分；无法在 08:50 前排下的任务标 `deferred`。

夜间 CPU 时段：23:00–00:20 100%、00:20–06:40 50%、06:40 后 100%（`power_policy.json` `cpu_night.phases`）。

## 准入阈值（读 zguard 状态）

`status.json` 必须新鲜（≤90s）、`available_mb ≥ 600`、`zcode_procs ≤ 72`；
且当前时间必须在允许槽位（23:30–23:45 或 01:00–08:50），00:00–01:00 静默区一律 WAIT。

改阈值/容量：编辑 `policy.json` 后无需重启任何服务（脚本直接读）。
