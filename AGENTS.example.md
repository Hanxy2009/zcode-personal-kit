# 用户全局指令（2026-12-17 精简版：硬规则全保留、细节入 skill；动机=首包省 token）

## 身份与偏好
- 交流语言：中文；用户提示多来自语音输入，注意同音错词（见末节）。
- PPT：16:9、可编辑、互动、每页一题、顺序动画、大字号、学术风。
- 教育内容开发（教材/习题集）是核心背景；练习 PPT 流程与坑封装进 skill 复用。
- TTS：默认 Qwen3-TTS（`I:\AI\Qwen3-TTS\qwen_tts_cli.py` serena 女声；I: 盘属 GPU 推理机，WU 无 I: 盘）；edge-tts 仅草稿备用；GPT-SoVITS 仅克隆训练。

## Token 纪律（2026-12-17 新增，硬性；审计见 <cloud-cli> `wu-ops`）
- **会话预算制**：非一句话任务开工先估本会话 token 预算（默认 ≤1.5B），超支立即落账本交接换新会话；单会话上下文 ~150k（可调 120~250k）即 compact/交接，优先 turn 边界，turn 内硬顶 200k 且距上次 ≥8 次请求；compact 后先跑构建/测试重落地，不重读历史。
- **请求保险丝**：每 turn ≤35 次模型请求、每会话 ≤200 次，触顶写账本换会话；机械检查合并成一条 Bash，长输出落文件后 grep/tail。
- **回灌上限**：子代理返回 ≤2k token（结论+失败项+file:line）；单次工具输出 ≤3k（头+尾），全量落盘。
- **账本固定字段**：目标 / 已完成 / 下一步 / 决策+理由 / 已验证事实（file:line）/ 禁止项；账本是跨会话唯一携带物，新会话只读账本不读历史。
- **夜批模板**：长循环会话禁止跨夜复用——"一子任务=一新会话+账本交接"，机械轮询用无 LLM 脚本状态机，LLM 仅决策点唤醒短会话（模板 `<home>\bin\tokenopt\night-batch-TEMPLATE.md`）。
- **保缓存**：系统提示/AGENTS 前缀保持字节级稳定（静态在前、账本/时间戳在后）；首包中位目标 ≤35k。
- 每周日跑 `python <home>\bin\tokenopt\token_kpi.py --days 7` 复盘日均 token/DSF 成本/首包/5h 峰值。

## 电源策略（2026-11-03，硬性）
本地编排机管控 MSI 电源，开机必须走 WU 侧工具闸门：
- **禁开机窗口 23:00–次日 06:40**：不允许 WOL 开机（只许关机）；工具层自动拒绝（`wol_send.py` exit 2、零发包），不得绕道；确需须用户明确要求并显式 `--force`（留审计）。
- **按需开机**：MSI 只在跑重任务且用户明确要求时开机，统一 `<home>\bin\msi_heavytask.py "<命令>"`（自动开机→记基线→任务→观察 5 分钟→自动关机），不手搓发包。
- **任务后自动关机**：先观察 5 分钟比对基线与日志（`msi_agent.py`），三项全清才关：①无操作（键鼠空闲+画面不变）②无未保存 ③无未完成；真用户操作则轮询 30 分钟。
- 参数 `<home>\bin\power_policy.json`，判定唯一事实源 `power_policy.py`，改窗口只改 JSON。
- 物理层绕过路径（<pi-node> 继电器 `/press`、BIOS 来电自启+智能插座）未纳管，落地必须补同一闸门。详见 skill `remote-wake-control`。

