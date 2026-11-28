# GC 专业证据 MCP 实时合同 V1

以 Windows 本机 stdio 提供显式启用的 GC 研究工具。宿主决定问题怎样分解、是否继续查证以及怎样作答。GC 固定检索和重排工作点，核对来源、交付证据、记录组包取舍并校验引用绑定。[当前状态](../current-phase.md) · [离线回放合同](mcp-offline-v1.md)

## 版本与工具

服务默认选择发布目录的活动语料，也可用 `--release` 显式指定已登记版本。新研究固定 Release、选择器、输入和实现身份，使用 S0、`f1_max` 和 `bge_structural`。以原审计根重启可继续同一实现及通过兼容验证的研究。兼容旧研究保留原绑定地址，新操作记录实际执行版本。已归档的绑定提供原 Packet、收条及已提交操作的只读回查。[发布目录](../../config/mcp-live-v1.json)

| 操作 | 用法 |
| --- | --- |
| 检查版本 | `get_scope` 返回语料键、新研究使用的版本与默认配额。 |
| 首查 | `open_study` 接受新 `study`、新 `request_id` 和研究原题 `question`。可选 `initial_query` 包含检索词 `search_text`、子问题 `subquestion` 中至少一项及 `reason`，可另给 `rerank_text`。缺省检索词用子问题，缺省重排文本优先用子问题，其次用原题。省略 `initial_query` 时直接搜原题。 |
| 额度 | `open_study` 可同时传入 `budget` 及用户授权短句 `authorization`。继续原研究时用 `grant_study_budget`，同样提供授权短句和请求 ID。省略 `add` 即追加一轮默认额度。 |
| 浏览 | `browse_candidates` 指定 `study` 和查询 ID。首轮 ID 为 `original`。续页用 `next_offset`。行内预览、条件提示和标题用于定位。`match_text` 可在该查询已排序候选的标题和检索正文中筛选字面短语，保留原名次，同时返回筛选前后的数量。 |
| 阅读 | `read_source` 指定已发放的候选 `handle`、`request_id` 与 `chunk`、`parent`、`natural_parent` 或 `graph`。用 `get_read` 和 `read_ref` 继续取回完整正文。候选出现在多轮时，可在这两个工具中用 `query` 指明取读入口。 |
| 补查 | `follow_query` 指定已执行的 `parent_query`、具体缺口 `gap` 和实际查询 `search_text`。证据驱动的补查传入 `trigger_read_refs`，每项包含阅读地址 `read_ref`、该次交付的 `delivery_ref` 和原文短句 `quote`。也可提供父查询的 `evidence_handles`、子问题、重排文本与补查类型。补查查询 ID 使用该操作的 `request_id`。各轮保留完整顺序，未检得的结论限定于本次检索。 |
| 重新组包 | `assemble_packet` 可给出已读 `fragment_ids` 并查看这些片段的实际准入处置。显式选段时可用 `preserve` 指定同一研究的 `packet_ref` 和需要保留的 `citation_ids`，响应列出这些引文在新包中的编号。无法保住所指定片段时拒绝提交。默认组包先保留原规则准入的片段，再用结构化压缩释放的空间纳入更多已核读的 Chunk。候选顺序由 Reranking 确定。过长范围整段记为预算排除。 |
| 核对引文 | `get_packet` 按 `packet_ref` 回读当前或历史包，可指定单个 `S000001` 或旧 `E01` 引文。仅给稳定编号时返回首次入包的证据。`check_answer` 默认核验当前包，`historical=true` 核验指定历史包。 |
| 恢复 | `get_study` 返回问题、当前包、余额及续写状态。用 `summary_only` 取摘要，或用 `history` 和 `offset` 分页看查询、读回、包地址及追加记录。`request_status` 取回原操作的提交结果。断线后按原请求 ID 和参数恢复。 |

按字符分页的 `projection` 包含总长度、投影摘要及 `next_offset`。从第零页取到末页才得到完整 JSON。服务写出工具正文后才登记该次交付，记录 `delivery_ref`、调用 ID、页区间和摘要。触发短句必须位于该次交付的可核验正文中，且至少一条触发证据追溯到父轮。后台收条、未取页和导航预览无法作为交付依据。源码回读复验 Chunk、Clean、来源定位以及当前和有效 Raw 字节。

