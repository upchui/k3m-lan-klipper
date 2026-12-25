# The 3D view of the emulated printer
ARG PYTHON_RUN_IMAGE
FROM ${PYTHON_RUN_IMAGE}
ARG EMULATOR_AIOHTTP_VERSION
RUN pip install --no-cache-dir "aiohttp==${EMULATOR_AIOHTTP_VERSION}"
ARG EMULATOR_THREE_URL EMULATOR_THREE_SHA256
ADD --checksum=sha256:${EMULATOR_THREE_SHA256} ${EMULATOR_THREE_URL} /tmp/three.tgz
RUN mkdir -p /viewer/web/three \
 && tar xzf /tmp/three.tgz -C /viewer/web/three --strip-components=1 \
    package/LICENSE package/build/three.module.js package/build/three.core.js \
    package/examples/jsm/controls/OrbitControls.js \
 && rm /tmp/three.tgz
COPY *.py /viewer/
COPY web/ /viewer/web/
ENV PYTHONUNBUFFERED=1
CMD ["python3", "/viewer/server.py", "8090"]
