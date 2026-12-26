from __future__ import annotations

import argparse
import socket
import threading
import time
import webbrowser

from olympiad_bank.server import create_server


def port_in_use(host: str, port: int) -> bool:
    """端口已被监听说明题库已经在运行，避免再启动一个实例同时读写同一个数据库。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.6)
        return probe.connect_ex((host, port)) == 0


def main() -> None:
    parser = argparse.ArgumentParser(description="本地奥数题库")
    parser.add_argument(
        "--no-browser", action="store_true", help="启动时不自动打开浏览器（用于测试）"
    )
    parser.add_argument("--port", type=int, default=8765, help="服务端口，默认 8765")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    args = parser.parse_args()
    url = f"http://{args.host}:{args.port}"

    if port_in_use(args.host, args.port):
        print("=" * 58)
        print(f"题库已经在运行：{url}")
        print("没有重复启动，避免两个程序同时读写同一个数据库。")
        print("改完代码需要重启时，请先关掉原来那个黑色窗口。")
        print("=" * 58)
        if not args.no_browser:
            webbrowser.open(url)
        # 退出码 2 让启动脚本能识别「已在运行」，从而把提示停在窗口里
        raise SystemExit(2)

    server = create_server(host=args.host, port=args.port)

    def open_browser() -> None:
        time.sleep(0.7)
        webbrowser.open(url)

    if not args.no_browser:
        threading.Thread(target=open_browser, daemon=True).start()
    print("=" * 58)
    print("本地奥数题库已启动")
    print(f"浏览器地址：{url}")
    print("关闭此窗口即可停止程序。")
    print("=" * 58)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
