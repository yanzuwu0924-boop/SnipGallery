# SnipGallery

在 Windows 上截一张图，iPad 的 Safari 图库就会自动更新。你也可以从 iPad 选择多张照片，直接存回电脑上的同一个文件夹。

**1.0.6 · Windows 10/11 x64 · MIT**

[下载 Windows 版 EXE](https://raw.githubusercontent.com/yanzuwu0924-boop/SnipGallery/main/SnipGallery.exe) · [下载完整项目 ZIP](https://github.com/yanzuwu0924-boop/SnipGallery/archive/refs/heads/main.zip) · [详细使用手册](README_zh.md) · [更新记录](docs/CHANGELOG_zh.md)

> [!IMPORTANT]
> 仅在可信局域网中使用。图库通过 HTTP 传输，无需登录。能连接到服务的设备都可以浏览图片和上传照片。建议选择专门用于分享的文件夹，使用完毕后关闭服务。

## 第一次使用

1. **启动图库。** 让电脑和 iPad 接入同一个可互访的局域网。双击 `SnipGallery.exe`，无需另装 Python。使用完整 ZIP 时，请先解压再运行。
2. **选择图片文件夹。** 如果你用 Snipaste，请选择它的自动保存目录，并确认 Snipaste 已开启自动保存。SnipGallery 会读取这个目录，不会改动截图软件的设置。
3. **连接 iPad。** 如果 Windows 提示配置防火墙，请确认当前连接的是可信的专用网络。保持程序窗口打开，在 Safari 输入窗口显示的完整地址，例如 `http://192.168.1.23:8765`。请使用你电脑的实际 IP。
4. **试截一张图。** 等图片保存完成，图库最前面就会出现新截图。点开可查看原图。

## 在 iPad 上使用

### 把截图放进笔记

将 Safari 和 Goodnotes 分屏，长按图片本身，尝试拖入笔记。如果拖过去的是链接，可以点开原图，长按选择系统的“拷贝”，再到笔记中粘贴。跨应用拖拽仍需在实际设备上验证。

### 把照片传回电脑

点“上传照片” → “照片图库”，选择一张或多张照片。保持 Safari 在前台，等网页确认保存成功。部分上传失败时，点“重试未成功的照片”即可。

- 支持 JPEG、PNG、WebP，默认单张最大 32 MiB，最多 5000 万像素。若 Safari 提交的 HEIC / HEIF 无法上传，请先导出为 JPG。
- 电脑按收到的图片内容原样保存，不重新压缩。每张上传照片使用独立文件名，不覆盖已有截图。
- 默认展示所选文件夹顶层的全部受支持图片，最新的排在最前。切换目录不会移动或删除旧图片。

## 在电脑上管理图库

在 SnipGallery 窗口输入一个字母，再按回车。

| 命令 | 用途 |
| --- | --- |
| `D` | 更换截图读取和照片上传共用的文件夹 |
| `I` | 查看当前目录、图片数量和跳过文件的原因 |
| `N` | 选择用于显示访问地址的网卡 |
| `R` | 重新检测 IP 地址和防火墙状态 |
| `F` | 配置 Windows 防火墙规则 |
| `Q` | 停止服务并退出 |

**iPad 连不上？** 先按 `R` 并回车，核对 Safari 中的地址。电脑 IP 变化后，需要打开新网址。若地址正确，请检查两台设备是否能互访，以及路由器是否开启了访客网络隔离。

**新截图没出现？** 用 `I` 查看当前目录，确认截图实际保存在该目录顶层。修改 SnipGallery 的目录后，也要同步调整 Snipaste 的自动保存路径。

配置默认保存在 `%LOCALAPPDATA%\SnipGallery\config.json`。从 1.0.5 升级时，旧版上传的照片仍留在原处，详见[历史照片迁移说明](README_zh.md#105-的历史照片)。

## 开发与测试

[Go 启动器](launcher/main.go) 负责解包内置运行时并启动 [Python 服务](app/main.py)。服务定期扫描目录，通过服务器发送事件（SSE）通知[网页](app/web/)更新。断线时网页会自动重连，并通过轮询补充刷新。

在 Windows 上安装 Python 3.10 或更高版本后，可在项目根目录运行源码和后端测试。

```powershell
py -3 app/main.py
```

```powershell
py -3 -m unittest discover -s tests -v
```

修改源码后，已有的 EXE 不会自动更新。重新打包需要 Go 1.20 或更高版本。前端 DOM 测试另需 Node.js 和 npm。

[构建与测试命令](README_zh.md#完整源码与构建) · [测试报告及实机验证范围](docs/TEST_REPORT_zh.md) · [文件校验清单](SHA256SUMS.txt)

## 许可

项目采用 [MIT 许可证](LICENSE.txt)。内置运行时及其他组件的许可见[第三方声明](THIRD_PARTY_NOTICES.txt)。
