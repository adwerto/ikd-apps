FROM python:3.14-alpine@sha256:796e9c52c7b3beed8cf23e09980e8ed932cbba357a62bf2db584620ebc857bbc
ARG BUILD_ARCH=aarch64
ARG BUILD_VERSION=0.2.6
LABEL io.hass.version="${BUILD_VERSION}" io.hass.type="app" io.hass.arch="${BUILD_ARCH}"
RUN apk add --no-cache tzdata
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=Europe/Warsaw IKD_DATA_DIR=/data/ikd IKD_CONFIG_DIR=/legacy IKD_EXPORT_DIR=/config
COPY src/ /opt/ikd/
COPY entrypoint.py healthcheck.py /opt/ikd/
WORKDIR /opt/ikd
HEALTHCHECK --interval=60s --timeout=10s --start-period=180s --retries=3 CMD ["python", "/opt/ikd/healthcheck.py"]
CMD ["python", "/opt/ikd/entrypoint.py"]
