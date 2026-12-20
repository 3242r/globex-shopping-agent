# 仅构建测试依赖。BASE_IMAGE 必须由管理员指定为可信应用镜像的固定摘要。
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
USER root
RUN python -m ensurepip --upgrade && python -m pip install --no-cache-dir pytest==9.1.1 pytest-asyncio==1.4.0
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 DATA_DIR=/tmp/globex-data
WORKDIR /work
