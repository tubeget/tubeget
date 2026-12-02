FROM python:3.12-slim

# ffmpeg for yt-dlp merging/extraction; Node.js 20 + git for the
# bgutil PO Token provider that yt-dlp uses to pass YouTube's bot check.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg git curl ca-certificates \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# bgutil-ytdlp-pot-provider server (token provider on 127.0.0.1:4416)
RUN git clone --depth 1 https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git /opt/bgutil \
    && cd /opt/bgutil/server \
    && npm ci \
    && npx tsc

WORKDIR /app
COPY server/requirements.txt /app/server/requirements.txt
RUN pip install --no-cache-dir -r /app/server/requirements.txt

COPY . /app

WORKDIR /app/server
CMD ["sh", "start.sh"]