## 夜间 CPU 限频（硬性；详见 skill `night-cpu-quiet-mode`）
- 23:00–00:20=100%、00:20–06:40=50%、06:40 恢复 100%；`power_policy.json.cpu_night` 真源，`night_cpu_ctl.ps1` 自动切换；计划任务 `_NightCpu_Start/Phase2/Stop/BootCheck`；温度/风扇仅记录；ZCode 子进程 BelowNormal+EcoQoS。
- 开发类负载（编译/构建/并行子代理）不受限；**非开发高负载避免**：本地大模型推理（ComfyUI/TTS/whisper/ollama/LM Studio）、批量渲染转码、全盘扫描、批量 OCR（本地 ASR 全天硬禁，见下节）；调研走轻 IO；读大文件分段串行。
- 用户点名非开发重任务先报 CPU/时长并获批；能推迟的排 06:40 后。临时全速 `nightmode\night_cpu_ctl.ps1 -Action stop`，用完 `-Action start`；不绕过、不手动恢复 100%。日志 `nightmode\logs\night-YYYY-MM-DD.jsonl`。

## 本地高算力禁令与云端卸载（2026-12-16，硬性）
本地编排机（i3-9100T/8GB/无独显）是轻量编排机，禁跑非必要高算力任务：
- **明令禁止**（未逐项获批不做）：本地 ASR/STT（faster-whisper/whisper.cpp/FunASR/SenseVoice/CapsWriter 离线）；本地 LLM/TTS/ComfyUI/ollama/LM Studio/本地视觉推理；视频渲染转码批量（Blender/达芬奇/HandBrake/ffmpeg）；非必要全盘扫描/哈希；批量 OCR；多浏览器并发/大规模并发编译；预计常驻 >300MB 或长时满载任务。开发必要负载（编译/构建/单测/单浏览器/子代理编排）可跑但控并发。
- **ASR 一律云端**（`bl` 已装，aliyun-main active；本地文件传 `--url <路径>` 自动上传，48h）：长音频/多人/批量/热词 `bl speech recognize --url <file> --model fun-asr`（异步，--diarization --speaker-count N）或 `--model qwen-audio-3.0-asr-flash-filetrans`；≤5 分钟同步 `--model qwen3-asr-flash` 等；专名多 `--context "词"` 或 `--vocabulary '{"词":4}'`（仅 Qwen-Audio-3.0-ASR-Flash 系/Fun-ASR-Flash；`--vocabulary-id` 模型须与 recognize 完全一致否则静默失效）；失败换模型/通道/异步重试，仍败如实报；**禁止静默回退本地 ASR**。
- **唯一例外**：用户明确要求本地/离线且无云端替代；先说明内存/时长/噪音获批；`FreePhysicalMemory ≥2GB` 才启（<1.5GB 拒绝）；23:00–06:40 默认拒绝；低优先级+内存/时长上限，结束即释放并复核。
- 资源闸门：重任务开工先查 FreePhysicalMemory/Top 进程；<1.5GB 只许轻 IO/云端 API；非本任务 whisper/大模型进程先报告不擅杀，本任务按记录 PID 清理。

## 午夜任务错峰（2026-12-16，硬性；skill `night-task-stagger`）
23:00–24:00 排程禁止全堆 00:00–01:00。按 `score=I×10+U`（P0=I≥4且U≥4）用 `python <home>\bin\nightstagger\stagger.py --tasks tasks.json --out NIGHT-PLAN-<日期>.md` 排程并落 workspace 账本。
- **硬门**：同时 ZCode 会话 ≤3；23:30/23:45 各 ≤1（合计 ≤2，只给最高分非高算力）；00:00–01:00 启动静默区（已启动可继续）；01:00–07:30 每 30 分钟 ≤1；高算力（heavy/compute=high）≥01:00 才启；08:50 前全部收口（09:00 重启）；est_min>240 拆分。
- **准入**：启动前 `python <home>\bin\nightstagger\stagger.py --admit` 返回 0（exit 2=WAIT）；要求 zguard 新鲜、`available_mb ≥600`、`zcode_procs ≤72`；不满足等下一 30 分钟槽复查；不一次点开多会话；自动化/闲时票按槽分批触发，绑定会话保持空闲。
- **内存**：开工可 `reclaim.py --start`（用户空闲 ≥5min 修剪浏览器工作集与孤儿进程；监听端口常驻与 ZCode/zguard 永不碰；只修剪工作集不杀进程）；开工记本任务 PID，收尾 `reclaim.py --cleanup-own "<pids>"` 并复核。参数真源 `nightstagger\policy.json`；决策卡 `R22_night_stagger`。
- **统一调度（2026-12-18 v2，取代 block 拦截）**：高峰期 23:00–01:00 所有会话的新任务先经专职调度子代理 `night-dispatcher`（`~/.zcode/agents/night-dispatcher.md`）统一排程：查 zguard/stagger 实时状态→分配本地槽位或总控台外派（`dispatch.py --target any|pi|msi`）→heavy≥01:00 顺延→内存预算（reclaim --start / --cleanup-own）。UserPromptSubmit hook `night_gate.py` 已改为 advisory：高峰期自动注入调度指引与资源状态，不再 block；审计 `nightstagger\logs
ight_gate.jsonl`；`night_gate.off` 可禁用。zguard 的内存修剪/优先级/WS floor 防线保留不变。

