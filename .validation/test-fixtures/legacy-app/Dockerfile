FROM python:3.14-alpine
RUN apk add --no-cache tzdata
COPY health.py entrypoint.py /opt/ikd/
HEALTHCHECK --interval=60s --timeout=10s --start-period=180s --retries=3 CMD python /opt/ikd/health.py --check
CMD ["python", "/opt/ikd/entrypoint.py"]
