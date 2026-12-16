from types import TracebackType
import urllib.error
import urllib.request

import pytest

from scripts import healthcheck


class _DummyResponse:
    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> "_DummyResponse":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        return None


def test_healthcheck_returns_zero_on_http_200(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_urlopen(url: str, timeout: float = 0) -> _DummyResponse:
        captured["url"] = url
        captured["timeout"] = timeout
        return _DummyResponse(status=200)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    assert healthcheck.main() == 0
    assert captured == {"url": "http://127.0.0.1:8000/health", "timeout": 3}


def test_healthcheck_returns_one_on_non_200_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda url, timeout=0: _DummyResponse(status=503),
    )

    assert healthcheck.main() == 1


def test_healthcheck_returns_one_on_http_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def raise_http_error(url: str, timeout: float = 0) -> _DummyResponse:
        raise urllib.error.HTTPError(
            url=url,
            code=503,
            msg="Service Unavailable",
            hdrs=None,  # type: ignore[arg-type]
            fp=None,
        )

    monkeypatch.setattr(urllib.request, "urlopen", raise_http_error)

    assert healthcheck.main() == 1


def test_healthcheck_returns_one_on_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def raise_url_error(url: str, timeout: float = 0) -> _DummyResponse:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", raise_url_error)

    assert healthcheck.main() == 1