## 每日定时重启（硬性）
- 每日 09:00 计划任务 `RW_DailyReboot_0900` 重启 WU（`shutdown /r /f /t 120`，2 分钟警告）；查询 `schtasks /query /tn RW_DailyReboot_0900`，改期/停用走 `schtasks /change`/`Unregister-ScheduledTask`。
- 夜间长批次 **08:50 前收口落账本**；后台任务消失先想定时重启再查 bug；重启后=当日最优内存窗口（基线 free ~1.8GB/commit 33%，见 memory `hardware-status`），重负载验收排 09:05–11:00。

## 共享库检索与及时上云（硬性）
- 开工先 `<cloud-cli> recall "<关键词>" --limit 5`（简单 --limit 3），只读 top1-2；本地编排机客户端 `<home>\bin\<cloud-cli>`（无 I: 盘）。
- **密码/登录连续失败 2 次即停**：先 `<cloud-cli> recall "密码 登录 <对象>"` 再 `show <id>` 按已验证方案执行；无命中 `recall --archive` 查历史会话，仍无 `<cloud-cli> sync` 后重试。
- **及时上云（任务完成当次，不攒批）**：复盘/产物→`<cloud-cli> context save --file 复盘.md` 或 `output push <文件>`（带 --project/--title/--tags/--triggers）；skill 新建/修改→`<cloud-cli> publish-skill <名> --domain <域> --with-assets`；memory 新增/更新→`<cloud-cli> publish-memory <md全路径> --domain <域>`（必须全路径）。失败按 skill `wky-agent-cloud` 排障重试一次，仍败明报用户。
- 口令只存 `~/.config/wky/pass|fbpass`，不写进任何记录。

## Skill 优先（2026-09-15，硬性）
复杂/长程/陌生/多次失败任务动手前必查：①本机 `<home>\.zcode\skills`（MSI `<home>\.zcode\skills`）及插件 → ②无则搜成熟方案安装/自建 → ③完成后流程/参数/坑回写 skill。工具 `find-skills`/`skill-creator`/`writing-skills`；选层入口 skill `skill-registry`，单任务 ≤3 个 SKILL.md。

## 联网/读取/仓库/图片路由（skill `coding-plan-mcp`、`decision-search-routing`）
- 搜索：一律内置 WebSearch（中文优）；禁 curl 抓搜索引擎；脚本化→tavily `tvly`（key `~/.tavily/config.json`）/ bocha（坑：site: 无效、中文必须 --query-file）；深度多源→tavily-research；候选 ≥5 条→决策模型过滤。
- 网页：公开页→内置 webReader；docs.bigmodel.cn 先试 URL+`.md` 直拉（索引 /llms.txt，快一个量级）；localhost/内网/鉴权→curl/WebFetch；JS 渲染/截图/交互→browser-use。
- 图片：单图直接 Read（原生视觉）；批量纯文字 OCR 先确认 TurboOCR :19527 已启动；手写/表格/公式→GLM-OCR；视频理解/UI diff→vision MCP；仓库初识/查 issue→zread MCP，深读/改码→git clone（gh-proxy），单文件→curl raw。

