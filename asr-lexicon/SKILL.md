---
name: asr-homophone-lexicon
description: 用户语音输入(ASR)同音词联想表与自动纠偏——当用户提示疑似语音转文字、出现同音错字/模型名误写/专有名词误识别（<nas-device>、<local-llm>、闲时任务、GLM、omni、百炼、Tailscale 等），或需要维护/验收 ASR 纠偏词表时调用。含 UserPromptSubmit hook、AGENTS 硬规则、离线扫描器与语料证据。
---

# ASR 同音词联想表（agent 理解层纠偏）

## 一句话职责

把用户语音输入造成的**同音/近音错词**在“理解层”还原为规范词，让 agent 正确执行任务；**不改写用户原文**，不靠猜改路径/命令/凭据，高置信直接理解、中置信看上下文、有歧义才问。

## 稳定触发机制（2026-12-17 已落地，三层）

1. **UserPromptSubmit hook（每次用户输入自动触发）**
   - 脚本：`<home>\.zcode\hooks\asr_prompt_hint.py`
   - 配置：`<home>\.zcode\cli\config.json` → `hooks.events.UserPromptSubmit`
   - 行为：读取 stdin 的 `prompt`，用词表精确匹配；命中并通过上下文门控时，输出 `hookSpecificOutput.additionalContext` 注入一段提示；**无命中/异常一律静默 exit 0**；不改写 prompt、不阻断会话；实测 46–76ms/条（`python -S` 启动）。
   - 生效时机：config.json 的 hook 注册在 **重启 ZCode / 新开会话** 后加载（AGENTS.md 规则同）；当前已运行会话若未见提示，重启即可。
   - 提示文案已限定：“仅辅助理解，不改写原文、路径、命令、代码、数字、URL 或凭据”。
2. **AGENTS.md 硬规则（每会话默认加载）**
   - 见 `<home>\.zcode\AGENTS.md`「ASR 同音词理解与纠偏」小节。
   - 负责 hook 覆盖不到的：未见过的变体、上下文判断、歧义确认边界、用户纠错后的词表回写。
3. **本 skill + 词表 + 离线扫描器（按需查全表/维护）**
   - 全表：`references/homophone_table.json`（机器可读，v1.6.0 共 100 条，唯一真源）与 `references/homophone_table.md`（人读）
   - 离线扫描：`python <home>\.zcode\skills\asr-homophone-lexicon\scripts\asr_scan.py "<文本>"`（可加 `--fuzzy` 做拼音扩展）
   - 混淆集：`references/confusion_sets.md`；方案依据：`references/sources.md`

## 处理协议（agent 收到提示后）

| 情况 | 动作 |
|---|---|
| `high` 置信专名/模型（<nas-device>、<local-llm>、GLM、omni、百炼、Tailscale…） | 直接按规范词理解并执行；**不修改用户原文/文件内容**；回复中自然使用规范词即可 |
| `medium` 置信（闲时任务←显示任务/限时任务、寻路←巡路、黑白←黑板…） | 结合上下文门控判断；确认语境吻合再按规范词理解；不吻合则按字面义 |
| `low` 软归一（DeepSeek、待办、登录…） | 只做理解层归一，不当作错误纠正，不改原文 |
| 歧义会改变执行、涉及不可逆/花钱/物理操作/凭据/删除 | **先用一句话向用户确认**，不猜 |
| 路径、命令、代码、URL、数字、版本号、引用文本 | 一律按字面处理；即使音近也不得擅自替换 |

**不适用于**：用户明确说“只出方案/等口令”、用户原文就是要引用错字、或纠正会改变原意的场景。

## 词表速览（高置信优先，完整见 references）

| 规范词 | 常见误识别 | 处理 |
|---|---|---|
| <nas-device> | <nas-variant-2>、<nas-variant>、<nas-variant>、<nas-variant>、<nas-variant> | 高置信，直接按<nas-device>理解 |
| <local-llm> / <local-llm> | 千文四、千文字、千文 | 高置信/中置信（看模型语境） |
| GLM | grm、GRl5.3、GRl | 高置信（模型/版本语境） |
| omni（qwen3.8-omni-flash） | onmi、ommi、ommiflash | 高置信 |
| 百炼 | 百练 | 高置信 |
| Tailscale | Telescale、talescale、tale scale、tail scale | 高置信 |
| 闲时任务 | 显示任务、现实任务、显示人物、现实人物；限时任务（ZCode 语境） | 中置信 + 上下文门控；排除“实时显示任务进展” |
| 寻路 / 不操作 / 接管 | 巡路 / 不愁住 / 接轨（玩家AI语境） | 游戏语境高/中置信 |
| 红屏 / 黑白 / 科技树 | 红瓶 / 黑板 / 科技书 | 刷机/排版/RTS 语境 |
| 复用 / 显存规划 / 借助 / 3500词 / 自审查 | 服用 / 现存规划 / 接助 / 3500次 / 自审察 | 高/中置信 |
| 会话 | 绘画、回话（绘画无条件） | 高置信；本机无绘画任务，全部按会话理解 |
| 连接/中断/空闲 | 链接（wifi/平台/SSH）、终端（开发终端）、空间（避免电脑空间） | 中置信 + 语境门控，排除分享链接/终端窗口/存储空间 |
| 英文音译 | 托肯/偷肯→token、克劳德→Claude、欧普斯→Opus、吉特哈布→GitHub、优艾→UI、爱批→API、扣的→code、巴格→bug、瑟弗→server、派森→Python、沃克巴迪→WorkBuddy、迪普西克→DeepSeek 等 30 条 | 防御性：精确命中+语境门控；尚无本机语料命中 |
| 组卷网 | （负例）出卷网 | **禁止**把组卷网改成出卷网 |
| 研读/监视器/RustDesk/Tavily/NapCat | 研度/检视器/rust desk/tavili/那cat | 高置信或上下文门控 |
| 一版/占用率/海防炮台/写盘/标明 | 一般/占用欲/海放炮台/洗盘/表明 | 需视频版次、硬件监控、RTS、磁盘、上传标注等上下文 |
| 这类人物（→任务）/千万次（→<local-llm>）/登录台（→登录态） | 需云端 ASR、本地模型、浏览器登录等上下文门控 | 避免字面义误伤 |

