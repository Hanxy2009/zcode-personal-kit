# ZCode Personal Kit · 个性化 Agent 编排配置方案

一套经过生产验证的 **AI Agent 编排 personalize 配置**：规则驱动的 AGENTS 指令集、子代理角色分工、双模型验收状态机、ASR 同音词纠偏、token 成本治理、午夜错峰排程。全部来自 8GB 轻量编排机 + GPU 推理机 + 多节点家庭的真实运行。

> 配套：家庭算力硬件架构见 [home-compute-fabric](https://github.com/Hanxy2009/home-compute-fabric)；本地 LLM 网关见 [qwen4-local-stack](https://github.com/Hanxy2009/qwen4-local-stack)。

## 组成

| 目录 | 内容 | 说明 |
|---|---|---|
| `AGENTS.example.md` | **全局规则集**（核心） | Token 纪律/电源策略/夜间错峰/资源闸门/验收机制/模型路由/铁律——每条都经过真实故障教训提炼 |
| `agents/` | 子代理角色定义 | verifier（独立验收）/ consult（强模型咨询）/ qwen4 双档 / night-dispatcher（午夜调度）等 |
| `acceptance/` | 双模型验收状态机 | `acceptance.py`（start/finish 状态机+nonce+判据 sha256 校验）+ Stop hook 防伪造 |
| `decision-cards/` | 规则决策标准库 | 每条规则的决策点做成可调用卡：硬门先行 → 决策模型判边界 → 低置信升级强模型/人 |
| `hooks/` | UserPromptSubmit/Stop hooks | ASR 提示注入、验收闸门、夜间调度指引 |
| `asr-lexicon/` | ASR 同音词纠偏 | 词表 JSON + 扫描器 + hook；语音输入错词（<nas-device>/<local-llm>/闲时任务等）理解层映射 |
| `tokenopt/` | Token 成本治理 | KPI 统计脚本 + 夜批模板 + 账本模板 |
| `nightstagger/` | 午夜错峰排程器 | `stagger.py`（排程/准入）/ `reclaim.py`（内存修剪/进程清理）/ policy.json |
| `workbuddy-bridge/` | 免费池子代理桥 | OpenAI 兼容桥 + watchdog，接混元免费池（0 credits） |
| `skills/` | 存储分层方法论 | storage-routing / storage-refactor |

## 核心机制

### 双模型验收（执行者不自证）
```
开工：acceptance.py start --criteria-file 判据.md   → task_id + nonce
完工：verifier 子代理 clean context 逐条验收（JSON 须带 nonce）
收口：acceptance.py finish --verdict PASS --report 报告  → Stop hook 校验判据 sha256
```
FAIL 修复后复验最多 2 轮；两轮未过须用户决定。防"执行者自评 PASS"。

### 规则决策卡
每条运行规则的决策点做成卡：确定性硬门（模型不得越过）→ 决策模型判边界 → 低置信/高风险升级强模型或人工。例：算力路由卡（本地轻任务/云/MSI GPU/拒绝）。

### Token 预算制
会话预算 ≤1.5B、请求保险丝（每 turn ≤35 次）、回灌上限（子代理 ≤2k）、账本跨会话交接——8GB 机器跑多 Agent 的生存纪律。

### ASR 同音词纠偏
语音输入同音错词的理解层映射（含语境门控与红线：不改原文/路径/命令/数字）。

## 使用

这些文件按个人环境定制（路径/主机名/账号已占位符化）。取需要的模块按 AGENTS.example.md 中的说明接入你的 Agent 运行时（ZCode / Claude Code / 其他支持 hooks 与子代理的框架）。

## 许可

MIT。样例中所有密钥、域名、内网地址、账号均已占位化。
