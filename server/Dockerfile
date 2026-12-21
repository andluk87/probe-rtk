FROM python:3.12-slim
WORKDIR /app
COPY wheels /wheels
RUN if ls /wheels/*.whl >/dev/null 2>&1; then export PIP_NO_INDEX=1; fi; pip install --find-links=/wheels --no-cache-dir fastapi==0.115.12 uvicorn==0.34.3 websockets==15.0.1
COPY app app
COPY web web
RUN chmod -R a+rX app web
CMD ["python","-m","app.main"]
