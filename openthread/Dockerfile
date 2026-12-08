FROM openthread/environment:latest

RUN apt-get update && apt-get install -y --no-install-recommends mosquitto-clients xxd && rm -rf /var/lib/apt/lists/*

COPY openthread /openthread
COPY openthread/entrypoint.sh /entrypoint.sh

RUN sed -i 's/\r$//' /entrypoint.sh && \
    chmod +x /entrypoint.sh && \
    find /openthread/script -type f -exec sed -i 's/\r$//' {} + && \
    chmod -R +x /openthread/script

RUN cd /openthread && \
    ./script/cmake-build simulation -DOT_COAP=ON -DOT_CLI=ON && \
    cp build/simulation/examples/apps/cli/ot-cli-ftd /usr/local/bin/ && \
    cp build/simulation/examples/apps/cli/ot-cli-mtd /usr/local/bin/ && \
    rm -rf /openthread