FROM docker.io/library/debian:trixie-slim
# poppler: page images and text positions; python3-cairo / python3-pikepdf: PDF rendering (prebuilt)
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-cairo python3-pikepdf python3-numpy python3-pil poppler-utils \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY penlift ./
COPY src/*.py ./src/
COPY web/ ./web/
ENV PENLIFT_DATA=/data PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8765
# python as PID 1 ignores SIGTERM; SIGINT stops the server at once
STOPSIGNAL SIGINT
# set PENLIFT_PASSWORD to require a password (HTTP Basic auth)
CMD ["./penlift", "serve", "--host", "0.0.0.0", "--port", "8765", "--no-open"]
