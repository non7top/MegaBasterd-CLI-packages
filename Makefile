export DOCKER_UID := $(shell id -u)
export DOCKER_GID := $(shell id -g)

UPSTREAM_URL := https://github.com/KiaroSama/MegaBasterd-CLI.git
UPSTREAM_TAG ?= v2.0.2
RELEASE_VERSION := $(shell python3 -I scripts/apply_patches.py version patches $(UPSTREAM_TAG))
PROVENANCE_REPO ?= non7top/MegaBasterd-CLI-packages
DEV := docker compose run --rm

.PHONY: test lint build-linux clean

lint:
	$(DEV) dev python3 -m py_compile scripts/apply_patches.py scripts/inject_provenance.py scripts/check_provenance.py scripts/package_release.py tests/test_scripts.py

test:
	$(DEV) dev python3 -I -m unittest discover -s tests

build-linux:
	rm -rf work out
	$(DEV) dev git clone --depth 1 --branch $(UPSTREAM_TAG) $(UPSTREAM_URL) work/upstream
	$(DEV) dev python3 -I scripts/apply_patches.py apply patches $(UPSTREAM_TAG) work/upstream
	$(DEV) dev python3 -I scripts/inject_provenance.py work/upstream
	$(DEV) -e PROVENANCE_REPO=$(PROVENANCE_REPO) -e CARGO_TARGET_DIR=/cargo-target dev bash -c 'cd work/upstream && env -u GITHUB_SHA cargo build --locked --release --bins -p megabasterd-cli'
	$(DEV) dev python3 -I scripts/check_provenance.py $(PROVENANCE_REPO) /cargo-target/release
	$(DEV) dev python3 -I scripts/package_release.py work/upstream $(RELEASE_VERSION) x86_64-unknown-linux-gnu out --bin-dir /cargo-target/release --source-zip

clean:
	rm -rf work out
