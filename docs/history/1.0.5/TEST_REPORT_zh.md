# SnipGallery 1.0.5 测试报告

日期：2026-11-18（Asia/Shanghai）  
基线：用户提供并确认可正常使用的 `SnipGallery-1.0.4.7z`。  
实际执行环境：Linux x86_64、Python 3.12.14、Node.js 24.22.1 / jsdom 26.1.0、Go 1.27.4。  
目标：Windows 10/11 x64；EXE 内置原版 Python 3.14.10 Windows x64 运行时。

**本次已完成代码修改、自动化回归、Windows EXE 交叉编译及打包校验；没有 Windows 或真实 iPad / Goodnotes 的运行验收结果。**

## 修改内容

- 新增网页“上传照片”：调用原生文件选择器，可多选，按顺序逐张传输，显示进度、保存确认和逐张错误，可重试未成功项。
- 上传内容独立保存至配置旁的 `Uploads`，默认 `%LOCALAPPDATA%\SnipGallery\Uploads`；上传后通过原有图库样式、SSE、原图 URL 展示。
- 支持 JPEG、PNG、WEBP，内容校验后才发布；默认单张 32 MiB、最多 5000 万像素。客户端文件名不参与磁盘路径。上传不重编码接收的图片，不写入截图原文件。
- 保留旧配置、双击启动、动态 IP、可选截图目录、全部图片展示、自动更新、Goodnotes 原生图片拖拽路径及 1.0.4 局域网访问方式。

## 已完成并通过

| 范围 | 本次实际结果 | 证据 |
| --- | --- | --- |
| Python 单元 / HTTP 集成 | **95 项：92 通过，3 项仅适用于 Windows，已跳过** | `python-tests.txt` |
| 其中新增上传测试 | **23 项全部通过** | `tests/test_uploads.py`、`python-tests.txt` |
| 前端 DOM 逻辑 | **24 项全部通过**（原 15 项 + 新增 9 项） | `ui-tests.txt` |
| Go 启动器 | **2 项全部通过**，含最终载荷解包、复用、修改检测 | `launcher-tests.txt` |
| 连续截图和 SSE | 200 张旧图 + 20 张新图，最高 220 张全部展示；删除同步；200 张旧图 SHA256 全部不变 | `stability-results.json` |
| 更新耗时 | Linux 回环写入至 SSE 收到事件：最小 1.000 秒、中位数 1.002 秒、最大 1.201 秒 | `stability-results.json`；不代表 Wi-Fi 或 Safari 可见延迟 |
| Windows EXE | PE32+、x86-64、Windows 控制台；**70 个嵌入文件与当前源码/运行时逐字节一致** | `build-verification.json` |
| 便携运行时 | 官方 ZIP SHA256 / CRC 校验通过；38 个释放文件与提供的 1.0.4 EXE 内运行时相同 | `runtime-provenance.json` |
| 原有组件保留 | 11 个核心/启动文件与 1.0.4 字节一致 | `unchanged-components.json` |
| 静态检查 | Python compileall、JavaScript 语法检查通过 | 本次命令执行结果 |

### 上传测试实际覆盖

真实启动本地 HTTP 服务，并通过 HTTP/socket 向服务发送数据，不只是调用业务函数：

- PNG 保存、原图 HTTP 读取与传入数据字节一致；8 个已有 PNG/JPEG/WEBP 样本全部通过。
- 依据内容识别图片格式，不依赖 MIME 或客户端文件名；恶意路径式文件名不会成为落盘路径。
- 同名/同内容照片分别保存，不覆盖已有文件；两个并发上传均保存为独立照片。
- HEIC、SVG、文本等不支持格式、损坏图片、未完成图片、空文件、超限文件被拒绝，并清理临时文件。
- 上传上限边界、重复/缺失/错误 Content-Length、chunked 请求、非精确上传路径、非上传写方法的处理。
- 断开的半上传连接、读取超时、模拟磁盘写入失败、上传并发名额用尽、上传目录不可用。
- 拒绝意外表单写入；合法上传不依赖 Host、Origin、客户端子网或网络检测状态。
- 读取截图与上传名额相互独立；上传不可用时继续读取原图库。
- 上传照片自动通过真实 SSE 出现和删除同步；换截图目录、重新创建上传目录索引后照片保留。
- 修改后的上传文件不通过旧 ID 继续读取；`.part` 临时文件不展示；本地上传路径不出现在 HTTP 状态中。
- 每个上传用例结束后比较原截图字节、文件指纹及截图目录清单，均未变化。

### 前端测试实际覆盖

在 jsdom 中执行实际 `app.js`，模拟 HTTP/SSE/XHR：

- 原有全部图片、205 张节点显示、按序新增、删除、预览、尺寸持久化、断线重连、备用轮询、保留旧图片节点等 15 项。
- 多选和原生选择按钮；按顺序发送；进度到 100% 仍等待服务端保存确认。
- 部分失败后继续下一张；只重试未成功项；取消选择不发请求；再次选择同一文件可再次上传。
- 大小检查、网络超时、无效回应不误报成功；文件名/错误文字不会插入 HTML。
- 上传中收到图库更新仍保留队列、禁用状态和原来的可拖拽图片节点；上传目录不可用不清空图库。

