FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MPLCONFIGDIR=/tmp/mpl
WORKDIR /srv/chatbi
COPY backend/pyproject.toml backend/
RUN pip install --no-cache-dir ./backend && mkdir -p /var/lib/chatbi && chown 10001 /var/lib/chatbi
COPY backend/app backend/app
COPY backend/config backend/config
COPY mock_server mock_server
USER 10001
CMD ["sh","-c","exec uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --workers ${WORKERS:-2} --no-access-log"]
