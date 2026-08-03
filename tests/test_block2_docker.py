"""BLOCK 2 — Container.   20 điểm, 7 mục.

Test HÀNH VI của image, không phải regex trên Dockerfile: viết đúng chữ mà image
chạy sai thì vẫn là sai. Mọi khẳng định dưới đây đều lấy từ image đã build.

Cả file tự SKIP khi máy không có Docker đang chạy — khi đó 20 điểm này thành
điểm thưởng và 80 điểm còn lại được quy về thang 100. Cài Docker Desktop nhưng
chưa bật cũng tính là không có: CLI vẫn tồn tại, mọi lệnh vẫn fail.

Build một lần, dùng lại cho tất cả test (fixture scope="session").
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

# Ngưỡng dung lượng. python:3.11-slim + fastapi/uvicorn/httpx/pydantic ≈ 250MB.
# Con số này phải ĐO rồi mới đặt — đặt theo cảm tính là cách nhanh nhất để cả lớp
# rớt một test không ai sửa được.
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
    """Chạy container ở cổng 9001 để kiểm PORT có đọc từ biến môi trường không."""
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
def test_22_khong_chay_bang_root(image):
    """Root trong container + một lỗ thoát container = root trên máy chủ."""
    out = docker("run", "--rm", "--entrypoint", "id", image, "-u")
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() != "0", "container đang chạy bằng root — thiếu lệnh USER"


@rubric("2.3", 3, "đọc cổng từ biến PORT")
def test_23_ton_trong_bien_port(container):
    """Railway gán PORT ngẫu nhiên. Cố định 8000 là deploy 'success' mà URL chết."""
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
    """slim không có curl/wget. Viết `HEALTHCHECK CMD curl` thì container LUÔN
    unhealthy và log không nói một chữ nào về nguyên nhân."""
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
def test_25_thoat_sach_khi_nhan_sigterm(image):
    """Thiếu `exec` trong CMD: uvicorn là con của sh, SIGTERM dừng ở sh, uvicorn
    không bao giờ biết → Docker phải SIGKILL sau timeout → Block 3 và 5 vô nghĩa."""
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
def test_26_khong_co_secret_trong_image(image):
    """Secret đã nướng vào một layer là vĩnh viễn — xóa ở layer sau vẫn moi lại
    được bằng `docker history`."""
    out = docker("run", "--rm", "--entrypoint", "ls", image, "-a", "/app")
    listing = out.stdout.split()
    assert ".env" not in listing, ".env nằm trong image — thêm vào .dockerignore"
    assert ".git" not in listing, ".git nằm trong image — thêm vào .dockerignore"
    assert ".venv" not in listing, ".venv nằm trong image — thêm vào .dockerignore"


@rubric("2.7", 2, f"dung lượng image dưới {MAX_SIZE_MB}MB")
def test_27_dung_luong(image):
    out = docker("image", "inspect", "--format", "{{.Size}}", image)
    size_mb = int(out.stdout.strip()) / 1_000_000
    assert size_mb < MAX_SIZE_MB, (
        f"image {size_mb:.0f}MB, trần {MAX_SIZE_MB}MB — "
        "dùng python:3.11-slim và multi-stage để không mang theo pip cache"
    )
