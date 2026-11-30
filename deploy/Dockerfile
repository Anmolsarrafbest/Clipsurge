# Copyright (c) 2026 unlimitedera. All Rights Reserved.
FROM python:3.11-slim
WORKDIR /app
RUN pip install --no-cache-dir fastapi "uvicorn[standard]" numpy cryptography httpx pydantic
COPY clipsurge/__init__.py clipsurge/config.py clipsurge/settings.py clipsurge/learn.py /app/clipsurge/
COPY community_server /app/community_server
ENV COMMUNITY_DATA=/data PORT=8430 HOST=0.0.0.0 CLIPSURGE_DATA=/tmp/cs CLIPSURGE_LEARN_DIR=/tmp/cs/learn PYTHONPATH=/app
VOLUME /data
EXPOSE 8430
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8430/healthz')" || exit 1
CMD ["python", "-m", "community_server.app"]
