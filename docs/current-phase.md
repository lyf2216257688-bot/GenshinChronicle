# Current Phase

本页是当前阶段、运行选择、采用状态、授权和下一步的唯一状态入口。阶段合同定义接口和约束，研究与审计文档记录具体日期的验证与结论。独立交接档案保留长期决策和历史材料。

## 当前状态与恢复条件

2026-11-29 收尾，暂停通用剧情问答的开发和候选发布演练。保留版本化语料、原文回查及 MCP 的实现和合同。真实 DSH 试用已记录本地检索耗时、补查正文入包和出答理解的限制。未来若恢复投入，先以实际原文查证任务复核正确性和人工核验耗时。Git 可恢复代码、配置、文档和夹具。恢复当时的语料与运行结果需要独立留存的本地数据，目录和绑定见数据登记。[试用审计](research/mcp-dsh-usage-audit-20261129.md) · [数据登记](../data/README.md)

实时 MCP 已实现逐研究配额与追加、同一研究续做、自主改写首查、以已交付原文触发补查和研究内稳定引文。对 `20261124` 的两种已核验旧绑定保留原地址续做。隔离 DSH、Codex 工具桥接、大盗雷德米勒真实语料端到端场景及 100 次检索、600 份收条的夹具验收通过。问答质量与性能的产品验收未完成。[实时合同](phases/mcp-live-v1.md) · [专项工程验收](research/mcp-live-study-acceptance-20261128.md)

GC 正式采用 `p01eb_full_20261124` 的版本化全建臂。个人聊天、Clean 工作台和实时 MCP 共享活动 Release，默认 S0、`f1_max`、`bge_structural` 和 `gc-g5-official-4`。显式 S2 由同一 Release 提供。Codex 与 DSH 使用新版实时入口。旧版派生语料、重复增量臂及旧 MCP 绑定已退役，已有回答、原文收条、Packet、账本和 Raw 按原身份留存。[活动发布目录](../config/mcp-live-v1.json) · [专项验收与清理](research/storage-adoption-20261126.md) · [实时合同](phases/mcp-live-v1.md)

新版 Raw 覆盖 96 个栏目、17,329 条详情。相对上版新增 898、修改 4,390、移除 6、未变化 12,041、未决 0。全建臂复用整版 Quick 已验收的物理载荷。当前和有效 Raw 可以指向不同观测，历史 Raw 全部保留。下一次语料更新以当前 Release 为增量基线，旧派生物仅在被新 Release 传递引用时继续保留。当前没有获准的付费模型派发或正式 Raw 采集。[新版差分](research/incremental-raw-and-indexes-20261125.md) · [增量合同](phases/versioned-corpus-incremental.md)

MCP 是本轮对外入口，Windows 本地聊天作为备用和质量对照。`20261124` 上的引用、原文选读和证据保留已完成局部回归及封存回放。2026-11-28 的 DSH 手动六题均有可绑定引用，H02 仍误读书信署名，Q068 查到替代剧情证据但漏掉预设语音。固定路径 H01 的候选、包正文和引用来源一致，耗时未达通过线。自动批次按停止条件关闭，2 次占额中 1 次获得有效回执、1 次为 UNKNOWN，无可评分答案。[离线回放](../data/generation/mcp-live-v1/comprehensive-20261128/evidence-replay.json) · [DSH 手动六题回读](../data/generation/mcp-live-v1/comprehensive-20261128/dsh-manual-session-readback.json) · [固定路径试跑](../data/generation/mcp-live-v1/comprehensive-20261128/fixed-path-pilot.json) · [自动批次占额](../data/generation/mcp-live-v1/comprehensive-dsh-pair-20261128/complete.json)

