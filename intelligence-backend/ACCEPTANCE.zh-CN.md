# Freedium Intelligence 部署与验收

默认使用七条虚构样本，分别代表 Medium、The New York Times、The Washington Post、Bloomberg、Reuters、The Economist 和 Financial Times。面板、API 和 MCP 都保留模拟标记。样本没有文章链接，也不会触发自动预警。

## 1. 启动独立面板

准备好 Docker Compose v2，在仓库根目录用 PowerShell 执行以下命令。首次运行会从示例创建配置，保留已有的 `.env`。已有配置请先核实 `DEMO_MODE=true` 和独立的 `MCP_BEARER_TOKEN`，避免启动此前配置的真实采集和投递。

```powershell
$file = 'intelligence-backend/.env'
if (-not (Test-Path -LiteralPath $file)) {
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $bytes = New-Object byte[] 32
    $rng.GetBytes($bytes)
    $rng.Dispose()
    $token = [Convert]::ToBase64String($bytes)
    (Get-Content -LiteralPath "$file.example") -replace '^MCP_BEARER_TOKEN=$', "MCP_BEARER_TOKEN=$token" |
        Set-Content -LiteralPath $file -Encoding ascii
    Remove-Variable token, bytes
}
docker compose -f docker-compose.intelligence.yml up --build -d --wait
docker compose -f docker-compose.intelligence.yml ps
```

