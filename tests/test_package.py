"""The share package must never contain the owner's data, keys, tokens or databases."""
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not shutil.which("zip") or not (ROOT / "frontend" / "dist" / "index.html").exists(), reason="needs zip and a built frontend")
def test_share_package_has_no_private_files(tmp_path):
    out = tmp_path / "share.zip"
    subprocess.run([str(ROOT / "scripts" / "package.sh"), str(out)], check=True, env={"NO_BUILD": "1", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}, capture_output=True)
    names = zipfile.ZipFile(out).namelist()
    private = [n for n in names if n != ".env.example" and re.search(r"(^|/)(\.env|data|\.venv|node_modules|\.garminconnect|__pycache__|\.git)(/|$)|\.db($|-)|\.fit$", n)]
    assert not private, private
    for needed in ("run.sh", "pyproject.toml", "uv.lock", ".python-version", ".env.example", "frontend/dist/index.html", "backend/app/main.py"):
        assert needed in names, needed
    env_example = zipfile.ZipFile(out).read(".env.example").decode()
    assert not re.search(r"sk-ant-[A-Za-z0-9_-]{10,}", env_example)
    assert "ANTHROPIC_API_KEY=\n" in env_example          # the template ships with an empty key
