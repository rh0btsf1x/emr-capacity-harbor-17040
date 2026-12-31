FROM python:3.12.7-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.lock /app/requirements.lock
RUN pip install --no-cache-dir -r /app/requirements.lock

COPY emr_platform /app/emr_platform
COPY db/init /app/db/init
COPY fixtures /app/fixtures
COPY instruction.md /app/instruction.md

EXPOSE 8765
CMD ["python3", "-m", "emr_platform.api_server"]