## 全网方案依据（摘要）

采用轻量“规则精确命中 + 上下文门控 + 低置信交 Agent/用户”的路线，对应业界分层做法：
1. 解码前热词/上下文偏置（本机无法改 ZCode 输入源，未采用）；
2. 解码后规则/纠错词表（本 hook 实现，精确、毫秒级、可追溯）；
3. 拼音混滑集扩展（离线 `asr_scan.py --fuzzy` 与 `references/confusion_sets.md`，用于发现新变体，不直接自动替换）；
4. 低置信才交给语义判断/用户确认（由 AGENTS 规则与主模型完成，零额外模型调用）。

开源参考：`asr-polish`（变体分级+guard+证据）、`asr-hotword`（拼音音素匹配+黑名单）、`phonofix`（词典语音键+冲突消解）、`asr-enhancer`（领域词表+LLM 润色）；云厂实践（火山引擎纠错词、腾讯云热词+LLM 校对）均强调“防误杀、A/B/C 对照、低置信才调 LLM”。详见 `references/sources.md`。

## 维护与新增条目

1. 发现新错词：先确认语料证据（原句、上下文、出现次数），再写入 `references/homophone_table.json` 的 `entries`：
   - 必填：`id`、`canonical`、`variants`、`pinyin`、`category`、`confidence`、`auto_apply`、`hook_hint`、`require_any`/`exclude`（防误杀）、`note`、`evidence`
   - 新增后运行 `python scripts/render_table_md.py` 重新生成 MD（源脚本在 workspace `scripts/` 时可复制；或直接用 `asr_scan.py` 验证）。
2. 回归测试（必须）：
   - `python ...\asr_scan.py "在设置里把千文四模型分配给本地千文字"` → 应命中千文四/千文字 → <local-llm>，不应重复提示“千文”；
   - 负例：`python ...\asr_scan.py "实时显示任务进展，解码速度"` → 0 命中；
   - hook 手测：`echo '{"prompt":"全面读取<nas-variant-2>的开发上下文"}' | python <home>\.zcode\hooks\asr_prompt_hint.py` → 输出含 `<nas-variant-2> → <nas-device>`；
   - 无命中输入必须零输出、exit 0；纯 ASCII 缩写 CRI 不得命中 `TRANSCRIPT` 内的子串。
3. 周巡检/会话挖掘时（`session-context-mining`）把新 ASR 错词回填本表；每次更新后同步<nas-device>：`<cloud-cli> publish-skill asr-homophone-lexicon --domain media-voice --with-assets`。

## 验收清单（P0）

- [ ] hook 已登记到 `config.json` 的 `UserPromptSubmit`，`hooks.enabled=true`；手测 1 条命中 + 1 条无命中均通过；
- [ ] 高置信样例（<nas-variant-2>、<nas-variant>、千文四、grm、onmi、百练、talescale）全部命中且提示正确；
- [ ] 上下文门控：`实时显示任务进展` 零命中；`计费接轨` 不映射接管；`组卷网（不是出卷网）` 不误改；
- [ ] 词表 JSON 可解析、MD 与 JSON 条目数一致；AGENTS.md 已备份并含新小节；
- [ ] 全流程无额外模型调用，单次 hook < 200ms；异常静默 exit 0。

## 坑表

1. **短英文缩写子串误伤**：`CRI` 会命中 `TRANSCRIPT`、`omni` 类小写嵌入模型串（`qwen3.8onmi`）又不能强制词边界——hook 只对“全大写≤4 字符”加词边界。
2. **中文子串重复提示**：`千文四` 命中后不要再提示 `千文`；用最长匹配去重。
3. **正常搭配**：`实时显示任务进展`、`计费接轨`、`可以切换` 属正常表达，必须用 exclude/require_any 门控。
4. **字面义**：`服用`/`科技书`/`红瓶`/`黑板` 在字面语境不改；只在满足业务上下文词时提示。
5. **hook 只能提示不能改 prompt**：`additionalContext` 是给模型的辅助信息；不要试图在 hook 里替换用户输入（会破坏原文与审计）。
6. **hook 必须静默容错**：词表缺失、JSON 错、超时、无 stdin 都要 exit 0 无输出；绝不能阻断会话。
7. **词表真源只有一份**：改 JSON 后记得复制/发布到 skill 目录；MD 是生成物，不要手改后不同步。
8. **“组卷网（不是出卷网）”是负例**：不要把组卷网改成出卷网；也不要在该句注入任何“出卷网→组卷网”提示。

## 关联

`session-context-mining`（发现新错词）、`skill-registry`（L2 登记）、`capswriter-voice-input`（MSI 侧语音输入链路）、`wky-agent-cloud`（上云发布）、`dual-model-acceptance`（实体验收）。
