# metr_v1 trial image: Python analysis stack + Claude Code. No model keys and no truth.json ever enter it.
FROM node:20-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-pip ca-certificates procps \
 && pip3 install --no-cache-dir --break-system-packages \
      numpy==2.1.3 pandas==2.2.3 scipy==1.14.1 statsmodels==0.14.4 matplotlib==3.9.2 \
 && npm i -g @anthropic-ai/claude-code@2.1.319 \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /work /home/node/run && chown -R node:node /work /home/node/run
USER node
WORKDIR /work
CMD ["sleep", "infinity"]
