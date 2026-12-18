FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py media_analysis.py vehicle_knowledge.py ./
ENV DB_PATH=/data/autodoctor.db MEDIA_DIR=/data/autodoctor_media
VOLUME ["/data"]
CMD ["python", "main.py"]
