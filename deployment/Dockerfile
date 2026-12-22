FROM python:3.11-slim

WORKDIR /app

ARG PACKAGE_MODE=unconnected
ENV PYTHONDONTWRITEBYTECODE=1

# Default images stay lightweight. Only the opt-in local model build needs
# PyTorch and the OpenCV system libraries. Keep weights out of the image.
RUN if [ "$PACKAGE_MODE" = real ]; then \
        apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
        && rm -rf /var/lib/apt/lists/* \
        && pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu \
            torch==2.7.1+cpu torchvision==0.22.1+cpu; \
    else test "$PACKAGE_MODE" = unconnected; fi

COPY ai ./ai

RUN if [ "$PACKAGE_MODE" = real ]; then \
        pip install --no-cache-dir './ai[models]'; \
    else pip install --no-cache-dir ./ai; fi

COPY deployment/fixtures/sample.mp4 ./deployment/fixtures/sample.mp4

EXPOSE 8000

CMD ["uvicorn", "ai.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