本轮 Extended 已取消，保留 Q001–Q003 结果、Q004 中断记录及 G7 的题库、回答和审计。P3 的三题离线对照按原研究绑定留档。2026-11-28 使用 `20261124` 对四道预注册题做真实配对，八侧首次运行交付六份答案。H03、H04 两侧首查同序且均交付，H01、H02 的 MCP 首查被宿主工具审批拦截，补跑待确认。两组有效配对中，证据锚点覆盖相同，MCP 侧的关键结论均有引用支持。[Quick 收尾](research/incremental-recovery-20261126.md#恢复版-quick-收尾) · [四题真实配对](research/mcp-agentic-rag-live-pair-20261128.md)

2026-11-23 第二批实现了 G5 证据利用策略 `gc-g5-official-5` 和 Windows 本地聊天接口修订号 4。新版 G5 可从已排序候选按页选读，按可核验位置保存父级正文，优先入包已选和主动回读的关键片段，并区分引用绑定、缺失和失败。查证面板可以分别核对引用和父级上下文。离线复验覆盖 G6/G7 固定排名、选读和组包。新版保留为显式试验，工作台和本地聊天的新真实批次默认仍用 `gc-g5-official-4`。[Generation 合同](phases/clean-generation-v1.md#evidence-quality-profile) · [产品合同](phases/local-chat-v1.md) · [第二批复验记录](research/clean-generation-g5-evidence-evaluation-20261123.md)

四题真实配对的八侧均有运行记录，首轮候选顺序逐题一致，五侧交付正式回答。Q068 是唯一两侧均交付的题，试验侧支持的必要结论由 0/2 增至 1/2。试验侧另外三题的第二个请求均为远端结果未知。新登记批次占用 25 次，加上先前凭据被拒绝的 1 次，共 26/48 次。四题均可配对复核的采用门槛未达。历史 G6/G7 保持原记录。[配对结果与限制](research/clean-generation-g5-evidence-evaluation-20261123.md#配对实测与独立样本)

续轮专项审计已按封存请求定位到连接建立或请求发送阶段，底层网络原因仍待诊断。已补充传输诊断、修复截断正文判定、改进候选预览和证据压缩，并保护首包原已准入片段。当前 `gc-g5-official-5` 已通过离线工程验证。此前试验许可、记录及 UNKNOWN 占额保留原绑定。[续轮和成本审计](research/clean-generation-g5-targeted-audit-20261123.md)

2026-11-24 完成排序分歧的 70 题封存回放和 20 道独立题验证。来历窄规则只在历史 Q068 改变首包，新增语音同时换出有独立价值的角色故事。双路分歧直接换位会纳入已核实的范围错配，带原文范围及换出检查的试验版 90 题均弃权，独立首包增益未达门槛。该历史试验的裁决是维持 S0 和 `bge_structural`。排序分歧留作离线诊断，本试验止于离线。若另行开展 Generation 证据策略真实配对，仍需单独登记有限批次并固定正式上游顺序。[排序分歧验证](research/clean-rerank-disagreement-20261124.md)

第一批可靠性修复覆盖提交、调度、中断恢复、会话状态、接口错误、定向纠正和长会话上下文。历史工程验收复现了跨日续聊、220 轮历史后的追问和旧版数据根回读。仍兼容且有效的批次可以显式继续，不兼容的旧批次按原绑定只读，同一会话可开启新批次。[产品测试](../tests/local_chat/test_product.py) · [浏览器场景](../frontend/tests/chat.browser.spec.ts)

第三批修复了 Raw 采集的 F01、F02、D01、D02，已通过离线故障注入及正式跨日恢复复核。Collector 下批安排实时进度、安全暂停、脱敏网络诊断和连续传输失败熔断。[Raw 合同](phases/phase-01-raw-collection.md#versioned-collector-contract) · [第三批验收](audits/README.md#2026-11-24-第三批-raw-采集可靠性) · [真实恢复](audits/README.md#2026-11-25-正式-raw-跨日恢复)

2026-11-23 的业务和架构审计保留修复前基线。收尾复核记录了本地聊天及 G5 试验策略的修复范围。旧 G4 LIVE 的恢复与许可身份覆盖、G7 历史导出差异仍见原审计及后续处置。[审计与后续处置](audits/README.md)

Windows 本地聊天入口已采用地脉等高线、星图印记和青金配色的界面。宽窗并排显示会话、对话和按需打开的查证面板，窄窗使用抽屉。新版静态页面随启动器交付，沿用 [V1 产品合同](phases/local-chat-v1.md)。

真实问答的 DeepSeek 官方地址与 API Key 可以在「批次设置」中保存。API Key 使用 Windows 当前账号加密，配置与会话、反馈和批次记录同属个人聊天数据根。页面显示本次启动实际使用的数据目录，付费派发仍需单独开启有限批次。启动器和页面检查本机后台版本。侧栏支持确认删除会话，应用隐藏该会话及关联反馈，保留本机审计材料。[本地聊天使用说明](local-chat.md)

仓库根目录保留 Windows 聊天启动器和项目入口。Python 依赖统一从 `requirements/` 读取，仓库内的测试暂存与旧根目录材料归入 `.local/`。[项目结构](project-structure.md#仓库根)

G7 运行分桶为 41 完成、14 有答案的部分完成、1 失败、14 UNKNOWN。55 个最终答案的单人非盲审计评为 43 正确、8 部分正确、1 不受证据支持的错误身份断言、3 证据不足；其余 15 题无法评价。43 个正确核心答案中有 12 个仍依赖汇编或考据，主要文本尚未独立闭环。审计判断与原始运行状态独立保存，费用和实际扣款保持原审计的不确定性。此结果属于狭义语料判断，真实剧情回答质量的产品验收仍开放。见 [G7 审计](research/clean-generation-g7-70q-quality-audit-20261117.md)。

## 已选定的本地链

| 阶段 | 已完成基线与当前采用状态 |
| --- | --- |
| Clean | 17,329 份 `mihoyo_obc` `zh-cn` 记录由 Raw 直接构建，保留原文、结构、未知项和 Raw 定位。 |
| Chunking | V2.1 balanced 微/宏双粒度，127,880 个唯一候选，正式输入绑定版本化分片范围。 |
| Indexing | 正式 Release 绑定 BGE-M3 1024d Dense/Sparse 和 128 个 BM25F 桶。Sparse 供显式 S2 使用。 |
| Retrieval | S0（BM25F + Dense，`f1_max`）是 Clean 本地链默认。S2 是冻结的显式研究选项，S1 和补充式 Sparse 结果保留为实验。 |
| Reranking | BGE reranker v2 m3 + 保守结构处理（`bge_structural`），MMR 关闭。`bge_relevance` 可显式使用同一评分，自动回退关闭。 |
| Generation | 独立工作台支持本地证据组装、持久化对话，原 Streamlit 工作台默认 Mock。个人聊天软件另有 Windows 入口，提供离线演示及显式开启有限批次的真实问答。G5/G6 研究配置选用 DeepSeek 官方 `deepseek-flash`。 |

[六阶段实现、配置和入口](rag-workbench.md) · [数据与索引绑定](../data/README.md) · [阶段验收与实验](research/README.md)

## 保留的独立路径

- Raw、Parsed、Canonical 的历史 Phase01–03 已关闭并保留原合同和来源数据。原 RU、词法索引和 Evidence Assembly 仍用于历史回读与复核。
- Legacy Phase04 的本地 Qwen3 encoder/index 已退役，代码里的旧 selector 和原有备用路线属于历史接口说明。独立的 Clean 工作台没有切换 Legacy backend 或 Streamlit 的默认入口。
- Phase05 NaviRAG、Card、Link、KG 暂停。已封存、失败及 UNKNOWN 证据保留，历史许可按原状态关闭或受原合同约束。

## 文档导航

| 职责 | 主文档 |
| --- | --- |
| 项目入口与工程规则 | [README](../README.md) · [AGENTS](../AGENTS.md) |
| 层职责、边界和证据流 | [架构](architecture-overview.md) |
| 代码、配置、锁和测试布局 | [项目结构](project-structure.md) |
| 长期阶段方向 | [路线图](roadmap.md) |
| 外部模型接口、协议、凭据位置 | [模型接口目录](model-interfaces.md) |
| 代价高、难逆转的技术决策 | [ADR](decisions/README.md) |
| 固定档案、实验结论和复现依据 | [研究索引](research/README.md) |
| 业务与架构审计、后续修复对照 | [审计索引](audits/README.md) |

### 阶段合同

- [专业证据 MCP 离线合同](phases/mcp-offline-v1.md)
- [专业证据 MCP 实时合同](phases/mcp-live-v1.md)
- [语料版本与增量构建](phases/versioned-corpus-incremental.md)
- [Raw 采集](phases/phase-01-raw-collection.md) · [Clean V1](phases/clean-v1.md) · [Chunking V2/V2.1](phases/chunking-v2.md)
- [统一索引输入](phases/indexing-input-v1.md) · [物理索引构建与独立查询](phases/index-benchmark-v1.md) · [Sparse 构建](phases/sparse-build-v1.md)
- [Clean Retrieval](phases/clean-retrieval-v1.md) · [冻结召回比较](phases/recall-experiment-v1.md) · [Clean Reranking](phases/clean-reranking-v1.md) · [Clean Generation](phases/clean-generation-v1.md)
- [个人聊天 V1 产品合同](phases/local-chat-v1.md) · [Windows 使用与开发说明](local-chat.md)
- [Legacy Parsed](phases/phase-02-parsed-schema.md) · [Legacy Canonical](phases/phase-03-canonical-schema.md) · [Legacy Phase04 RAG](phases/phase-04-retrieval-evidence-assembly.md) · [暂停的 Phase05](phases/phase-05-source-bound-semantic-navigation.md)
