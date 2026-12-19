"""SnipGallery Windows entry point. All application imports are standard library."""
import argparse
import json
import os
import shutil
import sys
import threading
import time
import webbrowser
from pathlib import Path

from config import PORT, DEFAULTS, config_path, load, save, ensure_folder
from images import Catalog
from network import NetworkInfo, candidates, automatic_choice
from server import GalleryServer
from uploads import UploadStore


def create_gallery(config):
    catalog = Catalog(config["screenshot_folder"], config["scan_interval"], config["settle_seconds"],
                      0 if config["show_all_images"] else config["max_images"],
                      config["max_image_mb"] * 1024 * 1024)
    return catalog, UploadStore(catalog.root, catalog.limit, catalog=catalog)


def switch_folder(server, config, proposed, path):
    """Save a valid selection before atomically switching both read and upload."""
    catalog, uploads = create_gallery(proposed)
    try:
        catalog.start()
        save(path, proposed)
    except BaseException:
        catalog.close()
        raise
    old_catalog, old_uploads = server.replace_target(catalog, uploads)
    config.update(proposed)
    if old_uploads:
        old_uploads.close()
    old_catalog.close()


def choose_network(items, preferred):
    print("\n检测到以下有效 IPv4 地址（用于选择推荐网址）：")
    default = automatic_choice(items, preferred)
    for i, c in enumerate(items, 1):
        marker = "推荐" if c == default else ""
        kind = "虚拟/VPN，需确认 iPad 可达" if c.virtual else "物理 Wi-Fi / 以太网"
        print(f"  {i}. {c.alias} | {c.ip}/{c.prefix} | {c.profile} | {kind} {marker}")
    if not items:
        print("  暂无可用地址。连接可信 Wi-Fi / 以太网，并在 Windows 设置中设为专用网络。")
        return None
    while True:
        value = input("选择编号；回车使用推荐：").strip()
        if not value:
            return default
        if value.isdigit() and 1 <= int(value) <= len(items):
            selected = items[int(value) - 1]
            if selected.profile != "Private":
                print("当前网络不是专用网络；如 iPad 无法连接，请在 Windows 设置中将可信网络设为专用。")
            return selected


