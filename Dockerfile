FROM rust:1-bookworm

LABEL local.repo="non7top/MegaBasterd-CLI-packages" \
      local.purpose="MegaBasterd-CLI Linux build and verification container" \
      local.lifecycle="disposable"

ENV CARGO_HOME=/cargo \
    CARGO_TARGET_DIR=/cargo-target \
    HOME=/tmp

RUN rm -rf /var/lib/apt/lists/* \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        binutils \
        build-essential \
        cmake \
        git \
        pkg-config \
        python3 \
        shellcheck \
        zip \
    && rm -rf /var/lib/apt/lists/*

RUN CARGO_HOME=/usr/local/cargo rustup toolchain install 1.99.1 --profile minimal --component rustfmt --component clippy --no-self-update \
    && CARGO_HOME=/usr/local/cargo rustup default 1.99.1

RUN mkdir -p /cargo /cargo-target /app && chmod 1777 /cargo /cargo-target /app

WORKDIR /app
