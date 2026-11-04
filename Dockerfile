# Hosted demo (Hugging Face Spaces / any Docker host). The camp itself runs locally via start.bat.
FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends build-essential libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH CAMP_DATA=/home/user/data PYTHONUNBUFFERED=1
WORKDIR /home/user/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

# Bake the face model into the image so the first request doesn't download 280 MB.
RUN python -c "from insightface.app import FaceAnalysis; FaceAnalysis(name='buffalo_l', providers=['CPUExecutionProvider'], allowed_modules=['detection','recognition']).prepare(ctx_id=-1)" \
    && cd /home/user/.insightface/models && rm -f buffalo_l.zip buffalo_l/1k3d68.onnx buffalo_l/2d106det.onnx buffalo_l/genderage.onnx

COPY --chown=user . .

EXPOSE 7860
CMD ["sh", "-c", "python -m backend.demo && exec uvicorn backend.app:app --host 0.0.0.0 --port 7860 --proxy-headers --forwarded-allow-ips='*'"]
