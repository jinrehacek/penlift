FROM docker.io/library/debian:trixie-slim
# poppler: page images and text positions; python3-cairo / python3-pikepdf: PDF rendering (prebuilt)
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-cairo python3-pikepdf poppler-utils \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY *.py *.html *.png icon.svg manifest.webmanifest sw.js sdocx-ink ./
ENV SDOCX_INK_DATA=/data PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8765
# python as PID 1 ignores SIGTERM; SIGINT stops the server at once
STOPSIGNAL SIGINT
# set SDOCX_INK_PASSWORD to require a password (HTTP Basic auth)
CMD ["python3", "cli.py", "serve", "--host", "0.0.0.0", "--port", "8765", "--no-open"]
