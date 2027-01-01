FROM python:3.12-slim
# OpenCV loads these two at import time
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY crossfoot crossfoot
RUN useradd --create-home app && mkdir /data && chown app /data
USER app
ENV XF_STORAGE_DIR=/data PYTHONUNBUFFERED=1
CMD ["uvicorn", "crossfoot.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
