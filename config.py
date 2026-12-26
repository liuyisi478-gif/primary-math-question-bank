from __future__ import annotations

import threading
import time
import webbrowser
import argparse

from olympiad_bank.server import create_server


def main() -> None:
    parser = argparse.ArgumentParser(description="本地奥数题库")
    parser.add_argument(
        "--no-browser", action="store_true", help="启动时不自动打开浏览器（用于测试）"
    )
    args = parser.parse_args()
    server = create_server()
    url = "http://127.0.0.1:8765"

    def open_browser() -> None:
        time.sleep(0.7)
        webbrowser.open(url)

    if not args.no_browser:
        threading.Thread(target=open_browser, daemon=True).start()
    print("=" * 58)
    print("本地奥数题库已启动")
    print(f"浏览器地址：{url}")
    print("关闭此窗口即可停止程序。原始试卷不会被修改。")
    print("=" * 58)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
