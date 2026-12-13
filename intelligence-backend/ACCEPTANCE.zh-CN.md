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
| 数据来源 | 打开面板，查看来源与条目 | 7 家、7 条、0 个启用的 Feed，全部标明模拟数据 |
| 筛选 | 选择 Bloomberg，搜索“原油” | 1 条《【模拟数据】原油供应紧急事件情景》，无原文链接 |
| 空结果与恢复 | 输入不存在的关键词，再清空筛选 | 先显示空结果，随后恢复 7 条 |
| 接口 | 查看 [Bloomberg API](http://127.0.0.1:8000/api/intelligence/news?publisher=Bloomberg&limit=1) | `publisher=Bloomberg`、`entitlement=simulated`、`url=""` |
| MCP 匿名访问 | 执行 `curl.exe -i http://127.0.0.1:8001/mcp` | HTTP 401 |
| MCP 已授权访问 | 在支持 Streamable HTTP 的客户端设置下方地址和请求头，用出版商工具查询 | 与上方 API 返回同一条记录 |
| 微信失败恢复 | 运行第 4 节的模拟测试 | 首次失败后等待 5 秒、30 秒各重试一次，耗尽后手动重试成功 |

MCP 地址为 `http://127.0.0.1:8001/mcp`。客户端每次请求都要发送 `Authorization: Bearer <MCP_BEARER_TOKEN>`。五个工具均为只读。

| 工具 | 例子或用途 |
| --- | --- |
| `get_news_by_publisher` | `{"publisher":"Bloomberg","limit":1}` |
| `search_news` | `{"keyword":"原油"}` |
| `get_latest_news` | `{"limit":7}` |
| `get_breaking_news` | 先筛选影响分至少 60 的新闻，再取最新 200 条 |
| `get_monitor_status` | 查看演示模式、来源状态和当前新闻数量 |

## 3. 真实配置与边界

- **ChatGPT 网页版**。本次[临时验证任务](https://github.com/yis3303-alt/j/actions/runs/49054652530)通过一次性 OAuth 授权，仅允许读取隔离的模拟库。该入口已关闭。长期使用需部署稳定的 HTTPS MCP 地址及适用的认证服务，再在目标工作区关联。不要复用临时域名或把本机 Bearer 令牌写入 URL。
- **企业微信**。如需主动发送真实测试消息，在后端配置 `WECHAT_WEBHOOK` 和独立的 `INTELLIGENCE_ADMIN_TOKEN`。只在可信的本机面板输入管理令牌。模拟模式允许主动发送标有“测试”的消息，自动预警与手动重试均跳过真实新闻队列。超时可能发生在对方已收件之后，手动重试前先核对群消息。
- **授权 Feed**。先核实来源、使用、存储、摘要和分发许可，再设置对应的 `RSS_*` 最终地址及 `DEMO_MODE=false`。采集不跟随跳转，不请求付费文章正文。空地址保持停用。遇到 3xx 时向出版商确认最新获授权地址。开启真实模式前检查共享数据库里待发送的历史预警。
- **可选摘要**。只有在许可允许将新闻标题发送给模型时才配置 `OPENAI_API_KEY`。模拟样本始终使用固定中文标题和摘要。
- **配置保护**。修改配置后重新执行 `docker compose -f docker-compose.intelligence.yml up -d --wait`。请勿提交真实 `.env`、Webhook、令牌、临时授权文件或数据库。API 的新闻与状态读取接口没有身份认证，请保持本机访问或使用受保护的反向代理。

## 4. 重跑与停止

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