**jsdom 是逻辑测试，不验证 Safari 文件选择器、CSS 排版、照片解码、触控或系统跨 App 拖拽。**

### 保留组件与构建验证

`app/config.py`、`app/images.py`、`app/network.py`、`app/windows.py`、两个生产 PowerShell 脚本和五个 CMD 脚本，与附件 1.0.4 完全一致。原有 Windows stat/fstat 回归、目录读取、网卡排序及简单 LAN HTTP 访问等测试重新运行通过。程序入口只增加上传生命周期/诊断和扩展测试发现；Go 启动逻辑仅调整版本提示。

构建使用 Go 1.27.4，以 `GOOS=windows GOARCH=amd64 CGO_ENABLED=0` 生成 EXE。不是 Linux 程序改扩展名。官方 Python 运行时 ZIP SHA256：

`b553e7dac884469b40e0740bb527271c3378f700b427e0485835f1bb6424361c`

运行时不新增第三方 Python 包；仍只有 `python314._pth` 添加 `../app`，且关闭全局 site 导入。源码 ZIP 附带运行时 ZIP，可在安装 Go/Python 后重新构建；应用使用阶段无需联网。

## 未完成的验证及原因

- **Windows EXE 实际执行：未完成**。当前是 Linux 开发环境，已完成交叉编译、PE 检查和载荷逐字节验证，不能据此声称 Windows 启动验收通过。
- **Chromium 真实浏览器自动化：未完成**。Playwright 启动 Chromium 失败，进程通信套接字报告 `Operation not permitted`；没有获得浏览器渲染或端到端通过结果。已保留并更新 `tests/browser_test.py`，包括真实上传/自动展示/错误恢复步骤，供完整浏览器环境执行。
- **真实 iPad Safari、照片图库、HEIC/iCloud、Goodnotes：未完成**。没有连接设备；文件选择器兼容设计和模拟测试不等于实机认证。
- **PowerShell / 防火墙实测：本次未运行**。脚本字节不变；1.0.4 的历史测试保留在 `docs/history/1.0.4`，不能算作本次执行结果。

## 建议实机验收

| 平台 | 操作 | 预期 / 记录内容 |
| --- | --- | --- |
| Windows | 关闭 1.0.4，双击新 EXE / Start.cmd | 第一行 1.0.5；旧配置/截图目录沿用；无需安装运行时 |
| Windows | 首次选目录、取消选择、中文路径、D 换目录 | 保留原有行为；换目录后旧截图切换、上传照片仍在 |
| Windows | 专用网络 / UAC / Wi-Fi 与以太网切换 | 防火墙规则和动态地址提示正确；IP 改变后使用新网址 |
| Windows | 连续新增/删除截图，含超过 200 张 | 不手动刷新也更新，全部显示，截图原件字节和元数据不变 |
| Windows | 双击 RunTests.cmd | 95 项中执行 Windows 专用 3 项；链接创建测试在 Windows 主动跳过 1 项 |
| iPad Safari | 上传按钮 → 照片图库 → 单张/多张 JPEG、PNG | 可选择，逐张进度；保存确认后自动出现；原相册不变 |
| iPad Safari | HEIC / iCloud 照片 / Live Photo | 记录 Safari 是否交付兼容静态图、等待耗时及错误提示；不保证所有系统版本自动转换 |
| iPad Safari | 竖拍、横拍、旋转 EXIF、大图、透明 PNG | 方向、画质和透明度正确；应用自身不重编码图片 |
| iPad Safari | 横屏、竖屏、Safari + Goodnotes 分屏 | 无横向溢出；上传、滑块、预览按钮可操作 |
| iPad Safari | 取消选择、选同一照片、部分失败、断 Wi-Fi/切后台 | 状态真实、可重新选择/重试，不破坏原图库；避免不确定回应后重复上传 |
| Goodnotes | 原有截图和新上传照片：长按网格 / 预览原图拖入 | 插入图像、方向/画质正确；分别记录 JPEG/PNG/WEBP 支持情况 |
| 持久保存 | 重启程序、D 切换截图目录、再启动 1.0.5 | 已上传照片保留并重新展示，截图原件不受影响 |

建议记录：Windows 版本、iPad 型号、iPadOS/Safari/Goodnotes 版本、照片格式/大小/方向、上传耗时与拖拽结果。

## 格式兼容参考

- [WebKit 文件选择器的 HEIC 转换行为](https://bugs.webkit.org/show_bug.cgi?id=292350)：据此使用 `accept="image/jpeg,image/png,image/webp"` 请求兼容副本；实际版本行为须设备确认。
- [MDN XMLHttpRequest.upload](https://developer.mozilla.org/en-US/docs/Web/API/XMLHttpRequest/upload)：上传进度基于标准 XHR 事件，只有收到服务器保存成功回应才计为成功。
