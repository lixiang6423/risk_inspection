# syntax=docker/dockerfile:1

# ==================== 1. 构建阶段：仅安装第三方 Python 依赖（不打入业务代码与模型） ====================
FROM python:3.11-slim AS builder

ARG PIP_INDEX_URL=https://pypi.org/simple
ARG PIP_TRUSTED_HOST=""
ARG EXTRAS=api,semantic

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# 仅复制 pyproject.toml 提取依赖清单，不复制 src/、config/ 等项目代码
COPY pyproject.toml ./

RUN set -eu; \
    python -c 'import os, tomllib; \
data = tomllib.loads(open("pyproject.toml", encoding="utf-8").read()); \
deps = list(data.get("project", {}).get("dependencies", [])); \
opt = data.get("project", {}).get("optional-dependencies", {}); \
extras = [e.strip() for e in os.environ.get("EXTRAS", "").split(",") if e.strip()]; \
[deps.extend(opt.get(e, [])) for e in extras]; \
open("/tmp/requirements.txt", "w", encoding="utf-8").write("\n".join(deps) + "\n")'; \
    PIP_ARGS=""; \
    if [ -n "${PIP_INDEX_URL}" ]; then PIP_ARGS="${PIP_ARGS} -i ${PIP_INDEX_URL}"; fi; \
    if [ -n "${PIP_TRUSTED_HOST}" ]; then PIP_ARGS="${PIP_ARGS} --trusted-host ${PIP_TRUSTED_HOST}"; fi; \
    pip install --upgrade pip setuptools wheel ${PIP_ARGS}; \
    pip install -r /tmp/requirements.txt ${PIP_ARGS}


# ==================== 2. 运行阶段：纯净依赖运行镜像（代码与向量模型运行时挂载） ====================
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH="/app/src" \
    FASTEMBED_CACHE_PATH="/models"

# 安装 onnxruntime / scipy 所需的 OpenMP 运行时与时区数据
RUN apt-get update && \
    apt-get install -y --no-install-recommends libgomp1 tzdata && \
    rm -rf /var/lib/apt/lists/*

# 创建非 root 运行用户
RUN groupadd --gid 1000 appuser && \
    useradd --uid 1000 --gid 1000 --create-home --shell /bin/bash appuser

# 仅复制第三方依赖虚拟环境
COPY --from=builder /opt/venv /opt/venv

# 预建挂载点目录：
#   /app    -> 挂载项目代码目录（需包含 src/、config/，可选包含 output/）
#   /models -> 挂载本地向量模型缓存目录（fastembed 优先读取 FASTEMBED_CACHE_PATH）
WORKDIR /app
RUN mkdir -p /app /models && chown -R appuser:appuser /app /models

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)" || exit 1

# 通过 PYTHONPATH=/app/src 直接运行挂载进来的项目代码（无需在镜像内 pip install 源码）
CMD ["python", "-m", "risk_inspection", "serve", "--host", "0.0.0.0", "--port", "8000", "--upload-dir", "/app/output/uploads"]
