#!/bin/sh
# Builds skeuse-manager.tar.gz (+ .sha256) for a GitHub release; the in-app updater downloads these.
cd "$(dirname "$0")" && git ls-files > /tmp/skeuse-manager-files.txt && COPYFILE_DISABLE=1 tar -czf skeuse-manager.tar.gz -T /tmp/skeuse-manager-files.txt \
  && shasum -a 256 skeuse-manager.tar.gz > skeuse-manager.tar.gz.sha256 && cat skeuse-manager.tar.gz.sha256
