FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# 安装 Linux 版 Stockfish 引擎与 OpenCV 运行时依赖
# Debian 将 stockfish 安装在 /usr/games/stockfish，软链到 /usr/local/bin 以便 shutil.which("stockfish") 自动发现
RUN apt-get update && \
    apt-get install -y --no-install-recommends stockfish libglib2.0-0 && \
    ln -sf /usr/games/stockfish /usr/local/bin/stockfish && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app/host

COPY host/requirements.txt /app/host/requirements.txt
RUN pip install --no-cache-dir -r /app/host/requirements.txt

COPY host/ /app/host/

# 默认启用 DeepSeek 配置模板（也可通过 docker-compose 挂载自定义 config.yaml 覆盖）
RUN cp -n /app/host/config.example.yaml /app/host/config.yaml && \
    mkdir -p /app/host/data

EXPOSE 8000

CMD ["python", "-m", "chess_coach"]
