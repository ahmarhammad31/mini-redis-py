import pytest

import miniredis
from miniredis.__main__ import main


def test_version_is_set() -> None:
    assert miniredis.__version__ == "0.1.0"


def test_main_uses_default_port(capsys: pytest.CaptureFixture[str]) -> None:
    main([])
    assert "127.0.0.1:6380" in capsys.readouterr().out


def test_main_accepts_port_and_host(capsys: pytest.CaptureFixture[str]) -> None:
    main(["--port", "1234", "--host", "0.0.0.0"])
    assert "0.0.0.0:1234" in capsys.readouterr().out


def test_main_rejects_non_integer_port() -> None:
    with pytest.raises(SystemExit):
        main(["--port", "abc"])
