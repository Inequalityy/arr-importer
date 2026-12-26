FROM python:3-alpine
LABEL org.opencontainers.image.source="https://github.com/inequalityy/arr-importer"
ENV PYTHONUNBUFFERED=1
COPY arr_importer.py /app/arr_importer.py
USER 568:568
CMD ["python", "/app/arr_importer.py"]