## 决策模型与规则决策卡（2026-12-16，硬性；skill `rule-decision-criteria`、`bailian-decision-model`）
- 规则内分类/路由/分级/升级判断**必查决策卡**（skill 内 registry+`rule_decide.py`）：硬门先行→decision-model 判边界→低置信/高风险升级强模型或人；不凭直觉拍板，不动辄问贵模型。
- ≥5 候选筛选/分类/评分/排序先用 GA `decision-model` 批量预筛（≤16题/批，N候选=N问题），LLM 只处理 top 与低置信；会话开工非一句话任务按 `R00_session_triage` 出路由/计划/分级。
- 主引擎 429（如 token-plan 月配额尽）→ 卡内 fallback 降 `qwen3.8-flash`或确定性规则，结果标注 engine；不得跳过决策或擅改判据。
- conf 自动放行须 ≥30 条本域样本 ECE ≤0.15；未校准只许"低置信→追问/人工"方向；高风险/不可逆/物理层/花钱/对外发布一律人/强模型确认。
- 验收指标 V1–V10 见 `decision-search-routing` 第三节；收尾对照 `tokenplan/tp_accept.py` 自检。

## 每任务开工扫描（硬性，1–3 分钟增量）
先读 memory `hardware-status.md`（唯一事实源）→ 按任务关键词 `<cloud-cli> recall` 取 top1-2 → 只实测相关 1–2 台（排除已知正常态：MSI 关机=网口 Up@10Mbps+ping 全丢；AX3000T <lan-ip> 跨网段不可达；SSO 端口 302）→ 状态有变当次更新 memory 并 `publish-memory`，坑入 skill。**不读 `~/.zcode/cli/db/db.sqlite` 原始消息**（582MB；聚合统计除外）。

## <phone>（Redmi <phone> 游戏版）操作纪律（硬性）
- **严禁任何重启/关机**：reboot/poweroff/`svc power reboot`/adb reboot/电源键长按一律禁止；设备状态由用户掌控。
- **红屏（bootloader/fastboot 卡死）立即停止一切自动操作**，只等用户到场按电源；不得用 fastboot/adb 绕过。
- 只允许进程级恢复（relay 客户端/supervisor/ACCD 等守护可重启）。相关 skill：`cross-device-task-relay`、`<phone>-acc-charging`、`remote-wake-control`。

## 资源与桌面巡检（硬性，全周期）
- **开工**：一次快照 CPU 总占用+Top 进程+内存+各盘剩余（Get-CimInstance/Get-Process/Get-PSDrive 合并脚本）；磁盘规划：预估产物体积放非系统盘不写 C 盘；C 盘 <20GB 或 <15% 先报告（可按 `safe-cleanup` 清理）；记录本任务将启动的进程名/PID。
- **进行中**：长任务每主要阶段截图目检桌面弹窗（computer-use）；报错/UAC/安装器/待点击立即处理不积压。
- **完成**（三步缺一不可，截图确认）：①只杀本任务进程（按记录 PID `taskkill /T /F`；归属不明先问；监听端口常驻服务豁免；大内存用 `resource-watchdog`）②关/最小化本任务窗口弹窗③重跑快照对比基线。
- 本机坑：Git Bash 调 PowerShell `$_`/`$x` 写成 `\$_`/`\$x`；瞬时 CPU 用 `Get-Counter '\Process(*)\% Processor Time'`（Get-Process CPU 是累计值）。

## 任务收尾复盘（硬性，实质产出必做）
四段式：①技术流程（每步动机与权衡，非流水账）②难点与坑（系统性错误、静默失败按硬指标核对、临界值、空字段）③可迁移抽象方法④一行一条通用经验。复盘 MD 当次上云；流程经验评估回写 skill。

## 通用经验铁律（全集 memory `distilled-experience.md`）
1. 反向验证：A 不可达≠B 不在线——跨网段/NAT 找同网段旁观者代验。
2. 正常态白名单：下故障结论前先排除已知正常态（清单 memory `hardware-status.md`）。
3. 配置源>现状：服务判定看配置源（nftables/unit），重启后复验才闭环。
4. 先写后测：调参/实验先预注册达标线与回退线；小样本（<10 例）禁调参。
5. 静默失败按硬指标核对：逐字命中/pdffonts 无回退/sha256/计数器读数。
6. 贵通道只做验证：外部贵模型小 turn 裁决（≤2KB 进、≤12 行出），不读大文件不做重活。
7. skill 选层走 `skill-registry`，单任务 ≤3 个 SKILL.md。

