ARG BASE_IMAGE
FROM ${BASE_IMAGE}

ARG LEGION_GUEST_CONFIG_DIR
USER root
WORKDIR /
SHELL ["/usr/bin/env", "-i", "HOME=/root", "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "/bin/sh", "-ec"]
RUN rm -rf /opt/legion /work /usr/local/bin/uv /usr/local/bin/python3 \
    && mkdir -p /opt/legion /work/runs \
    && chown 0:0 /opt/legion /work /work/runs \
    && chmod 0755 /opt/legion /work /work/runs \
    && test ! -e /home/member \
    && useradd --create-home --home-dir /home/member --shell /bin/sh --uid 1000 member

# Docker creates this empty directory as root before the member starts.
WORKDIR ${LEGION_GUEST_CONFIG_DIR}
WORKDIR /

COPY --from=ghcr.io/astral-sh/uv:0.12.2 /uv /usr/local/bin/uv
RUN export UV_PYTHON_INSTALL_DIR=/opt/legion/python; \
    uv python install 3.12 --no-bin; \
    uv venv --managed-python --python 3.12 /opt/legion/uv; \
    uv --no-cache pip install --python /opt/legion/uv/bin/python 'psutil>=7,<8' 'pydantic>=2.11,<3'; \
    ln -s "$(uv python find --managed-python 3.12)" /usr/local/bin/python3

COPY skills /opt/legion/plugin/skills
COPY hooks /opt/legion/plugin/hooks
COPY plugin.json /opt/legion/plugin/plugin.json
COPY tools.json /opt/legion/plugin/tools.json
COPY legion /opt/legion/plugin/src/legion
COPY guest.py check.sh /opt/legion/

HEALTHCHECK NONE
ENTRYPOINT []
CMD []
LABEL devcontainer.metadata='[{"remoteUser": "member"}]'
SHELL ["/bin/sh", "-c"]
USER member
WORKDIR /work
ENV HOME=/home/member PATH=/usr/local/bin:/usr/bin:/bin \
    UV_PYTHON_INSTALL_DIR=/opt/legion/python DISABLE_AUTOUPDATER=1 DISABLE_TELEMETRY=1
RUN ["/usr/bin/env", "-i", "HOME=/home/member", "PATH=/usr/local/bin:/usr/bin:/bin", "/bin/sh", "-e", "/opt/legion/check.sh", "verify-tool"]
