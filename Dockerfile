# Sweatmark in a container. The dashboard has no login: publish the port on this computer's
# loopback only, never on a network interface.
#
#   docker build -t sweatmark .
#   docker run --rm -p 127.0.0.1:8765:8765 \
#     -v sweatmark-data:/data -v "$HOME/Sweatmark Inbox":/inbox sweatmark
#
# Then open http://127.0.0.1:8765. Files put in ~/Sweatmark Inbox are imported automatically.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    SWEATMARK_CONTAINER=1 SWEATMARK_DATA=/data SWEATMARK_WATCH=/inbox

WORKDIR /app
COPY requirements.txt pyproject.toml README.md LICENSE ./
COPY sweatmark ./sweatmark
RUN pip install -r requirements.txt && pip install --no-deps . \
    && useradd --create-home --uid 1000 athlete && mkdir -p /data /inbox && chown athlete /data /inbox

USER athlete
VOLUME ["/data", "/inbox"]
EXPOSE 8765 8767
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/status', timeout=2)"
CMD ["sweatmark", "--no-browser", "--port", "8765"]