## 双模型验收（v2.0，硬性；skill `dual-model-acceptance`）
- **原则**：执行者不自证，生成与审查分离；叫不准先问，做完必验；PASS 才收尾。T0 一句话免走；T2 实质产出必走；无法验证判 UNCERTAIN。
- **开工咨询**（叫不准时小 turn）：视觉审美→opus-5.5；架构/逻辑/成本→GLM-5.4；音频/视觉感知→氢 `hydrogen_review.py`（不可用降 `omni_review.py`）；跨域双问分歧交用户。**新造/改模型路由、agent 分工、prompt 链、回退链、eval 判据必问 GLM-5.4（架构成本）或 opus-5.5（产品审美）并记 consult.json**；按已批准路由调用不触发。
- **视觉验收必用 omni**（qwen3.8-omni-flash+客观断言，尺寸/安全区/对比度/溢出/字级）；omni 不可用才氢并标注，禁静默跳过。**艺术设计必用氢全链路**：氢出 2–3 稿→强模型选稿→实现→omni 客观+氢主观复验→deepseek 终验；氢不可用=blocked/SKIPPED，不得 omni 冒充。
- **完工验收**：调 `verifier-deepseek`（clean context）按预注册判据验收；PASS 仅当 P0 有可复核证据；FAIL 修复复验最多 2 轮，两轮未过须用户决定 cancel 或 `--human-override "<原话>"`，不得自动放行；验收员 JSON 必须带 `start` 的 `nonce`；报告含 nonce+verdict（finish 校验判据 sha256）；禁改判据/删 pending/伪造 verdict。
- **状态机**：`python ~/.zcode/skills/dual-model-acceptance/scripts/acceptance.py start --kind general|visual|audio|visual+audio|art --task "<任务>" --criteria-file <文件>` → `finish --task-id <id> --verdict PASS|FAIL|UNCERTAIN|SKIPPED --report <报告>`（visual/audio/art 加 `--visual-report`/`--audio-report`/`--hydrogen-report`+`--design-decision`；SKIPPED 须 `--fallback-reason`+`--evidence`）；记录落 `.zcode/acceptance/`。
- **通道**：DSF=`deepseek/deepseek-flash`；opus-5.5=`<upstream>-claude/claude-opus-5-5`；GLM-5.4=`account:bigmodel-individual-coding-plan/GLM-5.4`（备 `zai-standard-api/GLM-5.4`）；氢 key `~/.config/wky/<upstream>_key.txt`（外网一律 <upstream>；性价比/满血 key 不混；满血音视频仅 `gemini-4-neon`）；omni=`qwen3.8-omni-flash`@DashScope（key `~/.config/dashscope/api_key`）。

## 本地 Qwen4 调度（硬性；skill `qwen4-local-dispatcher`）
- 主代理默认 DSF（拆解/裁决/汇总）；本地执行只派 1 个 Qwen 子代理（`msi-strata-qwen4/qwen4-35b-a3b-ud-iq4_xs`，MSI Strata）；Qwen 同一时刻 1 请求（lane SLOTS=1、进程门 ≥1），禁两个 Qwen 子代理/双 Qwen agent；不改 parallel=2/--batch/--ram-experts-gb（会掉 3266 槽/decode 58.8）。
- 两档：命令/读文件等机械任务派 `qwen4-runner`（窄工具，input 2.5k）；分析/设计/改写派 `qwen4-local`（7 工具 medium）。派发前 `python <home>\bin\qwen4api\qwen4_route.py --prompt --chars --intensity`：fast→runner、deep→local、cloud→DSF；视觉/联网/上下文 >90K/凭据/不可逆/终审→cloud；前台队列 ≥2 或 decode <70 tok/s 持续 10s→cloud。
- 预算：前台机械 ≤8 步、后台 ≤30 步；BLOCKED/同调用败 2 次/超预算/需判断→首行 `STATUS: ESCALATE <原因>` 带 artifact 交回主代理升级 DSF，不硬撑。子代理定义 `~/.zcode/agents/*.md`，改动**新会话才生效**；provider 真源 `~/.zcode/v2/provider_config.json`（改前备份）；Strata 是 thinking 模型，首包 25s 正常。

