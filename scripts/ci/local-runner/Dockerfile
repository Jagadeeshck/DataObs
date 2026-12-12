# Local CI runner image for scripts/ci/local_ci.py.
#
# Mirrors the GitHub-hosted ubuntu runner closely enough that .github/workflows/ci.yml
# steps behave the same locally: Ubuntu 24.04, bash, GNU coreutils (timeout), psql,
# Docker CLI + compose/buildx (talking to the host daemon through the mounted socket),
# Python 3.11-3.14, Node 24.15.0 (default) and 22 + pnpm 10.28.1 (other pnpm versions are installed
# per job by local_ci.py), Helm, Terraform, Trivy, actionlint, kind + kubectl (helm/kind-action) and
# syft (anchore/sbom-action).
#
# ripgrep is deliberately NOT installed: hosted ubuntu-latest does not ship it, and
# steps that silently depended on it passed or failed for the wrong reason.
FROM ubuntu:24.04

ARG NODE_VERSION=24.15.0
# Console workflows request node-version 22; hosted setup-node resolves the latest 22.x.
ARG NODE22_VERSION=22.23.5
ARG PNPM_VERSION=10.28.1
ARG HELM_VERSION=v3.19.0
ARG TERRAFORM_VERSION=1.13.4
# Same default as aquasecurity/trivy-action@0.35.0 (the version ci.yml uses).
ARG TRIVY_VERSION=0.69.3
ARG ACTIONLINT_VERSION=1.7.8
# kind matches beta-deployment-packaging.yml (helm/kind-action version); kubectl matches the
# kindest/node image prepare_gate0_kind.sh creates.
ARG KIND_VERSION=v0.27.0
ARG KUBECTL_VERSION=v1.30.13
ARG SYFT_VERSION=1.20.0
# Used only by the explicit local platform mode (throwaway key pair, local registry; never keyless).
ARG COSIGN_VERSION=v2.5.3
ARG UV_VERSION=0.9.5

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_PYTHON_INSTALL_DIR=/opt/python

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bash ca-certificates curl git gnupg jq unzip xz-utils make gcc g++ libc6-dev \
        postgresql-client openssl sudo tzdata shellcheck \
    && install -m 0755 -d /etc/apt/keyrings \
    && curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu noble stable" \
        > /etc/apt/sources.list.d/docker.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends docker-ce-cli docker-compose-plugin docker-buildx-plugin \
    && rm -rf /var/lib/apt/lists/*

# Python 3.11-3.14 (actions/setup-python versions used across the workflows), managed by uv.
RUN curl -fsSL "https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/uv-x86_64-unknown-linux-gnu.tar.gz" \
        | tar -xz -C /usr/local/bin --strip-components=1 \
    && uv python install 3.11 3.12 3.13 3.14 \
    && ln -sf "$(uv python find 3.11)" /usr/local/bin/python3.11 \
    && ln -sf "$(uv python find 3.12)" /usr/local/bin/python3.12 \
    && ln -sf "$(uv python find 3.13)" /usr/local/bin/python3.13 \
    && ln -sf "$(uv python find 3.14)" /usr/local/bin/python3.14

# Hosted ubuntu-24.04 has a default `python`/`pip` (3.12) on PATH even in jobs without
# actions/setup-python; a venv from the real interpreter path provides the same.
RUN "$(readlink -f "$(uv python find 3.12)")" -m venv /opt/hostedtoolcache/Python/default \
    && /opt/hostedtoolcache/Python/default/bin/python --version
ENV PATH=/opt/hostedtoolcache/Python/default/bin:$PATH

# Node + pnpm (actions/setup-node + pnpm/action-setup versions used by ci.yml).
RUN curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz" \
        | tar -xJ -C /usr/local --strip-components=1 \
    && npm install -g "pnpm@${PNPM_VERSION}" \
    && node --version && pnpm --version
# Node 22 in a toolcache directory; local_ci.py puts it first on PATH for setup-node 22.
RUN mkdir -p /opt/hostedtoolcache/node/22 \
    && curl -fsSL "https://nodejs.org/dist/v${NODE22_VERSION}/node-v${NODE22_VERSION}-linux-x64.tar.xz" \
        | tar -xJ -C /opt/hostedtoolcache/node/22 --strip-components=1 \
    && /opt/hostedtoolcache/node/22/bin/node --version

RUN curl -fsSL "https://get.helm.sh/helm-${HELM_VERSION}-linux-amd64.tar.gz" \
        | tar -xz -C /usr/local/bin --strip-components=1 linux-amd64/helm \
    && curl -fsSL -o /tmp/tf.zip "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_amd64.zip" \
    && unzip -q /tmp/tf.zip -d /usr/local/bin terraform && rm /tmp/tf.zip \
    && curl -fsSL "https://github.com/aquasecurity/trivy/releases/download/v${TRIVY_VERSION}/trivy_${TRIVY_VERSION}_Linux-64bit.tar.gz" \
        | tar -xz -C /usr/local/bin trivy \
    && curl -fsSL "https://github.com/rhysd/actionlint/releases/download/v${ACTIONLINT_VERSION}/actionlint_${ACTIONLINT_VERSION}_linux_amd64.tar.gz" \
        | tar -xz -C /usr/local/bin actionlint \
    && curl -fsSL -o /usr/local/bin/kind "https://github.com/kubernetes-sigs/kind/releases/download/${KIND_VERSION}/kind-linux-amd64" \
    && curl -fsSL -o /usr/local/bin/kubectl "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl" \
    && chmod +x /usr/local/bin/kind /usr/local/bin/kubectl \
    && curl -fsSL "https://github.com/anchore/syft/releases/download/v${SYFT_VERSION}/syft_${SYFT_VERSION}_linux_amd64.tar.gz" \
        | tar -xz -C /usr/local/bin syft \
    && helm version --short && terraform version && trivy --version | head -1 && actionlint --version | head -1 \
    && curl -fsSL -o /usr/local/bin/cosign.real "https://github.com/sigstore/cosign/releases/download/${COSIGN_VERSION}/cosign-linux-amd64" \
    && chmod +x /usr/local/bin/cosign.real \
    && kind version && kubectl version --client && syft version | head -3 && cosign.real version | head -8

# Hosted runners do not have ripgrep; fail loudly if a base-image change adds it.
RUN ! command -v rg

WORKDIR /workspace
