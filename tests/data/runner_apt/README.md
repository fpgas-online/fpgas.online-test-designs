# Files from a GitHub-hosted runner (issue #479)

Captured from GitHub's `ubuntu-latest` runner, image `ubuntu26` version `20261214.36.1` (Ubuntu 26.04.1 LTS), on
2026-12-25 (UTC):

- `ubuntu.sources`, `microsoft-prod.list` and `apt-mirrors.txt`: the image's `/etc/apt/sources.list.d/ubuntu.sources`,
  `/etc/apt/sources.list.d/microsoft-prod.list` and `/etc/apt/apt-mirrors.txt`, printed by a one-run probe workflow
  (run 51849713395, job 160299422599; a throwaway branch, since deleted).
- `indextargets.txt`: `apt-get indextargets --format '$(SITE) $(RELEASE) $(TARGET_OF) $(IDENTIFIER)' | sort -u` in
  the same run.
- `apt-get-update-microsoft-unreachable.txt`: the output of `sudo apt-get update` in the "NeTV2 A7-35T (DDR3)" job of
  PR #478 (run 51838104341, job 160262293016, same image), which failed with exit status 100 because the image's
  Microsoft source was unreachable. The archive's lines in it are real.

Timestamps (the log's first 29 columns) are removed; nothing else is changed.
