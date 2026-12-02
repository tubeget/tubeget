#!/bin/sh
# Start the bgutil PO Token provider (used by yt-dlp to pass YouTube's
# bot check from data-center IPs), then the TubeGet app.
node /opt/bgutil/server/build/main.js --port 4416 &
exec uvicorn app:app --host 0.0.0.0 --port "${PORT:-8000}"





