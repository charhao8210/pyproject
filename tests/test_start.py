"""One-click start: start.bat runs `python -m app`."""

import socket
from pathlib import Path

import app.__main__ as launcher


def test_another_port_is_used_while_a_program_holds_the_usual_one(monkeypatch) -> None:
    with socket.socket() as busy:
        busy.bind((launcher.HOST, 0))
        busy.listen()
        monkeypatch.setattr(launcher, "PORT", busy.getsockname()[1])
        assert not launcher.already_running()
        assert launcher.free_port() not in (0, launcher.PORT)


def test_start_bat_is_readable_by_cmd() -> None:
    script = (Path(__file__).parents[1] / "start.bat").read_bytes()
    assert script.isascii() and script.count(b"\n") == script.count(b"\r\n") > 0
