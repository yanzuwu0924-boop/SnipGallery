# SnipGallery 1.0.6

Windows 10/11 x64 · 2026-11-18

**电脑截图和 iPad 网页上传现在保存到同一个文件夹。** 直接沿用你已有的截图目录；不用设置第二个上传路径。双击启动、动态 IP、自动更新、全部图片、原图预览和 Goodnotes 拖拽方式继续保留。

## 升级使用

1. 关闭旧版 SnipGallery，双击新版 `SnipGallery.exe`，或完整解压后双击 `Start.cmd`。
2. 确认启动第一行显示 **1.0.6**。窗口中的 **“统一图片目录（截图与网页上传）”** 就是两端共同的保存位置。
3. 第一次使用仍会弹出目录选择窗口；升级用户会沿用 `config.json` 中已有的截图目录。
4. iPad Safari 打开电脑窗口显示的 `http://当前IP:8765`，旧页面刷新一次。
5. 点击“上传照片” → “照片图库” → 选择一张或多张。保存成功后自动加入当前图库，电脑截图照常自动更新。

EXE 已内置 Windows x64 Python，普通使用无需安装 Python、Go、Node.js，也不会下载依赖。配置防火墙时仍可能出现原来的 UAC 提示。

## 怎样修改共同保存位置

- **运行中修改**：在电脑 SnipGallery 窗口输入 **D**，按回车，选择要使用的文件夹。成功后网页读取和上传目标一起切换。
- **下次启动前修改**：先关闭程序，在完整包中双击 **ChooseFolder.cmd** 选择文件夹，再启动 SnipGallery。
- 完整路径会打印在电脑窗口；输入 **I** 并回车也能查看当前目录。
- **Snipaste 自身的“自动保存截图”路径也应设为这个文件夹。** SnipGallery 读取并沿用你选定的目录，不会替你修改 Snipaste 的配置。

例如，将 Snipaste 自动保存和 SnipGallery 都指向 `D:\我的图片\截图相册`，电脑截图与网页上传的照片就都落到这里。目录选择会保存，正常关机、开机和重启程序不会清空图片。

切换目录只改变今后的读取/上传位置，不移动、不删除旧目录的图片。切回旧目录即可再次看到旧图。上传过程中若目录被更换，尚未保存的照片会显示“保存目录已更换……请重试”，可通过重试按钮保存到新目录；已经完成的文件仍留在当时的目录。

## 1.0.5 的历史照片

原来位于 `%LOCALAPPDATA%\SnipGallery\Uploads` 的照片会原样保留，**不会被自动移动或删除**。1.0.6 的新上传使用当前统一目录。

如需让历史照片一起出现在当前图库：

1. 按 Win + R，输入 `%LOCALAPPDATA%\SnipGallery\Uploads` 并回车。
2. 把需要的图片复制到当前统一图片目录；出现同名提示时，选择保留两个文件或跳过，不要替换已有图片。
3. 图片完整写入后会自动显示。确认复制结果后，再自行决定是否保留旧目录中的副本。

如果曾用 `--config` 指定自定义配置，旧 `Uploads` 位于该配置文件旁。程序检测到旧目录时会在电脑窗口打印位置。

## 上传与原图保护

- 支持 JPEG/JPG、PNG、WEBP；默认单张 **32 MiB**（界面简写 MB），最多 **5000 万像素**。继续沿用 `max_image_mb` 配置。
- 网页可多选，逐张显示上传进度；传到 100% 后还会等待电脑保存确认，失败有逐张原因和重试入口。
- 上传使用独立的 `photo-随机标识.扩展名`。不会按客户端文件名覆盖电脑截图；文件名发生冲突会重新分配。
- 程序保存收到的完整图片字节，不缩放、不旋转、不重压缩、不改 EXIF；不会修改已有截图、相册原件或 Goodnotes 资料库。
- HEIC/HEIF 相册照片依赖 Safari 提供兼容副本；若收到原始 HEIC/HEIF，会提示先从“照片图库”选择或导出为 JPG。iCloud 照片可能先由 iPad 下载；Live Photo 仅导入选择器交付的静态图片。
- 上传期间保持 Safari 在前台、电脑不休眠。断网或超时后先检查图库，避免对已经保存但未收到确认的照片重复上传。
- 目录没有写入权限、磁盘空间不足时会提示保存失败，仍可读取已有图片。
- 网页没有删除、改名或指定任意磁盘路径的接口。需要删除时，在电脑上确认图片后自行操作，图库会自动同步。

## 原有使用方式

| 操作 | 功能 |
| --- | --- |
| 双击 EXE / Start.cmd | 启动、沿用配置、显示当前局域网地址 |
| `N` + 回车 | 查看、选择网卡 |
| `R` + 回车 | 重新检测地址及防火墙状态 |
| `D` + 回车 | 更换截图与网页上传共用的图片目录 |
| `F` + 回车 | 配置原有 Windows 防火墙规则 |
| `I` + 回车 | 查看目录、图片数量和跳过原因 |
| `Q` + 回车 / Ctrl+C | 停止服务 |

