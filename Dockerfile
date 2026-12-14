FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

# deps first so code edits do not reinstall the world
COPY pyproject.toml README.md ./
RUN pip install --no-cache-dir fastapi uvicorn streamlit httpx

COPY jejakgit ./jejakgit
COPY ui ./ui
RUN pip install --no-cache-dir --no-deps .

ENV JEJAKGIT_DB=/data/jejakgit.db
EXPOSE 8000 8501
CMD ["uvicorn", "jejakgit.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
