FROM python:3.12-slim
WORKDIR /app
COPY central central
COPY probe probe
COPY frontend frontend
RUN chmod -R a+rX central probe frontend
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENTRYPOINT ["python","-m"]
