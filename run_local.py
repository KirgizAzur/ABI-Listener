"""Start the listener locally on the gaming PC and open the browser.

The game-only capture needs this process to stay alive: it owns the WASAPI
process-loopback stream.  Do not deploy this script on a remote server — use
``gunicorn app:app`` there instead.
"""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)


def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def pick_port(host: str, start: int) -> int:
    for port in range(start, start + 30):
        if port_free(host, port):
            return port
    raise SystemExit(f"Не найден свободный порт в диапазоне {start}-{start + 29}")


def main() -> None:
    ap = argparse.ArgumentParser(description="ABI Sound Listener local server")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8756)
    ap.add_argument("--lan", action="store_true", help="слушать на всех интерфейсах (для телефона)")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    host = "0.0.0.0" if args.lan else args.host
    port = pick_port(host, args.port)

    from app import LOCAL_OK, LOCAL_REASON, VERSION, app, library, live_engine

    url = f"http://127.0.0.1:{port}/"
    print("=" * 58)
    print(f"  ABI SOUND LISTENER  v{VERSION}")
    print("=" * 58)
    print(f"  Сайт:        {url}")
    if args.lan:
        try:
            lan_ip = socket.gethostbyname(socket.gethostname())
            print(f"  Для телефона: http://{lan_ip}:{port}/")
            print("  ⚠ Доступ по LAN без пароля — только доверенная сеть.")
        except OSError:
            pass
    if LOCAL_OK:
        print("  Захват игры:  ДОСТУПЕН (WASAPI Process Loopback)")
    else:
        print(f"  Захват игры:  НЕДОСТУПЕН — {LOCAL_REASON}")
    lib = library.status()
    print(f"  Библиотека:   {lib['sounds']} звуков · {lib['items']} предметов · {lib['templates']} шаблонов")
    print("  Остановить:   Ctrl+C")
    print("=" * 58)

    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    try:
        app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)
    except KeyboardInterrupt:
        print("\nОстанавливаю захват...")
        live_engine.stop()
        print("Готово.")


if __name__ == "__main__":
    main()
