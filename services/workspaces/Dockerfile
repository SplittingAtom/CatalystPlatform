# Workspaces BFF — build context is services/workspaces/
FROM python:3.12-slim

WORKDIR /srv
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

RUN addgroup --system --gid 1001 bff && adduser --system --uid 1001 --gid 1001 bff
USER bff

EXPOSE 8000
CMD ["uvicorn", "app.main:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8000"]