def main(argv=None):
    parser = argparse.ArgumentParser(description="Snipaste → iPad 截图图库，支持手动上传照片")
    parser.add_argument("--choose-folder", action="store_true", help="选择截图与网页上传共用目录并保存，运行中的服务需重启")
    parser.add_argument("--config", type=Path, default=config_path(), help="配置文件路径")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开电脑浏览器")
    parser.add_argument("--diagnose", action="store_true", help="输出本机网卡、防火墙检测结果")
    parser.add_argument("--self-test", action="store_true", help="使用内置运行时运行只读自动测试，不更改防火墙")
    args = parser.parse_args(argv)
    if os.name != "nt":
        print("此入口用于 Windows 10/11；跨平台自动测试请运行 tests。")
        return 1
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    from windows import powershell, pick_folder, message, install_firewall
    if args.self_test:
        import unittest
        suite = unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parent.parent / "tests"), pattern="test_*.py")
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
    if args.diagnose:
        print(json.dumps(powershell("network.ps1", "-Program", sys.executable, "-CheckFirewall"), ensure_ascii=False, indent=2))
        return 0
    try:
        config = load(args.config)
    except (OSError, ValueError) as e:
        print(f"配置无法读取：{e}")
        if args.config.exists():
            backup = args.config.with_name("config.invalid-" + time.strftime("%Y%m%d-%H%M%S") + ".json")
            shutil.copyfile(args.config, backup)
            print(f"原配置已备份：{backup}")
        config = dict(DEFAULTS)
    if not ensure_folder(config, pick_folder, message, force=args.choose_folder):
        print("已取消目录选择，未启动服务。")
        return 0
    save(args.config, config)
    print(f"配置文件：{args.config}\n统一图片目录（截图与网页上传）：{config['screenshot_folder']}")
    if args.choose_folder:
        print("目录已保存。请关闭旧服务后重新双击 Start.cmd。")
        return 0
    catalog, uploads = create_gallery(config)
    network = NetworkInfo()
    print(f"网页上传照片保存位置：{uploads.root}（与电脑截图相同）")
    print("请将 Snipaste 自动保存路径设为此目录；本程序不会修改 Snipaste 设置。")
    legacy = args.config.resolve().parent / "Uploads"
    if legacy.is_dir() and legacy.resolve() != catalog.root:
        print(f"旧版上传目录保留在：{legacy}；需要合并历史照片时，请复制到当前统一图片目录。")
    try:
        server = GalleryServer(("0.0.0.0", PORT), catalog, network, uploads)
    except OSError as e:
        print(f"\n无法监听固定端口 {PORT}：{e}\n可能已有图库或其他程序占用端口。")
        print("先关闭已有图库窗口；也可在 PowerShell 查看占用进程：")
        print("Get-NetTCPConnection -LocalPort 8765 -State Listen | Select-Object LocalAddress,OwningProcess")
        print("在任务管理器中核对 PID 后关闭对应程序，再重试。程序不会自动结束其他进程。")
        return 1
    stopped = threading.Event()
    firewall_ok = None
    firewall_warning = ""

    def detect(*, interactive=False, check_firewall=False):
        nonlocal firewall_ok, firewall_warning
        try:
            extra = ("-CheckFirewall",) if check_firewall else ()
            result = powershell("network.ps1", "-Program", sys.executable, *extra, timeout=15)
            items = candidates(result.get("adapters", []))
            if check_firewall:
                firewall_ok = result.get("firewall_ok") is True
                firewall_warning = ""
                if result.get("firewall_all_enabled") is False:
                    firewall_warning = "Windows 防火墙未完全启用，图库可能在其他网络可访问。请开启防火墙并仅在可信局域网使用。"
            if interactive:
                selected = choose_network(items, config["preferred_adapter"])
                if selected:
                    config["preferred_adapter"] = selected.guid
                    save(args.config, config)
            else:
                selected = automatic_choice(items, config["preferred_adapter"])
            if not selected:
                detail = "暂未检测到推荐地址；输入 N 选择网卡，或等待网络恢复。"
            elif selected.profile != "Private":
                detail = "当前网络不是专用网络；Windows 防火墙可能阻止 iPad 连接。"
            elif not firewall_ok and not firewall_warning:
                detail = "防火墙规则未确认；如 iPad 无法连接，输入 F 配置。"
            else:
                detail = "已检测到专用网络地址。"
            if firewall_warning:
                detail += firewall_warning
            previous = network.public()
            network.update(selected, firewall_ok, detail)
            current = network.public()
            if current != previous:
                if current["urls"]:
                    print("\niPad 访问地址：\n" + "\n".join(current["urls"]))
                    print(f"网卡：{selected.alias}")
                print(current["message"])
                if not interactive and len(items) > 1:
                    print("检测到多个地址；输入 N 回车可查看并更换所用网卡。")
            return check_firewall and result.get("firewall_needs_setup") is True
        except (OSError, RuntimeError, ValueError) as e:
            network.discovery_failed()
            print(f"地址重新检测失败：{e}；服务继续运行，将自动重试。")
            return False

    def configure_firewall():
        if not install_firewall():
            print("防火墙配置已取消或未成功。图库继续运行，如需重试请按 F 并回车。")
        detect(check_firewall=True)

    serving = False
    try:
        if detect(check_firewall=True):
            print("\n需要更新 SnipGallery 防火墙规则，Windows 将请求管理员授权。")
            print("专用网络 LocalSubnet 允许 TCP 8765；公用/域网络禁止。取消后仍可本机预览，iPad 可能无法连接。")
            configure_firewall()
        catalog.start()
        threading.Thread(target=server.serve_forever, daemon=True, name="http-server").start()
        serving = True
        print(f"\nSnipaste 局域网截图图库已启动\n\n统一图片目录：{config['screenshot_folder']}\n服务端口：{PORT}")
        print("展示范围：" + ("文件夹内全部支持的图片" if config["show_all_images"] else
                            f"最新 {config['max_images']} 个候选文件"))
        print("\niPad 访问地址：\n" + ("\n".join(network.public()["urls"]) or "暂未检测到地址，正在自动重试。"))
        print("局域网访问由 Windows 防火墙控制，程序不再额外检查浏览器来源或子网。")
        print("\n电脑本机预览：http://127.0.0.1:8765")
        print("HTTP 未加密；同一允许访问的局域网内其他设备可能看到图片、上传照片。")
        print("N 回车：选择网卡 / 重新检测；R 回车：重新检测；D 回车：更换统一图片目录；F 回车：配置防火墙；I 回车：图片读取诊断。")
        print("Q 回车或 Ctrl+C 停止服务。不要关闭此窗口，除非要停止图库。\n")
        if not args.no_browser:
            webbrowser.open("http://127.0.0.1:8765")
        import msvcrt
        typed = ""
        # Only the main thread reads network state, saves config, or displays dialogs.
        next_check = time.monotonic() + 5
        while not stopped.is_set():
            command = ""
            if msvcrt.kbhit():
                key = msvcrt.getwch()
                if key == "\x03":
                    raise KeyboardInterrupt
                if key == "\r":
                    print()
                    command, typed = typed.strip().lower(), ""
                elif key == "\b":
                    if typed:
                        typed = typed[:-1]
                        print("\b \b", end="", flush=True)
                elif key in ("\x00", "\xe0"):
                    msvcrt.getwch()
                elif key.isprintable() and len(typed) < 20:
                    typed += key
                    print(key, end="", flush=True)
            else:
                stopped.wait(0.1)
            if command == "q":
                break
            if command == "i":
                print(json.dumps(server.catalog.diagnostics(), ensure_ascii=False, indent=2))
                print("网页上传与截图共用此目录；已存在的图片不会被覆盖。")
            if command in ("n", "r"):
                detect(interactive=command == "n", check_firewall=command == "r")
            elif command == "f":
                configure_firewall()
            elif command == "d":
                proposed = dict(config)
                if ensure_folder(proposed, pick_folder, message, force=True):
                    try:
                        switch_folder(server, config, proposed, args.config)
                        print("新统一图片目录（截图与网页上传）：" + config["screenshot_folder"])
                        print("请确认 Snipaste 自动保存路径也使用此目录；原目录中的图片保留。")
                    except (OSError, ValueError, RuntimeError) as e:
                        print(f"目录切换未完成，继续使用原目录：{e}")
                detect()
            if time.monotonic() >= next_check:
                detect()
                next_check = time.monotonic() + 5
    except KeyboardInterrupt:
        pass
    finally:
        stopped.set()
        if serving:
            server.close()
        else:
            server.server_close()
        server.catalog.close()
        if server.uploads:
            server.uploads.close()
    print("图库已停止，截图原文件保持不变。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as e:
        print(f"无法继续：{e}\n请检查配置/目录权限；可双击 ChooseFolder.cmd 重新选择目录。")
        raise SystemExit(1)