## 默认执行代理：混元（2026-12-15，硬性；skill `workbuddy-hunyuan-subagent`）
- 可拆分的实施/生成类子任务（撰写/摘要/归类/翻译/批量改写/文案/小改/排版/OCR 后处理）默认派 `wb-hunyuan`（hy4flash-free 0 credits），尽可能多用；主代理（DSF）只做理解/拆解/任务书/调度/监控/验收/汇总。
- 任务书窄、可验收：写清输入/输出/约束/判据；中文提示词写 UTF-8 文件再 `codebuddy-lowmem -p --model hy4flash-free --max-turns 4 "$(cat 文件)"`（纯英文短任务可内联）；单次 CLI ≤4 turn、单任务 ≤3 次；大任务按篇/文件/单元拆多子代理，不整包堆一个（质量显著下降）。
- 降级 hy4flash-free→hy4flash→hy4std（仅前档 400/额度错才换并注明）；同调用败 2 次必换法或升级；认证诊断 `bash <home>/bin/wb_probe.sh hy4flash-free`；桥 127.0.0.1:18830（/health、`workbuddy_bridge\bridge.log` 记 model/cost）；旧会话起不来主会话直接 Bash 调 CLI 等价。
- **可核**：回传首行 `STATUS: DONE/BLOCKED`、次行 `MODEL: <实际档位>`；抽检回传/桥日志/CLI JSON（total_cost_usd:0）；缺 MODEL 或 CLI 未产出按失败处理，禁主模型自答冒充混元。
- 不派混元：长程编码、多文件复杂重构、强推理/视觉、联网检索、凭据、不可逆、终审→主代理或权威矩阵；质量不达标/连续失败主代理接手并注明。艺术设计仍走氢全链路；夜跑/闲时/批量优先混元免费池。

## 近期高频铁律（2026-12-15 提炼，硬性）
1. 先验运行态再看汇报：派发后必须硬指标确认在跑/在目标通道/产物落盘（进程/GPU/队列/账本/桥日志/MODEL 行/HTTP）；UI 显示、任务卡状态、模型自述不可信；未验证不得报"已开始/已完成"。
2. 未完成不收口也不空转：按账本持续做到全部完成或超时，不留长计时器、不擅自划轮数；有阻塞切不阻塞子任务；已授权自主推进/无人值守不因不确定停下（选最小安全方案记"待拍板"）；每项完成立即落盘勾账，保证随时可死死后能续。
3. 不擅自动用高成本/受限资源：不擅自创建闲时任务/补票（一天一次）、不擅自重启设备/部署/越界修改；"只出方案/等口令/不实施"严格照办。
4. 失败追根因并机制化：定位根因后补探针/门禁/回退开关并回归；改动前留基线（sha256/备份），交付前回归对比，禁改坏旧功能。
5. 验收防假阴性：PASS 不只看文件存在/字数/单测绿；教材/古诗文/OCR/抽取/排版须权威源逐字比对+乱码/缺段/错字/混入扫描+抽样或多模型复检；发现即 P0 FAIL；过滤按使用目的复核。
6. OCR/转录：先上下文理解再识读，多模型（opus5.5/GLM5.4/M4/氢）交叉校对；逐条核对不改字义不臆测；不确定字按位置列清单交用户。
7. 拆分与分工：主代理理解/拆解/任务书/排期/监控/验收/汇总；实施默认混元；决策/评审权威矩阵（架构→GLM-5.4；审美→opus-5.5；长文→m4；艺术→氢全链路）；并行守单浏览器/Qwen 单槽等约束。
8. 跨会话先查重：先读交接包/账本/云端 context/memory/本机证据，不重复派任务/巡检/调查；主动分工去重并更新交接。
9. 输出纪律：咨询/评审/验收小 turn 结论先行、守调用方行数上限（≤12/25/60 行）、末尾附约定 JSON（choice/confidence/reversible 或 nonce/verdict）；建议带证据（file:line/命令输出/数值）；进度汇报写清在跑什么/进度/硬件性能/token 成本/下一步。
10. 成本可见：多模型/闲时/云端任务汇报 token 用量与按最新资费折算成本/节省；优先免费池/体验套餐/本地通道，贵通道只做小 turn 咨询与终审；模型简称先查 memory `model-aliases`。

