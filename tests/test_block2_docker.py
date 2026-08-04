"""BLOCK 2 — Container.   20 points, 7 items.

Tests the image's BEHAVIOUR, not regexes over the Dockerfile: writing the right
words while the image behaves wrongly is still wrong. Every assertion below comes
from the built image.

The whole file SKIPs itself when Docker is not running — those 20 points then
become bonus and the remaining 80 are scaled to 100. Docker Desktop installed but
not started counts as absent too: the CLI is there, every command still fails.

Build once, reuse for every test (fixture scope="session").
"""

from __future__ import annotations

import json
import subprocess
import time
import uuid

import pytest

from conftest import needs_docker, rubric

pytestmark = needs_docker

IMAGE = f"coach-test:{uuid.uuid4().hex[:8]}"

# Size threshold. python:3.11-slim + fastapi/uvicorn/httpx/pydantic ≈ 250MB.
# This number has to be MEASURED before it is set — guessing it is the fastest way
# to fail a whole class on a test nobody can fix.
MAX_SIZE_MB = 450


def docker(*args, timeout=180, check=False):
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=timeout, check=check
    )


@pytest.fixture(scope="session")
def image():
    build = docker("build", "-t", IMAGE, ".", timeout=900)
    if build.returncode != 0:
        pytest.fail("docker build thất bại:\n" + build.stderr[-3000:])
    yield IMAGE
    docker("rmi", "-f", IMAGE, timeout=120)


@pytest.fixture(scope="session")
def container(image):
    """Run the container on port 9001 to check that PORT is read from the environment."""
    run = docker(
        "run", "-d", "--rm",
        "-e", "PORT=9001",
        "-e", "MODEL_PROVIDER=gemini",
        "-e", "GOOGLE_API_KEY=fake-key-for-test",
        "-p", "9001:9001",
        image,
    )
    if run.returncode != 0:
        pytest.fail("docker run thất bại:\n" + run.stderr[-2000:])
    cid = run.stdout.strip()
    yield cid
    docker("stop", "-t", "5", cid, timeout=60)


# ═══════════════════════════════════════════════════════════════════════════
@rubric("2.1", 4, "docker build thành công")
def test_21_build(image):
    assert image


@rubric("2.2", 3, "chạy bằng user thường, không phải root")
def test_22_does_not_run_as_root(image):
    """Root inside the container + one container escape = root on the host."""
    out = docker("run", "--rm", "--entrypoint", "id", image, "-u")
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() != "0", "container đang chạy bằng root — thiếu lệnh USER"


@rubric("2.3", 3, "đọc cổng từ biến PORT")
def test_23_respects_the_port_variable(container):
    """Railway assigns a random PORT. Hardcoding 8000 is a 'successful' deploy with a
    dead URL."""
    import httpx

    for _ in range(30):
        try:
            r = httpx.get("http://127.0.0.1:9001/", timeout=2.0)
            assert r.status_code == 200
            return
        except httpx.HTTPError:
            time.sleep(1)
    pytest.fail("container không trả lời ở cổng 9001 — PORT chưa được đọc từ môi trường")


@rubric("2.4", 3, "HEALTHCHECK có thật và báo healthy")
def test_24_healthcheck(container):
    """slim images have neither curl nor wget. Writing `HEALTHCHECK CMD curl` makes the
    container ALWAYS unhealthy, and the logs say nothing about why."""
    for _ in range(60):
        out = docker("inspect", "--format", "{{json .State.Health}}", container)
        health = out.stdout.strip()
        if health and health != "null":
            state = json.loads(health)
            if state.get("Status") == "healthy":
                return
            if state.get("Status") == "unhealthy":
                pytest.fail("HEALTHCHECK báo unhealthy — dùng curl trong image slim?")
        else:
            pytest.fail("image không khai báo HEALTHCHECK")
        time.sleep(1)
    pytest.fail("HEALTHCHECK không đạt healthy trong 60s — start-period quá ngắn?")


@rubric("2.5", 3, "uvicorn là PID 1, nhận được SIGTERM")
def test_25_exits_cleanly_on_sigterm(image):
    """Without `exec` in CMD: uvicorn is a child of sh, SIGTERM stops at sh, uvicorn
    never finds out → Docker has to SIGKILL after the timeout → Blocks 3 and 5 become
    meaningless."""
    run = docker(
        "run", "-d",
        "-e", "MODEL_PROVIDER=gemini", "-e", "GOOGLE_API_KEY=fake", "-e", "DRAIN_DELAY_S=2",
        image,
    )
    assert run.returncode == 0, run.stderr
    cid = run.stdout.strip()
    try:
        time.sleep(8)
        started = time.time()
        docker("stop", "-t", "30", cid, timeout=90)
        took = time.time() - started

        out = docker("inspect", "--format", "{{.State.ExitCode}}", cid)
        code = out.stdout.strip()

        assert took < 25, f"mất {took:.0f}s mới dừng — SIGTERM không tới được uvicorn"
        assert code == "0", f"exit code {code} (137 = bị SIGKILL vì phớt lờ SIGTERM)"
    finally:
        docker("rm", "-f", cid, timeout=60)


@rubric("2.6", 2, "image không mang theo .env, .git")
def test_26_no_secrets_in_the_image(image):
    """A secret baked into a layer is permanent — deleting it in a later layer still
    leaves it recoverable with `docker history`."""
    out = docker("run", "--rm", "--entrypoint", "ls", image, "-a", "/app")
    listing = out.stdout.split()
    assert ".env" not in listing, ".env nằm trong image — thêm vào .dockerignore"
    assert ".git" not in listing, ".git nằm trong image — thêm vào .dockerignore"
    assert ".venv" not in listing, ".venv nằm trong image — thêm vào .dockerignore"


@rubric("2.7", 2, f"dung lượng image dưới {MAX_SIZE_MB}MB")
def test_27_image_size(image):
    out = docker("image", "inspect", "--format", "{{.Size}}", image)
    size_mb = int(out.stdout.strip()) / 1_000_000
    assert size_mb < MAX_SIZE_MB, (
        f"image {size_mb:.0f}MB, trần {MAX_SIZE_MB}MB — "
        "dùng python:3.11-slim và multi-stage để không mang theo pip cache"
    )
