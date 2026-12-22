# The reader's room: enough to read a PDF, nothing to phone home with.
# BillBox runs this image with --network none (see reader/reader-override.json).
FROM debian:trixie-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends poppler-utils python3 \
 && rm -rf /var/lib/apt/lists/* \
 && useradd -u 1000 -m reader
USER 1000:1000
WORKDIR /workspace
