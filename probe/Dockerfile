FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/*
COPY wheels /wheels
RUN if ls /wheels/*.whl >/dev/null 2>&1; then export PIP_NO_INDEX=1; fi; pip install --find-links=/wheels --no-cache-dir websockets==15.0.1
COPY *.py ./
RUN chmod a+r *.py
CMD ["python","-u","agent.py"]