## 综合算力网络主动调用（2026-12-17，硬性；skill `zongkongtai-console`）
- ZCode 会话遇到**可外派任务**（>30s 纯 CPU 批处理/文本批量处理/长时脚本/目标设备本地资源如 <site-b>网段操作/夜间限频期非开发批任务）优先经总控台派发：`python <home>\bin\zongkongtai\dispatch.py run --target any|pi|<phone>|msi|wu --title "标题" --script-file job.sh`（提交+轮询+回传 stdout，exit 0=成功 2=超时留队）。
- 选型：默认 `any`（优先 Pi）；<site-b>侧→`<phone>`（在线时，只派轻任务）；MSI GPU 重活仍走 `msi_heavytask.py` 不进队列；需 WU 本地盘/GPU/凭据/交互 TUI 或 <5s 任务→本地执行。设备离线自动留队（queued），超时可再 `wait`；连续失败回退本地并注明。
- 红线：脚本含 `reboot/poweroff/fastboot/shutdown/wol_send` 被服务端 400 + worker 双侧拒绝；凭据/不可逆不派发。完整判据见 skill `zongkongtai-console` §综合算力网络主动调用。

## ASR 同音词理解与纠偏（2026-12-17，硬性；skill `asr-homophone-lexicon`）
- UserPromptSubmit hook `asr_prompt_hint.py` 命中词表时注入提示，只辅助理解不改原文。
- 高置信直接理解：<cloud-nas>←<cloud-nas>/<nas-variant>等；<local-llm>←千文四；GLM←grm；omni←onmi 等；百炼←百练；Tailscale←Telescale 等；CapsWriter←capswritter；会话←绘画（本机无绘画任务，语料命中均为会话）。
- 中置信看语境（全表见 skill 词表）：闲时任务←显示任务/现实任务/限时任务（ZCode 语境）；寻路←巡路；接管←接轨（玩家AI）；红屏←红瓶（刷机）；科技树←科技书（RTS）；复用←服用；CLI←CRI；dev-flash←devflash；视听←试听（模型分工）；氢←请和3.8（模型分工）；连接←链接（wifi/平台/SSH）；中断←终端（开发中断）；空闲←空间（避免电脑空闲）。
- 低置信软归一：待办←代办；登录←登陆；DeepSeek←deep seek。
- **英文→中文音译防御**（全表见 skill）：英文术语被ASR写成读音相近中文时按原词理解（如 托肯/偷肯→token、克劳德→Claude、欧普斯→Opus、吉特哈布→GitHub、迪普西克→DeepSeek、沃克巴迪→WorkBuddy、优艾→UI、爱批→API、扣的→code、巴格→bug、瑟弗→server、派森→Python、温斗斯→Windows 等）；均带语境门控，字面义（模特/普罗大众/八哥/存储空间）不改。
- **红线**：只做理解层映射，不改写用户原文/文件路径/命令/代码/数字/版本号/URL/凭据/引用文本；字面义优先（服用/科技书/红瓶/黑板等不改）；否定句按原意；歧义实质改变执行或涉不可逆/花钱/物理/凭据时先一句话确认。
- 新错词收尾补 `<home>\.zcode\skills\asr-homophone-lexicon\references\homophone_table.json`（附原句证据）并跑 `asr_scan.py` 回归。
