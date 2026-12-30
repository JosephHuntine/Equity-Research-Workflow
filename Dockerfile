FROM python:3.12-slim

ENV PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 desk \
    && install -d -o desk -g desk /data/runs

COPY *.py ./
COPY config/ config/
COPY examples/ examples/
COPY integrated_desk/ integrated_desk/
COPY roles/ roles/
COPY web/ web/

USER desk
ENTRYPOINT ["python", "web_server.py", "--output", "/data/runs"]