- 默认显示当前目录顶层全部支持图片，包括以前的截图，不限制最新 200 张；按时间最新在前。
- 如手动设置 `show_all_images=false`，`max_images` 限制两种来源共同的显示数量，不删除磁盘文件。
- 完整且稳定的图片才入库；SSE 自动更新、断线重连、备用轮询继续保留。程序运行中约每 5 秒重新检测 IP；IP 改变后使用新网址。
- 在 Safari + Goodnotes 分屏中，长按网格图片或预览中的原图尝试拖入笔记；系统跨 App 拖拽仍须实机验证。
- 如果拖成链接，请长按图片本身；也可打开原图后用系统“拷贝”，或保存到“照片/文件”再从 Goodnotes 插入。HTTP 下的一键复制限制提示继续保留。

`Diagnose.cmd` 查看网络诊断；`RunTests.cmd` 使用内置运行时运行标准库测试，测试写入仅发生在临时测试目录。

## 配置、网络和常见问题

配置路径仍是 `%LOCALAPPDATA%\SnipGallery\config.json`，原有 `screenshot_folder` 现在同时决定网页上传目录，不增加第二套路径配置。`--config` 只决定配置文件位置，不再决定新上传照片的位置。

端口仍固定为 8765。不增加登录/配对、客户端 IP/子网、Host、Origin 或网络检测状态门槛。Windows 防火墙脚本未改：专用网络 LocalSubnet 放行本程序 TCP 8765，公用/域网络禁止；不会关闭系统防火墙或改变系统网络类别。

HTTP 未加密且无账户验证，同一允许访问的局域网中其他设备可能查看或上传图片，请仅用于可信局域网。

**电脑新截图没出现**：确认 Snipaste 实际保存路径与窗口中的统一图片目录一致，并且图片位于顶层。电脑输入 I 查看跳过原因。

**旧 Uploads 图片没出现**：旧文件没有丢失，按上文复制到当前目录，或选择旧目录查看。

**网页仍显示 1.0.5 或独立 Uploads 提示**：关闭旧服务后启动新 EXE，确认版本，再刷新 Safari。

**上传目录切换失败**：程序会继续使用原目录；检查所选目录是否存在、可读取，以及配置文件是否可写。上传需要额外具备目标目录写入权限。

**iPad 无法连接**：使用电脑显示的当前 IP，确认同一可互访局域网、可信网络类别为专用、防火墙规则生效，且没有访客网络/无线隔离。

**8765 被占用**：先关闭旧 SnipGallery。需要查看占用时，在 PowerShell 执行 `Get-NetTCPConnection -LocalPort 8765 -State Listen | Select-Object LocalAddress,OwningProcess` 后核对对应进程；程序不会自动结束其他进程或换端口。

**缓存校验失败**：停止程序，只删除错误提示中的 `program-<摘要>` 缓存目录后再启动，保留配置和图片。

**强制关闭后有 .part 文件**：这是未完成上传的临时文件，不会展示。停止程序后可只清理确认无用的 `incoming-*.part`，不要删除图片。

## 完整源码与构建

完整源码 ZIP 包含 EXE、CMD、Python/Go/网页源码、测试、报告，以及已校验的官方 Python 便携运行时 ZIP。

- `app/`：Python 标准库服务及 `app/web/` 网页；无 CDN 或新增运行时依赖。
- `launcher/`：Go 自解压启动器及测试。
- `scripts/`：构建/校验脚本、原有网卡与防火墙 PowerShell 脚本。
- `tests/`：Python HTTP/文件系统测试、DOM 测试、浏览器开发脚本与稳定性测试。
- `docs/`：本次测试证据；`docs/history/` 保存历史版本记录，不能当作本次测试结果。
- `build/python-runtime.zip`：固定版本 Python 3.14.10 Windows x64，构建前验证 SHA256。

安装 Python 3.10+ 和 Go 1.20+ 后，在源码根目录执行：

```text
python scripts/build_release.py
python scripts/verify_release.py
```

构建优先使用随附的运行时 ZIP，缺失或摘要不匹配时才从 Python 官方地址下载。输出 `runtime/`、`launcher/payload.zip` 和 `SnipGallery.exe`。Windows 上可构建；Linux 使用 Go 交叉编译为 Windows x64。

Windows 源码运行：构建后双击 `StartFromSource.cmd`，或使用已安装 Python 执行 `py -3 app/main.py`。

开发测试：

```text
python -m unittest discover -s tests -v
python tests/stability_test.py
npm ci
npm test
```

Node.js / jsdom 仅用于开发测试，普通使用不需要。Go 测试在生成载荷后，进入 `launcher` 并用 `GO111MODULE=off` 运行 `go test -v`。真实浏览器开发脚本为 `tests/browser_test.py`，需 Playwright 与 Chromium；运行该脚本也不能替代 iPad/Goodnotes 实机验收。

## 测试状态与卸载

本次已验证目录统一、切换、持久化、冲突保护及原有自动化回归。Windows 双击启动、实际防火墙/iPad Safari/Goodnotes 仍待实机验证；详情见 `docs/TEST_REPORT_zh.md` / `docs/测试报告.html`。

统一目录属于你的图片文件夹，卸载时请保留。旧版 Uploads 如仍有需要的照片也请保留或备份。停止服务后可删除程序和不需要的应用数据；需要移除防火墙规则时，在管理员 PowerShell 执行：

```powershell
Remove-NetFirewallRule -Name 'SnipGallery-Private-8765','SnipGallery-Block-8765'
```

程序不添加开机自启、计划任务或系统服务。应用 MIT 许可；运行时许可见 `licenses/` 和 `THIRD_PARTY_NOTICES.txt`。
