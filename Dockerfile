FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --system --gid 10001 bot \
    && useradd --system --uid 10001 --gid 10001 --home-dir /app/data bot \
    && mkdir -p /app/data \
    && chown 10001:10001 /app/data
COPY main.py media_tools.py vehicle_knowledge.py support.py ./
USER 10001:10001
WORKDIR /app/data
CMD ["python", "-u", "/app/main.py"]
