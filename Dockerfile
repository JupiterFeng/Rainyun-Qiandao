# OpenCV 4.12 requires NumPy < 2.3, which has no Python 3.15 wheel.
FROM python:3.13-slim-bookworm

# 只安装真实 Google Chrome：Patchright 直接驱动系统 Chrome（channel="chrome"），
# 不再需要 ChromeDriver，也不再依赖 stealth.min.js 之类的 JS 层伪造脚本。
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends curl xvfb xauth fonts-wqy-zenhei; \
    curl -fsSL --retry 3 --connect-timeout 10 --max-time 180 \
        -o /tmp/google-chrome-stable.deb \
        https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb; \
    apt-get install -y --no-install-recommends /tmp/google-chrome-stable.deb; \
    google-chrome --version; \
    rm -rf /tmp/google-chrome-stable.deb /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    LINUX_MODE=true \
    MAX_WORKERS=2 \
    MAX_RETRIES=2

WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip check

RUN useradd --create-home --uid 10001 rainyun \
    && mkdir -p /app/temp/cookies \
    && chown -R rainyun:rainyun /app
COPY rainyun.py notify.py ICR.py ./

USER rainyun
# 1920x1080 的虚拟屏幕 + 1280x720 的真实窗口：保证 outer 尺寸小于屏幕，
# 避免 Cap 的 window_exceeds_screen / viewport_override 检查命中。
CMD ["xvfb-run", "-a", "-s", "-screen 0 1920x1080x24", "python", "rainyun.py"]

LABEL org.opencontainers.image.source="https://github.com/JupiterFeng/Rainyun-Qiandao"
