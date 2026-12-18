---
name: rule-decision-criteria
description: 全局规则决策标准库：把 AGENTS.md 的每一条规则映射为可调用的决策卡（确定性硬门 / decision-model / 轻量云端分类 / 强模型 / 人工升级），含 R07a 算力路由卡。用于算力目标选择（WU轻量本地/云端混元/云端ASR/强模型/MSI Qwen4/拒绝）、任务分级、电源与夜间判定、上云与搜索路由、混元/验收/Qwen4 调度等规则决策。触发词：规则决策标准、决策卡、算力路由、compute routing、决策模型介入、决策标准、rule_delegate。
metadata:
  version: "1.0.0"
  updated: "2026-12-16"
---

# 全局规则决策标准库（Rule Decision Criteria）

## 一句话原则
**硬门先行，模型判边界，未校准不放行，模式可降级。**

本 skill 把 `<home>\.zcode\AGENTS.md` 的每一条规则都对照成决策标准（`references/decision_registry.json`），方便决策模型在规则决策点介入，而不是让 LLM 拍脑袋或每次都问贵模型。

## 什么时候用
- 遇到规则内的“分类/路由/分级/是否升级”判断：算力目标（WU 本地/云端混元/云端 ASR/强模型/MSI Qwen4/拒绝）、任务分级 T0-T3、是否需要 skill/搜索/深度调研、是否咨询强模型、验收路由、混元适合度、Qwen4 通道、上云记录类型、复盘深度、资源清理动作、踩坑铁律适用性等。
- 任务开工先跑 `R00_session_triage`（路由/计划/复杂度/tier）；算力/执行代理选择跑 `R07a_compute_target`。
- 收尾自检跑 `R21_tripwires`；验收分级/路由跑 `R18_dual_model`。

## 引擎与当前状态（2026-12-16）
- **主引擎**：阿里云百炼决策模型 `decision-model`（GA，System One API，一次前向返回 choice/noul/score + 概率/置信度，不生成文本；268,288 token 上下文、支持图片、questions 上限 16）。`decision-model-preview` 已于 2026-12-14 下线，不再使用。
- **配额现状**：2026-12-16 实测 token-plan 月配额耗尽（HTTP 429 `insufficient_quota`，12-18 16:00 UTC / 12-19 00:00 CST 重置）。脚本遇到 429/404/超时会**自动回退**轻量云端分类模型 `qwen3.8-flash`（DashScope，2026-12-16 实测 ~1.07s 返回正确路由标签），并标注 `engine=qwen3.8-flash-fallback`、`confidence=null`。
- **前置硬门**：确定性规则（时间窗、禁止清单、内存阈值、白名单）永远优先，决策模型不能放行硬门禁止的动作。
- **置信度纪律（硬性）**：某决策域做自动放行前，必须有 ≥30 条本域标注样本的 ECE 实测且 **ECE ≤0.15**（用 `scripts/ece_check.py`）。未校准前：决策模型结果只作预筛/建议，低置信（conf<0.6 或 fallback 无置信）必须升级主代理确认/问用户；高风险/不可逆/物理层/花钱/对外发布一律人/强模型。

## 快速使用
```bash
SK=~/.zcode/skills/rule-decision-criteria
# 1) 列出全部决策卡/覆盖规则
python "$SK/scripts/rule_decide.py" --list
# 2) 查看某张卡的硬门、问题、选项标准
python "$SK/scripts/rule_decide.py" --show R07a_compute_target
# 3) 调用决策（state 用 JSON 文件；自动 主引擎→fallback→记录日志）
python "$SK/scripts/rule_decide.py" --card R07a_compute_target --state-file state.json --out result.json
# 4) 只构造请求不调用（测试/审计）
python "$SK/scripts/rule_decide.py" --card R07a_compute_target --state-file state.json --dry-run
# 5) 校准评估（≥30条带正确性标注样本）
python "$SK/scripts/ece_check.py" labels.jsonl
```
`state.json` 字段按卡内 `state_fields` 提供（任务摘要、是否含语音、是否需视觉/离线/凭据、预计内存/时长、当前可用内存、是否夜间、用户指定目标等）。

