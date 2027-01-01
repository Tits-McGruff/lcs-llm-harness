FROM python:3.14-slim-bookworm@sha256:4d84f2ac464feeb211ba2fdc3e8766446938404b01ab71b16171404119d20b85
RUN useradd -u 10001 -M -d /workspace player && install -o player -g player -d /workspace /workspace/software
COPY lcs /usr/local/lib/python3.14/site-packages/lcs
COPY bridge.py /opt/bridge.py
ENV HOME=/workspace PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/workspace/software
WORKDIR /workspace
USER player
ENTRYPOINT ["timeout", "--kill-after=2"]
