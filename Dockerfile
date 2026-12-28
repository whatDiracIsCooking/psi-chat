FROM python:3.11-slim AS builder

WORKDIR /app
COPY pyproject.toml .
COPY src/ src/

RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir .

RUN python -c "from sentence_transformers import CrossEncoder, SentenceTransformer; \
    SentenceTransformer('all-MiniLM-L6-v2'); CrossEncoder('cross-encoder/ms-marco-MiniLM-L6-v2')"

# Optional image for the "convert" service: psi plus MinerU on CUDA. MinerU has its own
# environment, installed before anything of psi's so that code changes do not reinstall it.
FROM python:3.11-slim AS mineru

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv \
    && uv venv --python /usr/local/bin/python3.11 /opt/mineru \
    && uv pip install --no-cache --python /opt/mineru/bin/python "mineru[full]==4.5.6"

# vLLM compiles GPU kernels when it starts, which needs a C compiler. psi uses Tesseract to
# find page numbers in scanned PDFs.
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libc6-dev tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

# MINERU_HOME is a volume in compose.yml: the models are downloaded on first use.
ENV PSI_MINERU_BIN=/opt/mineru/bin/mineru-kit \
    MINERU_HOME=/models \
    TRITON_CACHE_DIR=/models/triton-cache \
    MINERU_MODEL_SMALL_BACKEND=torch \
    MINERU_MODEL_VLM_ENGINE=vllm \
    MINERU_TELEMETRY_DISABLED=1 \
    TOKENIZERS_PARALLELISM=false

WORKDIR /app

COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin/psi /usr/local/bin/psi
COPY --from=builder /root/.cache/huggingface /root/.cache/huggingface

ENTRYPOINT ["psi"]
CMD ["convert", "--help"]

# The default image, last so that a plain "docker build ." makes it.
FROM python:3.11-slim AS psi

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin/psi /usr/local/bin/psi
COPY --from=builder /root/.cache/huggingface /root/.cache/huggingface
COPY src/ /app/src/

ENV HF_HUB_OFFLINE=1
ENV TRANSFORMERS_OFFLINE=1
ENV TOKENIZERS_PARALLELISM=false

VOLUME /data
EXPOSE 8321

ENTRYPOINT ["psi"]
CMD ["serve", "--transport", "streamable-http"]