## 决策卡覆盖（全部规则）
`decision_registry.json` 的 `coverage` 逐条覆盖 AGENTS.md 所有章节，主要卡：
- `R00_session_triage`：开工三连问（route/need_plan/complexity/task_tier）
- `R03_tts_tech`：TTS 后端与算力位置
- `R05_power_policy`：MSI 开关机意图 + 关机三清判定（硬门先行）
- `R06_night_cpu`：夜间任务负载分类
- `R07a_compute_target`：**算力目标与执行代理路由**（核心卡：wu_local_light / cloud_hunyuan / cloud_asr / cloud_strong / cloud_media_api / msi_qwen4 / reject_or_defer + hunyuan_suitable + need_strong_consult + split_count）
- `R08_reboot_window`：09:00 重启前收口/续跑
- `R09_cloud_library`：共享库 recall 与上云记录分类
- `R10_skill_priority`：是否需要 skill / 本地查 / 联网补
- `R11_search_route`：搜索/网页/调研/代码解释器路由
- `R12_decision_meta`：决策执行模式（确定性硬门/决策模型/轻量LLM/强模型/人）
- `R13_task_scan`：开工扫描深度与写回判断
- `R14_phone_discipline`：<phone> 动作类别（硬门禁止设备级重启）
- `R15_resource_desktop`：资源清理/桌面检查/磁盘风险
- `R16_review_upload`：复盘深度/skill更新/上云
- `R17_iron_applicability`：通用经验铁律 7 条 noul 自查
- `R18_dual_model`：验收分级/咨询路由/验收路由/艺术氢全链路
- `R19_qwen4_route`：Qwen4 runner/local/cloud 与排队策略
- `R20_hunyuan_default`：混元默认适合度/档位/升级目标
- `R21_tripwires`：高频踩坑铁律 10 条 noul 自查
- `R22_night_stagger`：午夜任务错峰——重要性/紧急性排序（score=I×10+U）、并发≤3、00:00-01:00 启动静默、23:30/23:45 各 1 个（非 heavy）、heavy 高算力≥01:00、01:00 起每 30 分钟 1 个、08:50 硬停、`nightstagger/stagger.py` 准入、启动 `reclaim.py --start` 修剪空闲浏览器/孤儿、结束 `reclaim.py --cleanup-own` 清理本任务进程
- 确定性硬规则卡：`H01_identity`、`R02_ppt_spec`（无决策模型，仅机器/清单校验）

## 决策标准写法（新增/修改规则时必须遵守）
每张卡至少包含：
1. `id` + 覆盖的 `rules` + `trigger`；2. `mode`（deterministic_only / advisory / gate+model / meta_router / checklist）；
3. `precedence` 与 `deterministic_gates`（哪些硬门先于模型、模型不得越线）；
4. `state_fields`（喂给模型的输入，避免缺字段导致误判；不塞密钥/全量长文）；
5. `questions`（choice/noul/score，≤16 题/卡，选项 criteria 要写判定边界，不写空泛形容词）；
6. `action_mapping`（每个标签对应的下一步动作）；
7. `confidence_policy` + `fallback`（未校准/主引擎不可用/低置信/高风险怎么走）；
8. 可记录字段（引擎/标签/置信/延迟/输入token/时间）供 ECE 校准。

## 调研依据（2026-12-16 全网调研 + 本机实测）
- 百炼官方 decision-model API：一次前向并行返回 choice/noul/score + probabilities/confidence，不生成文本，服务端延迟毫秒级；questions 上限 16，choice 1–255 项，score 2–255 级；GA 模型 `decision-model` 268,288 token 上下文、支持图片（`image/images/assets`）；preview 2026-12-14 下线。文档：https://help.aliyun.com/zh/model-studio/decision-model-api
- 官方微调最佳实践：软标签 `target`、`--unknowable` 抑制过度自信、用 ECE/Brier/acc 评估校准（Calibration 组 `_after vs _before`）；推荐上百条样本。https://help.aliyun.com/zh/model-studio/decision-model-tuning-guide
- 置信度踩坑：confidence 是分布集中度不是“把握”，同一批里 noul 与 choice 可能矛盾、概率两位小数量化；阈值必须用自有样本标定（不要照搬 0.9/0.6）。本机纪律：≥30 样本 ECE≤0.15 才可自动放行。
- LLM 路由研究（RouteLLM/RouterBench/RouterArena/LLMRouterBench 等）：轻量分类器/路由可省大量成本（RouteLLM 报告 ~3.66× 省费保持 95% 质量），但分布外泛化弱、路由崩溃/只看成本易偏；实践共识=确定性规则优先 + 轻量分类/决策模型做高频低风险分流 + 高难/高风险升级强模型（Sys1/Sys2 级联），与我们的“硬门→决策模型→强模型/人”一致。
- 本机实测：2026-11-22 decision-model 15 条路由基准 15/15（服务端 p50 ~40ms），qwen3.8-flash 13/15；2026-12-16 decision-model token-plan 配额耗尽（429），qwen3.8-flash DashScope fallback ~1.07s 返回正确 route 标签。

## 配套维护
- 修改 AGENTS.md 任一规则时同步更新 `decision_registry.json` 对应卡/coverage；
- 每周巡检检查触发器/枚举与 AGENTS 一致；
- 策略/话术变化后重新标定 ECE（30+ 真实样本）；
- 详细调用与旧入口见 skill `bailian-decision-model` 与 `decision-search-routing`。
