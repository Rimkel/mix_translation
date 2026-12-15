"""Session publication tests use a private workspace profile, never the installed IME."""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from integration.native_session import _claim, _session_page, native_session, native_status


ROOT = Path(__file__).resolve().parents[2]
EMBEDDED = ROOT / "interaction/.ime-runtime/python/python3/python.exe"


def _read_marker():
    # Load the same source pair the IME package copies beside one another.
    import importlib.util
    for name, relative in (("protocol", "src/desktop_interaction/protocol.py"),
                           ("ime_draft", "src/desktop_interaction/ime_draft.py"),
                           ("java_preview", "ime/pime/java_preview.py")):
        spec = importlib.util.spec_from_file_location(f"_isolated_mix.{name}", ROOT / "interaction" / relative)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return module.binding()


class NativeSessionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parents[1] / ".test-tmp" / uuid4().hex
        self.folder = self.root / "MixTranslationIME"
        self.path = self.folder / "java-session.json"
        profile = patch.dict(os.environ, {"LOCALAPPDATA": str(self.root), "DEEPSEEK_API_KEY": "not-a-key"})
        profile.start()
        self.addCleanup(profile.stop)
        self.instance = str(uuid4())
        self.service = SimpleNamespace(url="http://127.0.0.1:17456",
                                       ready={"instance_id": self.instance, "token": "secret", "pid": 999})

    def tearDown(self):
        if self.folder.exists():
            for item in self.folder.iterdir():
                item.unlink()
            self.folder.rmdir()
        if self.root.exists():
            self.root.rmdir()

    def bind(self, **kwargs):
        return native_session(self.service, "本地-001", "zh-CN", "deepseek", **kwargs)

    def read(self, profile=None, python=sys.executable):
        program = """
import json, sys
sys.path.insert(0, sys.argv[1])
from integration.tests.test_native_session import _read_marker
value = _read_marker()
print(json.dumps(value._asdict() if value else None))
"""
        out = subprocess.check_output([str(python), "-B", "-X", "utf8", "-c", program, str(ROOT)],
                                      cwd=ROOT, timeout=10,
                                      env=dict(os.environ, LOCALAPPDATA=str(profile or self.folder)))
        return json.loads(out)

    @unittest.skipUnless(os.name == "nt", "Windows logon-session mappings")
    def test_readers_share_binding_without_visibility_of_publishers_json(self):
        with self.bind(enabled=True):
            self.path.unlink()  # MSIX can put this file in its private LocalCache.
            expected = dict(port=17456, instance_id=self.instance, session_id="本地-001",
                            native_language="zh-CN", model="deepseek")
            self.assertEqual(self.read(), expected)
            self.assertEqual(self.read(self.folder.parent / "mixtranslationime"), expected)
            self.assertIsNone(self.read(self.root / "unrelated"))
            if EMBEDDED.is_file():
                self.assertEqual(self.read(python=EMBEDDED), expected)
        self.assertIsNone(self.read())

    @unittest.skipUnless(os.name == "nt", "Windows logon-session mappings")
    def test_legacy_reader_requires_live_lease_and_invalid_page_never_falls_back(self):
        with self.bind(enabled=True):
            marker = self.path.read_bytes()
        self.path.write_bytes(marker)
        self.assertIsNone(self.read())  # Crash left a valid JSON record without a launcher.
        with (self.folder / "java-session.lock").open("a+b") as lease:
            _claim(lease)
            self.assertEqual(self.read()["instance_id"], self.instance)
            with _session_page(self.folder) as page:
                self.assertIsNone(self.read())
                page.buf[:2] = b"{}"
                self.assertIsNone(self.read())
        self.assertIsNone(self.read())

    @unittest.skipUnless(os.name == "nt", "Windows native IME handshake")
    def test_probe_is_bounded_strips_credentials_and_validates_every_identity_field(self):
        from hashlib import sha256
        fields = [17456, self.instance, "本地-001", "zh-CN", "deepseek"]

        def digest(values):
            data = json.dumps(values, separators=(",", ":")).encode("ascii")
            return sha256(data).hexdigest().encode("ascii") + b"\r\n"

        def status():
            return native_status(self.service, "本地-001", "zh-CN", "deepseek")

        with patch("integration.native_session.subprocess.run") as run:
            run.return_value.stdout = digest(fields)
            self.assertEqual(status(), "ready")
            self.assertNotIn("DEEPSEEK_API_KEY", run.call_args.kwargs["env"])
            self.assertLessEqual(run.call_args.kwargs["timeout"], 10)
            self.assertNotIn("本地-001", run.call_args.args[0])
            for i, replacement in enumerate((10555, str(uuid4()), "other", "ja", "mock")):
                with self.subTest(index=i):
                    run.return_value.stdout = digest(fields[:i] + [replacement] + fields[i + 1:])
                    self.assertEqual(status(), "unavailable")
            run.return_value.stdout = b"outdated\n"
            self.assertEqual(status(), "outdated")
            for error in (OSError("missing"), subprocess.TimeoutExpired("probe", 8),
                          subprocess.CalledProcessError(1, ["probe"])):
                run.side_effect = error
                self.assertEqual(status(), "unavailable")

    def test_disabled_does_not_require_a_service_or_touch_profile(self):
        with native_session(None, None, None, None) as published:
            self.assertIsNone(published)
        self.assertFalse(self.root.exists())

    def test_publishes_only_five_fields_and_revokes_even_on_exception(self):
        with self.assertRaisesRegex(ValueError, "launcher error"):
            with self.bind(enabled=True) as published:
                self.assertEqual(published, self.path)
                self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {
                    "url": self.service.url, "instance_id": self.instance,
                    "session_id": "本地-001", "native_language": "zh-CN", "model": "deepseek"})
                raise ValueError("launcher error")
        self.assertFalse(self.path.exists())
        self.assertFalse(list(self.folder.glob("*.tmp")))

    def test_preserves_new_binding_and_allows_external_removal(self):
        self.service = SimpleNamespace(url=self.service.url, instance_id=str(uuid4()))
        replacement = b'{"instance_id":"other"}'
        with self.bind(enabled=True):
            self.assertEqual(json.loads(self.path.read_bytes())["instance_id"], self.service.instance_id)
            self.path.write_bytes(replacement)
        self.assertEqual(self.path.read_bytes(), replacement)
        with self.bind(enabled=True):
            self.path.unlink()

    def test_rejects_reentrant_publisher_and_releases_after_exit(self):
        with self.bind(enabled=True):
            before = self.path.read_bytes()
            with self.assertRaisesRegex(RuntimeError, "already owns"):
                with native_session(self.service, "other", "en", "mock", enabled=True):
                    self.fail("second publisher should not start")
            self.assertEqual(self.path.read_bytes(), before)
        with self.bind(enabled=True):
            self.assertTrue(self.path.is_file())

    def test_competing_process_cannot_steal_binding_and_crash_file_is_replaceable(self):
        program = """
import os
from types import SimpleNamespace
from integration.native_session import native_session
from uuid import uuid4
service = SimpleNamespace(url="http://127.0.0.1:12001", instance_id=str(uuid4()))
try:
    with native_session(service, "child", "en", "mock", enabled=True):
        os._exit(23)
except RuntimeError as exc:
    if "already owns" not in str(exc):
        raise
    os._exit(24)
"""
        def child():
            result = subprocess.run([sys.executable, "-c", program], cwd=Path(__file__).resolve().parents[2],
                                    capture_output=True, timeout=10)
            self.assertIn(result.returncode, (23, 24), result.stderr)
            return result.returncode

        with self.bind(enabled=True):
            before = self.path.read_bytes()
            self.assertEqual(child(), 24)
            self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(child(), 23)
        self.assertEqual(json.loads(self.path.read_bytes())["session_id"], "child")
        with self.bind(enabled=True):
            self.assertEqual(json.loads(self.path.read_bytes())["instance_id"], self.instance)
        self.assertFalse(self.path.exists())

    def test_atomic_publish_failure_leaves_previous_record_and_no_partial_files(self):
        self.folder.mkdir(parents=True)
        self.path.write_bytes(b"previous")
        with patch("integration.native_session.os.replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError), self.bind(enabled=True):
                self.fail("replacement failed")
        self.assertEqual(self.path.read_bytes(), b"previous")
        self.assertFalse(list(self.folder.glob("*.tmp")))
        with self.bind(enabled=True):
            self.assertNotEqual(self.path.read_bytes(), b"previous")

    def test_bad_endpoint_and_invalid_identity_fail_before_creating_files(self):
        for url in ("https://example.invalid:8080", "http://127.0.0.1:0",
                    "http://127.0.0.1:65536", "http://127.0.0.1:8765/events",
                    "http://127.0.0.1:8765@evil.invalid", "http://127.0.0.1:8765?token=x"):
            with self.subTest(url=url):
                self.service.url = url
                with self.assertRaises(ValueError), self.bind(enabled=True):
                    self.fail("unexpected URL accepted")
        self.service.url = "http://127.0.0.1:8765"
        self.service.ready["instance_id"] = "  "
        with self.assertRaises(ValueError), self.bind(enabled=True):
            self.fail("empty identity accepted")
        self.assertFalse(self.root.exists())

    def test_rejects_bindings_the_native_reader_cannot_use(self):
        for session, language in (("a\n", "en"), ("a"*257, "en"), ("s", "und"), ("s", "en_US"),
                                  ("s", "en" + "-12345678"*512)):
            with self.subTest(language=language, session=session):
                with self.assertRaises(ValueError), native_session(
                        self.service, session, language, "mock", enabled=True):
                    self.fail("invalid binding published")
        self.assertFalse(self.root.exists())
