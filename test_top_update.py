"""Exercise the top-image scripts against a local HTTP server and Git remote."""

import functools
import hashlib
import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

from PIL import Image


ROOT = Path(__file__).resolve().parent
PWSH = shutil.which("pwsh")


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        redirect = getattr(self.server, "redirects", {}).get(self.path)
        if redirect:
            self.send_response(302)
            self.send_header("Location", redirect)
            self.end_headers()
        else:
            super().do_GET()


@unittest.skipUnless(PWSH and shutil.which("ffmpeg"), "Requires PowerShell and FFmpeg")
class TopUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="top update ")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.repo = self.directory / "repo"
        self.top = self.repo / "top"
        self.top.mkdir(parents=True)
        for script in (ROOT / "top").glob("*.ps1"):
            shutil.copyfile(script, self.top / script.name)
        (self.top / "feed.atom").write_text(
            '<feed xmlns="http://www.w3.org/2005/Atom">\n<!--insertEntry-->\n</feed>\n'
        )
        self.site = self.directory / "site"
        self.site.mkdir()
        self.set_image("current.jpg", "red")
        handler = functools.partial(QuietHandler, directory=str(self.site))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.run_script("download.ps1", "-url", self.url)
        self.remote = self.directory / "remote.git"
        self.git("init", "--bare", str(self.remote))
        self.git("init", "-b", "main")
        self.git("add", ".")
        self.git("commit", "-m", "Initial top image")
        self.git("remote", "add", "origin", str(self.remote))
        self.git("push", "-u", "origin", "main")
        self.initial_head = self.git("rev-parse", "HEAD").stdout.strip()

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def run_command(self, args, *, check=True, env=None):
        test_env = os.environ.copy()
        for role in ("AUTHOR", "COMMITTER"):
            test_env[f"GIT_{role}_NAME"] = "Top image tests"
            test_env[f"GIT_{role}_EMAIL"] = "tests@example.invalid"
        test_env.update(env or {})
        result = subprocess.run(
            args,
            cwd=self.repo,
            env=test_env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def git(self, *args, **kwargs):
        return self.run_command(["git", *args], **kwargs)

    def run_script(self, name, *args, **kwargs):
        return self.run_command(
            [PWSH, "-NoLogo", "-NoProfile", "-File", str(self.top / name), *args],
            **kwargs,
        )

    def set_image(self, source, color=None):
        image_path = self.site / source.lstrip("/")
        image_path.parent.mkdir(parents=True, exist_ok=True)
        if color:
            Image.new("RGB", (64, 48), color).save(image_path, "JPEG")
        (self.site / "toppage.html").write_text(f'<html><img src="{source}"></html>')
        return image_path.read_bytes()

    def snapshot(self):
        return {
            str(path.relative_to(self.top)): path.read_bytes()
            for path in self.top.rglob("*")
            if path.is_file() and path.suffix != ".ps1"
        }

    def assert_published(self, filename, expected):
        self.assertEqual((self.top / "top.jpg").read_bytes(), expected)
        self.assertEqual((self.top / "archives" / filename).read_bytes(), expected)
        self.assertIn(
            filename, json.loads((self.top / "archives.json").read_text())["files"]
        )
        self.assertEqual((self.top / "feed.atom").read_text().count("<entry>"), 1)
        self.assertEqual(self.git("status", "--porcelain").stdout, "")
        self.assertEqual(self.git("rev-list", "--count", "HEAD").stdout.strip(), "2")
        self.assertEqual(
            self.git("rev-parse", "HEAD").stdout,
            self.git("--git-dir", str(self.remote), "rev-parse", "main").stdout,
        )

    def test_new_relative_image_updates_and_publishes_all_files(self):
        expected = self.set_image("nested/new.jpg", "blue")
        self.run_script("download.ps1", "-url", self.url)
        self.run_script("commit.ps1")
        self.assert_published("new.jpg", expected)
        self.assertTrue((self.top / "archives/current.jpg").exists())

    def test_same_filename_with_changed_content_is_detected(self):
        old = (self.top / "archives/current.jpg").read_bytes()
        expected = self.set_image("nested/current.jpg", "blue")
        self.run_script("download.ps1", "-url", self.url)
        self.run_script("commit.ps1")
        archive = f"current-{hashlib.sha256(expected).hexdigest()}.jpg"
        self.assert_published(archive, expected)
        self.assertEqual((self.top / "archives/current.jpg").read_bytes(), old)
        self.run_script("download.ps1", "-url", self.url)
        self.run_script("commit.ps1")
        self.assert_published(archive, expected)

    def test_identical_image_is_unchanged_and_skips_conversion(self):
        before = self.snapshot()
        self.run_script("download.ps1", "-url", self.url, env=self.failing_ffmpeg())
        self.run_script("commit.ps1")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(
            self.git("rev-parse", "HEAD").stdout.strip(), self.initial_head
        )

    def test_new_absolute_source_with_identical_bytes_adds_archive(self):
        expected = (self.site / "current.jpg").read_bytes()
        (self.site / "alias.jpg").write_bytes(expected)
        (self.site / "toppage.html").write_text(f'<img src="{self.url}/alias.jpg">')
        self.run_script("download.ps1", "-url", self.url)
        self.run_script("commit.ps1")
        self.assert_published("alias.jpg", expected)

    def test_missing_webp_is_regenerated(self):
        (self.top / "top.webp").unlink()
        self.run_script("download.ps1", "-url", self.url)
        with Image.open(self.top / "top.webp") as image:
            self.assertEqual(image.size, (64, 48))

    def assert_download_failure(self, **kwargs):
        before = self.snapshot()
        result = self.run_script(
            "download.ps1", "-url", self.url, check=False, **kwargs
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(list(self.top.glob(".download-*")), [])

    def test_page_failure_preserves_existing_files(self):
        (self.site / "toppage.html").unlink()
        self.assert_download_failure()

    def test_missing_image_source_fails(self):
        (self.site / "toppage.html").write_text("<html></html>")
        self.assert_download_failure()

    def test_image_download_failure_preserves_existing_files(self):
        (self.site / "current.jpg").unlink()
        self.assert_download_failure()

    def test_foreign_origins_and_non_http_images_are_rejected(self):
        for source in (
            f"http://localhost:{self.server.server_port}/current.jpg",
            "http://127.0.0.1:1/current.jpg",
            self.url.replace("http:", "https:") + "/current.jpg",
            (self.site / "current.jpg").as_uri(),
        ):
            with self.subTest(source=source):
                (self.site / "toppage.html").write_text(f'<img src="{source}">')
                self.assert_download_failure()

    def test_page_and_image_redirects_are_rejected(self):
        for path in ("/toppage.html", "/current.jpg"):
            with self.subTest(path=path):
                self.server.redirects = {
                    path: f"http://localhost:{self.server.server_port}/current.jpg"
                }
                self.assert_download_failure()

    def test_invalid_image_preserves_existing_files(self):
        (self.site / "current.jpg").write_text("<html>upstream error page</html>")
        self.assert_download_failure()

    def failing_ffmpeg(self):
        bin_dir = self.directory / "bin"
        bin_dir.mkdir(exist_ok=True)
        ffmpeg = bin_dir / "ffmpeg"
        ffmpeg.write_text("#!/bin/sh\nexit 42\n")
        ffmpeg.chmod(0o755)
        return {"PATH": str(bin_dir) + os.pathsep + os.environ["PATH"]}

    def test_ffmpeg_failure_preserves_existing_files(self):
        self.set_image("current.jpg", "blue")
        self.assert_download_failure(env=self.failing_ffmpeg())

    def test_staging_failure_is_reported(self):
        (self.repo / ".git/index.lock").touch()
        result = self.run_script("commit.ps1", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Failed to stage", result.stderr)

    def test_commit_failure_is_reported(self):
        expected = self.set_image("new.jpg", "blue")
        self.run_script("download.ps1", "-url", self.url)
        hook = self.repo / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        result = self.run_script("commit.ps1", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Failed to commit", result.stderr)
        self.assertEqual(
            self.git("rev-parse", "HEAD").stdout.strip(), self.initial_head
        )
        hook.unlink()
        self.run_script("commit.ps1")
        self.assert_published("new.jpg", expected)

    def test_push_failure_is_reported(self):
        expected = self.set_image("new.jpg", "blue")
        self.run_script("download.ps1", "-url", self.url)
        self.git("remote", "set-url", "origin", str(self.directory / "missing.git"))
        result = self.run_script("commit.ps1", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Failed to push", result.stderr)
        self.git("remote", "set-url", "origin", str(self.remote))
        self.run_script("commit.ps1")
        self.assert_published("new.jpg", expected)

    def test_missing_feed_marker_fails_before_commit(self):
        self.set_image("current.jpg", "blue")
        self.run_script("download.ps1", "-url", self.url)
        (self.top / "feed.atom").write_text("<feed></feed>")
        result = self.run_script("commit.ps1", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing insertion marker", result.stderr)
        self.assertEqual(
            self.git("rev-parse", "HEAD").stdout.strip(), self.initial_head
        )


if __name__ == "__main__":
    unittest.main()
