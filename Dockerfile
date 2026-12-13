# syntax=docker/dockerfile:1

# ---------- Etapa 1: dependências ----------
# Imagens do espelho público da AWS (mesmo conteúdo do Docker Hub, sem limite de pull anônimo).
FROM public.ecr.aws/docker/library/python:3.11-slim AS build
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# ---------- Etapa 2: execução ----------
FROM public.ecr.aws/docker/library/python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8003 \
    GUNICORN_WORKERS=2
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build /install /usr/local
COPY app.py iam_db.py ./
# Script do banco, usado pelo Job de inicialização no Kubernetes.
COPY db/ /app/db/

EXPOSE 8003
USER 10001
HEALTHCHECK --interval=15s --timeout=3s --start-period=15s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health', timeout=2)" || exit 1
# gunicorn em produção (o app.run do app.py é só para desenvolvimento).
CMD exec gunicorn --bind "0.0.0.0:${PORT}" --workers "${GUNICORN_WORKERS}" --threads 4 \
    --access-logfile - --error-logfile - app:app
