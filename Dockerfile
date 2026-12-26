FROM python:3.13-slim
WORKDIR /srv
ENV FASTEMBED_CACHE_PATH=/models PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Download the embedding model now, so the container starts fast and works offline.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('sentence-transformers/all-MiniLM-L6-v2')"
COPY app app
COPY db db
RUN useradd --no-create-home app && chown -R app /models
USER app
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
