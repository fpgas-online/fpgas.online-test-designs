#!/bin/sh
# `apt-get update` for a job on GitHub's own runner image. The image has packages.microsoft.com among its sources; no
# job here installs anything from it, and when it refuses the runner the whole update fails (#400).
set -e
grep -rl packages.microsoft.com "${APT_SOURCES:-/etc/apt/sources.list.d}" | xargs -r sudo rm -v
sudo apt-get update
