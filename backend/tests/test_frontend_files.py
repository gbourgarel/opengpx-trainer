import logging
import logging.config

from fastapi.testclient import TestClient

from opengpx_trainer.__main__ import log_config
from opengpx_trainer.app import create_app
from opengpx_trainer.storage import Storage


def test_only_hashed_files_are_cached_without_revalidation(tmp_path, monkeypatch):
    web = tmp_path / "web"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("<html></html>")
    (web / "assets" / "index-abc.js").write_text("1")
    monkeypatch.setenv("OPENGPX_TRAINER_FRONTEND", str(web))
    with TestClient(create_app(Storage(tmp_path / "data"))) as client:
        page = client.get("/")
        assert page.headers["cache-control"] == "no-cache"
        again = client.get("/", headers={"If-None-Match": page.headers["etag"]})
        assert again.status_code == 304
        assert again.headers["cache-control"] == "no-cache"
        assert "cache-control" not in client.get("/assets/index-abc.js").headers


def test_access_log_has_the_time():
    config = log_config()
    formatter = logging.config.DictConfigurator(config).configure_formatter(
        config["formatters"]["access"]
    )
    args = ("1.2.3.4:0", "GET", "/", "1.1", 200)
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, "%s %s %s %s %s", args, None)
    line = formatter.format(record)
    assert line.startswith(formatter.formatTime(record))
    assert '"GET / HTTP/1.1" 200' in line
