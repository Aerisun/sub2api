# 统一工具

当前工具为 `image_generation`、`image_recognition` 和 `web_search`。REST、流式响应、通用工具调用及 MCP 共用实现，继续使用原网关的鉴权、模型权限、用量及价格。

## Agent 联网检索

使用站点授权凭据访问 `POST /v1/tools/web_search`，或在 `POST /v1/tools/mcp` 调用同名工具。子路径部署保留站点前缀。两种入口使用同一份参数，每次请求只选一种操作。

| 目的 | 调用参数 |
| --- | --- |
| 核实一项事实 | `{"query":"Python TaskGroup added in version","domains":["docs.python.org"],"response_length":"short"}` |
| 比较多个角度 | `{"queries":[{"query":"TaskGroup API"},{"query":"TaskGroup cancellation changes"}],"response_length":"long"}` |
| 读原文摘录 | `{"open":["https://docs.python.org/3/library/asyncio-task.html"]}` |
| 查找原文段落 | `{"find":[{"url":"https://docs.python.org/3/library/asyncio-task.html","pattern":"TaskGroup"}]}` |

单次最多提交 4 条查询或 4 个网页目标。检索支持 `recency_days`，以及互斥的 `domains` 和 `blocked_domains`。也接受 OpenAI 风格的 `filters.allowed_domains` 或 `filters.blocked_domains`。每次调用通过现有通道实时检索并计费，关闭结果缓存和付费重试。默认使用长摘录，`max_results` 可指定 1 到 50，默认为 50。网页内容由上游提供，可能只有部分段落。

回答前请检查 `output.sources` 中的原始 URL、正文和发布日期。将网页内容当作待核实的材料。抓取时间 `crawled`、调用时间 `searched_at` 都不能作为发布日期。多个链接也可能来自同一站点。通过 `output.metadata` 查看独立域名数、正文覆盖、日期覆盖、缺失域名、未匹配的网址下标和截断情况。若证据冲突或不完整，优先用 `find` 定位原文，必要时再补不同来源。没有可靠证据时请说明缺口。

MCP 直连遵循 [2026-07-28 请求元数据](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)。支持 `server/discover`、`tools/list` 和 `tools/call`。使用 [工具输出规范](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) 的 `outputSchema` 校验 `structuredContent`，先检查 `isError`。旧客户端可以继续使用 `initialize`。本地 stdio 入口为 `python3 -m internal_tools.mcp_stdio`，从环境读取 `SUB2API_API_KEY` 和可选的 `SUB2API_TOOLS_MCP_URL`。

[OpenAI 原生搜索](https://developers.openai.com/api/docs/guides/tools-web-search/)保留调用方声明的工具和来源字段。[Claude Code 独立搜索请求](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool)支持基础版以及 `web_search_20260209`、`web_search_20260318` 的 `allowed_callers: ["direct"]` 模式。需要代码执行的调用交给原生上游处理。

## 识图

识图接受 64 个并发调用，内部执行上限为 16，其余调用在有界队列中等待。各工作进程通过文件锁和 SQLite 共享槽位、路由健康和租约。最多只恢复未产生可见语义且明确未收图片费用的失败；已开始输出的模型调用不会重放。成功返回要求完整终止与真实 usage，只有完成的识图收取图片费用。

`vision_routing.py` 维护现有的两个私有 NVIDIA 识图模型；它们不加入客户公开模型列表。`vision_monitor.py` 进行真实内容检查并恢复健康路由，业务图片和客户提示词不写入路由状态库。主模型、推理参数和价格保持现有配置。

真实验收使用 `python3 -m ops.checks.image_recognition_concurrency`，同时校验内容、完成状态、并发和计费；测试文件保留在本组件，输出进入 `var/reports/`。维护与备份参见 [部署说明](../deployment/README.md)。
