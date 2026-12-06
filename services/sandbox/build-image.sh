#!/usr/bin/env bash
# Build a small local stand-in for openclaw-sandbox:trixie-slim from host binaries,
# for networks where Docker Hub is unreachable (copied from POC 8, with the tools
# OpenClaw's sandbox file helper needs: mktemp, realpath, stat and friends). Use the real image when you can:
# `scripts/sandbox-image-build.sh` in the OpenClaw package.
set -euo pipefail
R=$(mktemp -d); mkdir -p $R/{bin,usr/bin,lib,lib64,tmp,var/tmp,etc,workspace,home/sandbox,root}
# Commands run as the home folder's owner, not root: /tmp must be writable by anyone.
chmod 1777 $R/tmp $R/var/tmp; chown 1000:1000 $R/home/sandbox
for b in sh bash ls cat echo env id pwd mkdir rm cp mv sleep head tail grep sed awk wc printenv printf true false test sort uniq uname date tr cut find xargs stat touch mktemp realpath readlink dirname basename chmod ln tee od base64 sha256sum md5sum dd du df tar gzip diff cmp mkfifo nproc timeout kill ps which; do
  p=$(command -v $b) || continue; cp -L "$p" $R/usr/bin/ 2>/dev/null || true
  for l in $(ldd "$p" 2>/dev/null | grep -o '/[^ ]*'); do mkdir -p $R$(dirname $l); cp -L $l $R$l 2>/dev/null || true; done
done
# OpenClaw provisions the sandbox with git.
if command -v git >/dev/null; then
  cp -L "$(command -v git)" $R/usr/bin/git
  for l in $(ldd "$(command -v git)" | grep -o '/[^ ]*'); do mkdir -p $R$(dirname $l); cp -L $l $R$l 2>/dev/null || true; done
  if [ -d /usr/lib/git-core ]; then mkdir -p $R/usr/lib; cp -a /usr/lib/git-core $R/usr/lib/; fi
fi
# OpenClaw's file tools need python3 inside the sandbox for safe in-place writes. Copy the
# host interpreter and its standard library (no site-packages) to the same paths.
if PY=$(command -v python3); then
  REAL=$(readlink -f "$PY"); STD=$(python3 -c 'import os; print(os.path.dirname(os.__file__))')
  mkdir -p "$R$(dirname "$REAL")" "$R$STD"; cp -L "$REAL" "$R$REAL"; ln -sf "$REAL" $R/usr/bin/python3; ln -sf "$REAL" $R/usr/bin/python
  for l in $(ldd "$REAL" 2>/dev/null | grep -o '/[^ ]*'); do mkdir -p $R$(dirname $l); cp -L $l $R$l 2>/dev/null || true; done
  tar -C "$STD" --exclude=site-packages --exclude=dist-packages --exclude=test --exclude=tests --exclude=__pycache__ \
      --exclude=idlelib --exclude=tkinter --exclude=ensurepip -cf - . | tar -C "$R$STD" -xf -
  for so in "$STD"/lib-dynload/*.so; do for l in $(ldd "$so" 2>/dev/null | grep -o '/[^ ]*'); do mkdir -p $R$(dirname $l); cp -L $l $R$l 2>/dev/null || true; done; done
fi
# The image has no loader cache, so libraries the host keeps in /usr/local/lib go where
# the loader looks by default.
mkdir -p $R/lib/x86_64-linux-gnu
for f in $R/usr/local/lib/*.so*; do [ -f "$f" ] && cp -n "$f" $R/lib/x86_64-linux-gnu/; done
cp $R/usr/bin/sh $R/bin/sh; cp $R/usr/bin/bash $R/bin/bash
printf 'root:x:0:0::/root:/bin/sh\nsandbox:x:1000:1000::/home/sandbox:/bin/sh\n' > $R/etc/passwd; echo "root:x:0:" > $R/etc/group
tar -C $R -c . | docker import - openclaw-sandbox:trixie-slim; rm -rf $R