打开 [独立新闻面板](http://127.0.0.1:3000/)。面板仅向同源的 `/api/intelligence/` 发送请求。Nginx 将请求转给 API。三个后端服务共用 SQLite 卷，端口仅绑定本机。可在 [健康检查](http://127.0.0.1:8000/health) 确认 API 已启动。

## 2. 验收清单

| 验收项 | 操作 | 预期结果 |
| --- | --- | --- |
| 数据来源 | 按新版示例配置打开面板，查看来源与条目 | 7 家、7 条模拟新闻，6 个已配置 Feed，自动采集 0 个 |
| 筛选 | 选择 Bloomberg，搜索“原油” | 1 条《【模拟数据】原油供应紧急事件情景》，无原文链接 |
| 空结果与恢复 | 输入不存在的关键词，再清空筛选 | 先显示空结果，随后恢复 7 条 |
| 接口 | 查看 [Bloomberg API](http://127.0.0.1:8000/api/intelligence/news?publisher=Bloomberg&limit=1) | `publisher=Bloomberg`、`entitlement=simulated`、`url=""` |
| MCP 匿名访问 | 执行 `curl.exe -i http://127.0.0.1:8001/mcp` | HTTP 401 |
| MCP 已授权访问 | 在支持 Streamable HTTP 的客户端设置下方地址和请求头，用出版商工具查询 | 与上方 API 返回同一条记录 |
| 微信失败恢复 | 运行第 5 节的模拟测试 | 首次失败后等待 5 秒、30 秒各重试一次，耗尽后手动重试成功 |

MCP 地址为 `http://127.0.0.1:8001/mcp`。客户端每次请求都要发送 `Authorization: Bearer <MCP_BEARER_TOKEN>`。五个工具均为只读。

| 工具 | 例子或用途 |
| --- | --- |
| `get_news_by_publisher` | `{"publisher":"Bloomberg","limit":1}` |
| `search_news` | `{"keyword":"原油"}` |
| `get_latest_news` | `{"limit":7}` |
| `get_breaking_news` | 先筛选影响分至少 60 的新闻，再取最新 200 条 |
| `get_monitor_status` | 查看演示模式、来源状态和当前新闻数量 |

## 3. 实际新闻订阅

已于 2026-12-13 逐一检查以下六个官方域名的公开直链。它们均返回 HTTP 200 和 RSS 2.0。条目数会随出版商更新而变化。Medium 是社区主题流，作者各自发布内容。

| 来源 | 本机配置 | 订阅地址或交付方式 |
| --- | --- | --- |
| Medium | `RSS_MEDIUM` | [Finance](https://medium.com/feed/tag/finance) |
| The New York Times | `RSS_NYT` | [Business](https://rss.nytimes.com/services/xml/rss/nyt/Business.xml) |
| The Washington Post | `RSS_WASHINGTON_POST` | [Business](https://www.washingtonpost.com/arcio/rss/category/business/) |
| Bloomberg | `RSS_BLOOMBERG` | [Markets](https://www.bloomberg.com/feeds/markets/news.rss) |
| Reuters | `RSS_REUTERS` | [Reuters Connect 认证订阅说明](https://liaison.thomsonreuters.com/page/rss-feeds-tech-notes)，需账户专属 RSS 地址 |
| The Economist | `RSS_ECONOMIST` | [Finance & economics](https://www.economist.com/finance-and-economics/rss.xml) |
| Financial Times | `RSS_FT` | [Markets](https://www.ft.com/markets?format=rss) |

在 `intelligence-backend` 目录使用已安装依赖的 Python。第一条命令列出配置状态，不显示地址。第二条仅检查格式和数量。第三条在本机终端显示三条标题和原文链接。手动读取只请求指定 Feed，既不跟随原文链接，也不写数据库、触发模型处理或发送微信。面板与 MCP 的模拟数据仍独立。

```powershell
python -m app.feed_reader
python -m app.feed_reader medium --check
python -m app.feed_reader medium --limit 3
```

在本机 `.env` 中填写路透签发的地址，保留其中的鉴权参数。不要把含密钥的地址写进示例、截图或共享订阅文件。若供应商要求单独的请求头，当前仅支持 URL 的读取器还需要相应的认证适配。

### 启用后台采集前

公开 RSS 可读并不代表拥有自动入库、翻译、AI 处理或群发许可。请核对对应的许可，例如[华盛顿邮报 RSS 条款](https://www.washingtonpost.com/discussions/2021/01/01/rss-terms-service/)、[经济学人使用条款](https://www.economistgroup.com/terms-of-use)和[金融时报再版条款](https://legal.ft.com/wp-content/uploads/2022/07/Republishing-Terms-26-Aug-2022.pdf#page=9)。

真实模式设置 `DEMO_MODE=false`。留空 `RSS_REUTERS` 可跳过路透。各项权限使用逗号分隔的来源标识，可选 `medium`、`nyt`、`washington_post`、`bloomberg`、`reuters`、`economist`、`ft`。以下列表在缺省或为空时均关闭，包括从旧版本升级的情况。

| 变量 | 用途 |
| --- | --- |
| `FEED_READER_SOURCES` | 个人阅读器每 15 分钟检查一次。每个订阅只保存最近一次检查的时间、条数、状态。不会保存新闻或调用 AI 与群机器人。 |
| `FEED_COLLECTION_SOURCES` | 按许可将新闻标题、链接等元数据加入共享数据库，供本机 API 读取。加入此列表后不再执行同一来源的单独计数。 |
| `FEED_MCP_SOURCES` | 在可入库来源中，允许 MCP 返回新闻记录的来源。 |
| `FEED_AI_SOURCES` | 在可入库来源中，允许将标题发给所选模型生成中文摘要的来源。 |
| `FEED_WECHAT_SOURCES` | 在可入库来源中，允许对影响分达到 80 的条目发送企业微信预警的来源。 |

仅用于个人订阅检查时可用 `FEED_READER_SOURCES=medium,nyt`，其余列表留空。参阅 [Medium 阅读器说明](https://help.medium.com/hc/en-us/articles/214874118-Using-RSS-feeds-of-profiles-publications-and-topics)和[纽约时报 RSS 条款](https://static01.nyt.com/services/xml/rss/termsconditions.html)。[彭博使用条款](https://bloomberg.com/notices/tos)另有限制程序访问、建库和再分发的条款，使用前请确认[适用许可](https://bloomberg.com/distribution)。

在后端目录运行 `python -m app.worker` 启动后台服务。桌面 MCP 可将该目录设为工作目录，使用虚拟环境的 Python 和参数 `-m app.mcp_server --stdio`。本机 HTTP 客户端可使用 `python -m app.mcp_server --local` 和 Bearer 令牌。不要让同一数据库运行多个定时任务实例。更新配置后重启相关进程。

通过 `get_monitor_status` 检查 `demo_mode`、`reader_refresh`、`item_count`、`enabled`、`mcp_enabled`、`ai_enabled`、`wechat_enabled`。个人 RSS 计数不代表 MCP 可查询的新闻数量。没有获准的条目时查询返回空列表。关闭来源后，旧新闻会从对应查询中隐藏，已有预警在发送和重试前再次检查范围，但数据库中的记录和待发送队列仍然保留。

## 4. 真实配置与边界

### 单条 Bloomberg Markets 验收

仅在有权临时保存一条公开元数据、交给所选 AI 和 ChatGPT 处理时使用。单条工具独立于常驻服务。它只接收 Bloomberg 的 RSS 标题、明确的公开摘要、发布时间与原文链接，不访问文章页面。缺少摘要时直接停止。来源文件由操作者核实，程序无法从导出文件证明它是全站最新新闻。

1. 选用单独进程和仓库外的私有目录。只在该进程设置 `DEMO_MODE=false`、`RSS_BLOOMBERG`、`FEED_COLLECTION_SOURCES=bloomberg`、`FEED_MCP_SOURCES=bloomberg`、`FEED_AI_SOURCES=bloomberg` 及模型凭据。保留本机的高强度 `MCP_BEARER_TOKEN` 供本地校验。不要给常驻 worker 增加这些范围。查询进程可将 `WECHAT_WEBHOOK` 设为空。
2. 在后端目录运行 `python -m app.bloomberg_once --directory <私有目录> --rss-file <已授权单条RSS文件>`。要使用获准自动读取的官方 Markets 地址，可将 `--rss-file <文件>` 换为 `--official`。首次查询才读取 RSS，按发布时间选择一条。AI 只接收标题和公开摘要。
3. 该命令提供 stdio MCP。网页版需由获准的 [Secure MCP Tunnel 客户端](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) 在本机启动此命令，并在 ChatGPT 中连接对应隧道。仅发布一个只读工具 `get_news_by_publisher`。用 `{"publisher":"Bloomberg","limit":1}` 调用，核对返回的原文链接、时间与中文摘要。不要把本机令牌、Webhook 或 AI 密钥粘贴到聊天或插件说明中。
4. 只有在群推送获准且本人核对结果后，才在独立本机进程中增加 `FEED_WECHAT_SOURCES=bloomberg` 和 Webhook 配置，沿用同一私有目录、权限和令牌。执行 `python -m app.bloomberg_once --directory <私有目录> --send <查询结果中的reference>`。发送的是这一次查询的中文结果和链接。查询工具本身没有发送能力。

每次会话的验收记录只在 15 分钟内可用。推送成功时删除该条 JSON，保留按原文链接散列命名的投递标记。同一私有目录中再次推送相同链接会被阻止。若返回不确定，请先核对群内消息。未投递的 JSON 仍会留在私有目录，验收后应及时清理。接口接受不代表群内可见。常驻服务的自动预警与这次人工触发的单次推送分开运行。

### 常驻服务

- **ChatGPT 网页版**。本次[临时验证任务](https://github.com/yis3303-alt/j/actions/runs/49054652530)通过一次性 OAuth 授权，仅允许读取隔离的模拟库。该入口已关闭。长期使用需部署稳定的 HTTPS MCP 地址及适用的认证服务，再在目标工作区关联。不要复用临时域名或把本机 Bearer 令牌写入 URL。
- **企业微信**。如需主动发送真实测试消息，在后端配置 `WECHAT_WEBHOOK` 和独立的 `INTELLIGENCE_ADMIN_TOKEN`。只在可信的本机面板输入管理令牌。模拟模式允许主动发送标有“测试”的消息，自动预警与手动重试均跳过真实新闻队列。超时可能发生在对方已收件之后，手动重试前先核对群消息。
- **授权 Feed**。先核实来源、使用、存储、摘要和分发许可，再设置对应的 `RSS_*` 最终地址及 `DEMO_MODE=false`。采集不跟随跳转，不请求付费文章正文。空地址保持停用。遇到 3xx 时向出版商确认最新获授权地址。开启真实模式前检查共享数据库里待发送的历史预警。
- **可选摘要**。设置 `AI_PROVIDER=openai` 与 `OPENAI_API_KEY`，或设置 `AI_PROVIDER=gemini`、`GEMINI_MODEL` 与 `GEMINI_API_KEY`。请在运行服务的环境提供对应密钥。Docker 使用后端本地 `.env`。摘要只基于标题，模型不可用时保留原始元数据。模拟样本始终使用固定中文标题和摘要。
- **配置保护**。修改配置后重新执行 `docker compose -f docker-compose.intelligence.yml up -d --wait`。请勿提交真实 `.env`、Webhook、令牌、临时授权文件或数据库。API 的新闻与状态读取接口没有身份认证，请保持本机访问或使用受保护的反向代理。

## 5. 重跑与停止

在 Python 3.12 虚拟环境和 Node.js 22 下，从仓库根目录运行。测试只使用临时 SQLite 数据库、本机测试 Feed 与模拟群机器人。运行前请清除构建环境的 `REACT_APP_INTELLIGENCE_API` 覆盖项。

```powershell
Push-Location website
npm ci
npm test -- --watchAll=false --runInBand
npm run build
Pop-Location
python -m pip install -r intelligence-backend/requirements-test.txt
python -m playwright install chromium
python -m pytest -q intelligence-backend/tests
```

已安装 Edge 时可设置 `$env:BROWSER_CHANNEL = "msedge"`，跳过 Chromium 下载。运行 `docker compose -f docker-compose.intelligence.yml down` 停止服务并保留数据卷。部署回退前先备份数据和本地配置，再从已验证的提交重新构建。
