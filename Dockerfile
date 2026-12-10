# OpenCV 4.12 requires NumPy < 2.3, which has no Python 3.15 wheel.
FROM python:3.13-slim-bookworm

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends curl unzip xvfb xauth fonts-wqy-zenhei; \
    curl -fsSL --retry 3 --connect-timeout 10 --max-time 180 \
        -o /tmp/google-chrome-stable.deb \
        https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb; \
    apt-get install -y --no-install-recommends /tmp/google-chrome-stable.deb; \
    chrome_version="$(google-chrome --product-version)"; \
    chrome_build="${chrome_version%.*}"; \
    chrome_milestone="${chrome_version%%.*}"; \
    cft_url=https://googlechromelabs.github.io/chrome-for-testing; \
    driver_version="$(curl -fsSL --retry 3 --connect-timeout 10 --max-time 60 \
        "$cft_url/LATEST_RELEASE_$chrome_build" || \
        curl -fsSL --retry 3 --connect-timeout 10 --max-time 60 \
        "$cft_url/LATEST_RELEASE_$chrome_milestone")"; \
    curl -fsSL --retry 3 --connect-timeout 10 --max-time 180 \
        -o /tmp/chromedriver.zip \
        "https://storage.googleapis.com/chrome-for-testing-public/$driver_version/linux64/chromedriver-linux64.zip"; \
    unzip -q /tmp/chromedriver.zip -d /tmp; \
    install -m 0755 /tmp/chromedriver-linux64/chromedriver /usr/local/bin/chromedriver; \
    google-chrome --version; \
    chromedriver --version; \
    rm -rf /tmp/google-chrome-stable.deb /tmp/chromedriver.zip /tmp/chromedriver-linux64 /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    LINUX_MODE=true \
    CHROMEDRIVER_PATH=/usr/local/bin/chromedriver \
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
COPY rainyun.py notify.py ICR.py stealth.min.js ./

USER rainyun
CMD ["xvfb-run", "-a", "python", "rainyun.py"]

LABEL org.opencontainers.image.source="https://github.com/JupiterFeng/Rainyun-Qiandao"