稳定编号在同一 study 内按来源观测、经核验的正文范围、条件和语境分配，候选入口和包内位置可以变化。交付时用 `citation_bindings` 返回包内编号到 `stable_id`、`read_ref` 和来源查询的映射。旧回答保留原 `packet_ref`，所以同一稳定编号可按当时的 Packet 回查当时的收条和投影。语义支持留给逐项原文评审。

每研究默认五次查询、32 份不同阅读收条和 96 次已提交操作。配额可逐项设定，`operations: null` 表示操作无上限。首查、补查各计一次查询，开题、补查、显式读源和组包各计一次操作。自动选读在前六个候选中复用已有收条，阅读余额用尽时停止新增阅读。回读、查看状态和额度追加免扣。额度、研究工件和操作回执原子提交，相同请求 ID 重放原提交内容并独立登记本次正文交付。

超过五组查询或 32 份收条后，默认组包使用上一包已入列片段及自该包以来最近 32 份新增 Chunk 收条。显式选段可从全历史调入。组包策略记录此次使用的范围，候选和收条仍可按地址回查。

首查及补查的服务端时限为 540 秒，建议宿主工具时限为 600 秒。取消或断线在校验、worker 等待和提交边界生效。查询使用 GPU 锁，操作竞争会报告忙。每进程复用当前语料的来源 Reader。Dense 和重排分进程依次运行，词法 worker 逐路关闭 Reader。`queries/<attempt>/run.json` 记录分段耗时和资源占用。

宿主对相关追问保留原 study。将 `study` 和当时的 `packet_ref` 留在回答的查证信息，便于重连后恢复。Agent 在已有配额内自主拆题、改写、查证和停止。只有用户明确授权时才传自定义额度或追加额度。

## 启用和实机验证

在仓库根运行 PowerShell 7。根据现机路径确定解释器与仓库目录。

```powershell
$repo = (Resolve-Path .).Path
$python = (Resolve-Path ./.local/runtime-py314/generation/Scripts/python.exe).Path
$env:PYTHONPATH = Join-Path $repo 'src'
& $python -X utf8 -B -m genshin_corpus.mcp_live --repo $repo --audit-name standalone --release 20261124
```

服务由宿主以 stdio 启动。以上直接命令用于检查启动参数，运行后等待 MCP 消息。两个宿主使用各自的 `--audit-name`。历史结果以原名称定位至封存记录。同一活动 Release 内以原审计名称恢复已提交研究。

**Codex** 可在目标配置中加入以下段落，使用实际的 `<repo>`、`<python>`，Windows TOML 路径可用单引号或正斜杠。[Codex MCP 配置说明](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

```toml
[mcp_servers.gc_live]
command = '<python>'
args = ['-X', 'utf8', '-B', '-m', 'genshin_corpus.mcp_live', '--repo', '<repo>', '--audit-name', 'codex', '--release', '20261124']
cwd = '<repo>'
startup_timeout_sec = 20
tool_timeout_sec = 600
env_vars = ['PROCESSOR_ARCHITECTURE', 'PROCESSOR_ARCHITEW6432']

[mcp_servers.gc_live.env]
PYTHONPATH = '<repo>/src'
```

**DSH** 在目标 Cordis 配置作用域中注册下列插件实例。参数与隔离验收使用的桥接器一致。[DSH MCP 配置说明](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/mcp.md)

```yaml
- id: gc-live
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    transport: stdio
    serverName: gc_live
    command: '<python>'
    cwd: '<repo>'
    args: ['-X', 'utf8', '-B', '-m', 'genshin_corpus.mcp_live', '--repo', '<repo>', '--audit-name', 'dsh', '--release', '20261124']
    env:
      PYTHONPATH: '<repo>/src'
    startupTimeoutMs: 20000
    toolCallTimeoutMs: 600000
```

隔离实机脚本直接调宿主工具。分别用新的审计名称执行，等待一侧完成后再启动另一侧。新版选择器只作用于本次 MCP 研究。

```powershell
& $python -X utf8 -B scripts/retrieval/verify_mcp_live_codex.py --audit-name codex-live-review
$dsh = Read-Host '输入已安装的 DeepSeek Harness.exe 的完整路径'
$savedNodeMode = $env:ELECTRON_RUN_AS_NODE
try {
    $env:ELECTRON_RUN_AS_NODE = '1'
    & $dsh --expose-internals ./scripts/retrieval/verify_mcp_dsh.cjs $python dsh-live-review 20261124 | Out-Host
} finally {
    $env:ELECTRON_RUN_AS_NODE = $savedNodeMode
}
```
