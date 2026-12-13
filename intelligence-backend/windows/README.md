# Windows 当前用户登录自启

登录 Windows 后，在当前用户会话中运行本机面板、HTTP MCP 和一个后台采集进程。面板和 MCP 分别监听 `127.0.0.1:3000` 与 `127.0.0.1:8001`。登录前不会启动。桌面客户端自行管理 stdio MCP，启动器不运行公网隧道。

在 `intelligence-backend` 目录打开 PowerShell。将下面的路径换成本机已验证的虚拟环境、独立面板构建目录和已有状态目录。沿用已运行服务的状态目录，其中的 `dashboard.pid`、`http.pid`、`worker.pid` 记录各自的启动进程。首次部署可使用一个空目录。请将这些目录和后端代码保存在仅受信任用户可写的位置。

```powershell
$python = '.\.venv\Scripts\python.exe'
$params = @('--state-dir', '..\..\freedium-state', '--build', '..\website\build')
& $python -B windows/launcher.py check @params
```

`check` 只读检查运行配置、PID、端口、面板的真实模式与 MCP 的匿名 401 响应。检查结果的 `missing` 列出尚未运行的服务。如果有缺项，可单独执行 `& $python -B windows/launcher.py start @params`。这会启动缺失服务，后台程序按现有配置执行采集和消息投递。遇到进程身份不符、重复后台进程或端口冲突时，启动器会报错，不会清理其他进程。

**完成业务验收并确认三项服务均在运行后**，单独执行 `& $python -B windows/launcher.py install @params`。它只在当前用户启动目录注册 `Freedium Intelligence.lnk`。快捷方式记录路径和启动参数，凭据仍由后端从本机环境和 `.env` 加载。注销后重新登录，再运行 `check`，确认 `login_shortcut` 为 `registered`、`missing` 为空，并在面板确认后台检查时间更新。注册状态本身无法证明重新登录成功。

禁用时执行 `& $python -B windows/launcher.py uninstall`。该命令仅删除本项目注册的快捷方式，不停止现有进程。

离线单元测试可在任意平台运行 `python -B -m unittest discover -s windows`。
