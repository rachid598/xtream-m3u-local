"""Vérifie la fermeture des fichiers du guide même si la source ne s'ouvre pas."""
import io
import os
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

from app.epg import EpgCache, EpgUnavailable


class GuideCleanupTests(unittest.TestCase):
    def test_errors_leave_no_open_temporary_file(self):
        for error, body in ((URLError("hors ligne"), b""), (None, b"PKbroken")):
            with self.subTest(body=body), tempfile.TemporaryDirectory() as root:
                cache = EpgCache(lambda: "http://127.0.0.1/guide", root)
                files = []
                real = tempfile.mkstemp

                def tracked(**kw):
                    fd, name = real(**kw)
                    files.append(fd)
                    return fd, name

                with patch("app.epg.tempfile.mkstemp", side_effect=tracked), \
                     patch("app.epg.urlopen", side_effect=error, return_value=io.BytesIO(body)):
                    with self.assertRaises(EpgUnavailable):
                        cache.ensure()
                self.assertEqual(len(files), 1 if error else 2)
                for fd in set(files):
                    with self.assertRaises(OSError):
                        os.fstat(fd)
                self.assertEqual(list(cache.directory.iterdir()), [])
