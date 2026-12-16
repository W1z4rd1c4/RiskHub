"""Network-free regressions for the nine CPython fixes in the production images."""

import gzip
import imaplib
import io
import json
import ntpath
import os
import poplib
import socket
import ssl
import sys
import tarfile
import unittest
import zipfile
from contextlib import redirect_stdout
from email.message import Message
from http import client, cookiejar, cookies
from unittest.mock import MagicMock, Mock, patch
from urllib.request import Request


class CPythonSecurity(unittest.TestCase):
    def test_2025_15367_pop3_command_characters(self):
        mailbox = object.__new__(poplib.POP3)
        mailbox._debugging = 0
        mailbox._putline = Mock()
        mailbox._putcmd("NOOP")
        for char in ("\r", "\n", "\x00", "\x7f"):
            with self.assertRaises(ValueError):
                mailbox._putcmd("NOOP" + char)
        mailbox._putline.assert_called_once_with(b"NOOP")

    def test_2026_103995_http_framing(self):
        for size in (b"+1", b"-1", b"0x1", b"1_0", b"1"):
            stream = Mock()
            stream.makefile.return_value = io.BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: " + size + b"\r\n\r\n")
            response = client.HTTPResponse(stream)
            response.begin()
            self.assertEqual(response.length, 1 if size == b"1" else None)
            response.fp = io.BytesIO(size + b"\r\n")
            if size == b"1":
                self.assertEqual(response._read_next_chunk_size(), 1)
            else:
                with self.assertRaises(ValueError):
                    response._read_next_chunk_size()

    def test_2026_107784_tar_drive_relative_paths(self):
        # Exercise the Windows drive check on Linux.
        link = tarfile.TarInfo("link")
        link.type = tarfile.SYMTYPE
        link.linkname = "C:target"
        with patch.object(os.path, "splitdrive", ntpath.splitdrive):
            for check in (tarfile.data_filter, tarfile.tar_filter):
                self.assertEqual(check(tarfile.TarInfo("file"), ".").name, "file")
                with self.assertRaises(tarfile.AbsolutePathError):
                    check(tarfile.TarInfo("C:file"), ".")
            with self.assertRaises(tarfile.AbsoluteLinkError):
                tarfile.data_filter(link, ".")

    def test_2026_115559_imap_starttls_discards_plaintext(self):
        # Python 3.13 caches untagged responses.
        mailbox = Mock(_tls_established=False, capabilities=("STARTTLS",))
        mailbox._simple_command.return_value = ("OK", [])
        mailbox.untagged_responses = {"EXISTS": [b"1"]}
        imaplib.IMAP4.starttls(mailbox, ssl_context=Mock())
        self.assertTrue(mailbox._tls_established)
        self.assertEqual(mailbox.untagged_responses, {})

    def test_2026_115791_archive_cli_search_path(self):
        # Each entry point removes all copies of the launch path.
        self.assertTrue(hasattr(sys, "_path0"))
        for archive in (tarfile, zipfile, gzip):
            launch = "/riskhub-test-launch"
            with (
                patch.object(sys, "_path0", launch),
                patch.object(sys, "path", [launch, *sys.path, launch]),
                patch.object(sys, "argv", [archive.__name__, "--help"]),
                redirect_stdout(io.StringIO()),
            ):
                with self.assertRaises(SystemExit) as result:
                    archive.main()
                self.assertEqual(result.exception.code, 0)
                self.assertNotIn(launch, sys.path)
                self.assertIn(sys._stdlib_dir, sys.path)

    def test_2026_116566_getaddrinfo_accepts_only_complete_values(self):
        # Restrict resolution to numeric values.
        flags = socket.AI_NUMERICHOST | socket.AI_NUMERICSERV
        self.assertTrue(socket.getaddrinfo("127.0.0.1", "443", flags=flags))
        for host, port in (
            ("127.0.0.1\0", "443"),
            (b"127.0.0.1\0", 443),
            ("127.0.0.1", "443\0"),
            ("127.0.0.1", b"443\0"),
        ):
            with self.assertRaises(ValueError):
                socket.getaddrinfo(host, port, flags=flags)

    def test_2026_124249_expired_cookie_origin(self):
        jar = cookiejar.CookieJar()

        def apply(host, lifetime):
            headers = Message()
            headers["Set-Cookie"] = f"example=1; Domain=owner.invalid; Path=/; Max-Age={lifetime}"
            response = Mock()
            response.info.return_value = headers
            jar.extract_cookies(response, Request("https://" + host))

        apply("owner.invalid", 3600)
        self.assertEqual(len(jar), 1)
        apply("other.invalid", 0)
        self.assertEqual(len(jar), 1)
        apply("owner.invalid", 0)
        self.assertEqual(len(jar), 0)

    def test_2026_16052_cookie_attributes(self):
        morsel = cookies.Morsel()
        morsel["path"] = "/"
        with self.assertRaises(cookies.CookieError):
            morsel["domain"] = "example.invalid; extra"
        with self.assertRaises(cookies.CookieError):
            morsel.update({"path": "/; extra"})
        self.assertEqual(morsel["path"], "/")

    def test_2026_19552_certificate_identity(self):
        # Inspect the real SSL context before any network I/O.
        address = ("example.invalid", 443)
        roots = ssl.get_default_verify_paths().cafile
        self.assertIsNotNone(roots)
        with (
            patch.object(ssl, "create_connection", return_value=MagicMock()),
            patch.object(ssl.SSLContext, "wrap_socket", autospec=True, side_effect=ssl.SSLError) as wrap,
        ):
            with self.assertRaises(ssl.SSLError):
                ssl.get_server_certificate(address, ca_certs=roots)
            context = wrap.call_args.args[0]
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(context.check_hostname)
            self.assertEqual(wrap.call_args.kwargs["server_hostname"], address[0])


if __name__ == "__main__":
    if sys.version_info[:3] != (3, 13, 18):
        raise RuntimeError("Review backports before changing the CPython release")
    names = unittest.defaultTestLoader.getTestCaseNames(CPythonSecurity)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(CPythonSecurity(name) for name in names))
    if not result.wasSuccessful() or result.skipped or result.testsRun != len(names):
        raise SystemExit(1)
    print(json.dumps(sorted("CVE-" + "-".join(name.split("_")[1:3]) for name in names)))
