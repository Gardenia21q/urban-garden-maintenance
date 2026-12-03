"""Run the seven-role course demonstration against isolated MySQL and Chrome."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from PIL import Image
from werkzeug.serving import make_server

from garden_app import create_app
from .mysql_support import mysql_instance


def main():
    chrome = os.environ.get("GARDEN_TEST_CHROME") or shutil.which("chrome") or str(
        Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
    )
    if not Path(chrome).is_file() or shutil.which("node") is None:
        raise RuntimeError("Chrome and Node must be installed for the browser smoke test.")
    with mysql_instance() as env, TemporaryDirectory(prefix="garden_browser_") as profile:
        env["GARDEN_DISTRICT_NAME"] = "浏览器演示区"
        password = "browser-fixture-only"
        photo = Path(env["GARDEN_ATTACHMENT_DIR"]).parent / "course-demo-photo.png"
        photo.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (12, 12), "#31825a").save(photo)
        for args in (["garden_app.baseline"], ["alembic", "upgrade", "head"],
                     ["flask", "--app", "garden_app", "seed-demo", "--password", password]):
            subprocess.run([sys.executable, "-m", *args], env=env, check=True, timeout=60)
        with patch.dict(os.environ, env):
            server = make_server("127.0.0.1", 0, create_app("acceptance"), threaded=True)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                subprocess.run(["node", str(Path(__file__).with_suffix(".mjs")), chrome, profile,
                                f"http://127.0.0.1:{server.port}", password, str(photo)], check=True, timeout=120)
            finally:
                server.shutdown()
                thread.join(timeout=5)
                server.server_close()


if __name__ == "__main__":
    main()
