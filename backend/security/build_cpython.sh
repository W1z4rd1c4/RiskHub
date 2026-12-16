#!/bin/sh
# Build the pinned 3.13 release with the security changes listed in README.md.
set -eu

tar -xJf /tmp/cpython.tar.xz --strip-components=1
# Only these production files changed in the seven reviewed 3.13 backports.
# Keep the release's version, build configuration and unrelated modules intact.
root=cpython-c710551691189c331c5e0f58b88195fcfb7f82ee
tar -xzf /tmp/backports.tar.gz --strip-components=1 \
    "$root/Lib/http/client.py" "$root/Lib/http/cookies.py" "$root/Lib/http/cookiejar.py" \
    "$root/Lib/imaplib.py" "$root/Lib/gzip.py" "$root/Lib/zipfile/__init__.py" \
    "$root/Lib/tarfile.py" "$root/Lib/runpy.py" "$root/Modules/main.c" \
    "$root/Modules/socketmodule.c" "$root/Python/sysmodule.c"
# The POP3 and TLS changes are still on CPython main.
patch -p1 --batch --fuzz=0 < /tmp/cpython.patch

# Build without SQLite even when another build dependency brings in its headers.
printf '*disabled*\n_sqlite3\n' > Modules/Setup.local
# Match the official musl build's 1 MiB thread stack and amd64 frame pointers.
./configure --enable-shared --enable-option-checking=fatal --without-ensurepip \
    --disable-test-modules --with-system-expat \
    CFLAGS="-O3 -DTHREAD_STACK_SIZE=0x100000 -fno-omit-frame-pointer -mno-omit-leaf-frame-pointer" \
    LDFLAGS="-Wl,--strip-all"
make -s -j"$(nproc)"
make -s install DESTDIR=/output
cd /output/usr/local
rm -rf lib/python3.13/ensurepip lib/python3.13/sqlite3
find . -depth \( -name __pycache__ -o -name 'libpython*.a' \) -exec rm -rf '{}' +
ln -s python3 bin/python
