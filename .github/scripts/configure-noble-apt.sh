#!/usr/bin/env bash
# The hosted Ubuntu runners can have an empty regional mirror list. Use the
# official signed AMD64 Noble indexes for this job, including the fonts in universe.
set -euo pipefail

ubuntu_archive=https://archive.ubuntu.com/ubuntu
ubuntu_security=https://security.ubuntu.com/ubuntu
ubuntu_azure_mirror=https://azure.archive.ubuntu.com/ubuntu

# Callers handling package download failures can choose either signed mirror explicitly.
azure_indexes_available() {
  local suite
  for suite in noble noble-updates noble-security; do
    curl --fail --silent --head --location --max-time 8 \
      "$ubuntu_azure_mirror/dists/$suite/InRelease" >/dev/null || return 1
  done
}

mirror=${1:-auto}
if [[ $mirror == auto ]]; then
  mirror=archive
  if azure_indexes_available; then mirror=azure; fi
fi
case $mirror in
  azure)
    ubuntu_archive=$ubuntu_azure_mirror
    ubuntu_security=$ubuntu_azure_mirror
    ;;
  archive) ;;
  *) printf 'Unknown Ubuntu mirror: %s\n' "$1" >&2; exit 2 ;;
esac
printf 'Ubuntu package indexes: %s and %s\n' "$ubuntu_archive" "$ubuntu_security"

sudo tee /etc/apt/workbench-noble.sources >/dev/null <<SOURCES
Types: deb
URIs: $ubuntu_archive
Suites: noble noble-updates
Components: main restricted universe multiverse
Architectures: amd64
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg

Types: deb
URIs: $ubuntu_security
Suites: noble-security
Components: main restricted universe multiverse
Architectures: amd64
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
SOURCES
sudo mkdir -p /etc/apt/workbench-sourceparts
sudo tee /etc/apt/apt.conf.d/99workbench-sources >/dev/null <<'CONFIG'
Dir::Etc::sourcelist "/etc/apt/workbench-noble.sources";
Dir::Etc::sourceparts "/etc/apt/workbench-sourceparts";
Acquire::Retries "2";
Acquire::https::Timeout "20";
APT::Update::Error-Mode "any";
CONFIG
