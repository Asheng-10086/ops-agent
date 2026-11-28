# ops-agent 应用镜像
FROM python:3.11-slim

WORKDIR /app

# 先装依赖以利用镜像缓存
COPY requirements.txt .
# 先升级 pip：python:3.11-slim 内置的 pip 24.0 有解析索引 URL 的 bug
# （ValueError: Invalid IPv6 URL），升级后再装依赖
RUN python -m pip install --no-cache-dir --upgrade pip && \
    python -m pip install --no-cache-dir -r requirements.txt

# 拷贝项目代码（data/、logs/、.env 不打包进镜像，运行时通过卷挂载 / env_file 注入）
COPY app ./app

# 预建运行时目录（生产环境会被卷挂载覆盖；仅保证镜像脱离挂载也能启动）
RUN mkdir -p /app/data/logs /app/data/docs /app/data/vector_store /app/logs

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

# 入口：启动 Web 服务
CMD ["python", "-m", "app.server"]
