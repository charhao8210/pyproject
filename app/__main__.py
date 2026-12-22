"""`python -m app` (what start.bat runs): start the server, then open the page in the browser."""

import http.client
import socket
import urllib.request
import webbrowser

import uvicorn

HOST = "127.0.0.1"
PORT = 8000


def already_running() -> bool:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/", timeout=2) as page:
            return b"<title>Code Visual Debugger</title>" in page.read()
    except (OSError, http.client.HTTPException):
        return False


def free_port() -> int:
    """PORT, or any free one while another program holds it."""
    with socket.socket() as probe:
        try:
            probe.bind((HOST, PORT))
        except OSError:
            probe.bind((HOST, 0))
        return probe.getsockname()[1]


class Server(uvicorn.Server):
    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        url = f"http://{self.config.host}:{self.config.port}"
        print(f"\nCode Visual Debugger 已啟動：{url}\n使用時請不要關閉這個視窗；要結束就把它關掉。\n", flush=True)
        webbrowser.open(url)


def main() -> None:
    if already_running():  # start.bat clicked twice
        webbrowser.open(f"http://{HOST}:{PORT}")
        return
    try:
        Server(uvicorn.Config("app.main:app", host=HOST, port=free_port(), log_level="warning")).run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
