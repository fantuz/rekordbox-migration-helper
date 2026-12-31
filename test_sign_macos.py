"""Exercise the protected step using synthetic inputs and a simulated macOS command line."""

import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shlex
import ssl
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "packaging"))
import sign_macos as signing


COMMIT = "a" * 40
SUBMISSION = "4ae7667c-29c4-4d30-815c-052d8ea403cf"
PEM = "-----BEGIN PRIVATE KEY-----\n" + base64.b64encode(b"0synthetic").decode() + "\n-----END PRIVATE KEY-----\n"
INPUTS = {
    "APPLE_SIGN_ID": "\u200e" + signing.IDENTITY.lower(),
    "APPLE_TEAM_ID": signing.TEAM,
    "APPLE_CERTIFICATE_P12": base64.b64encode(b"0fixture").decode(),
    "APPLE_CERTIFICATE_PASSWORD": "synthetic password",
    "APPLE_API_ISSUER": "12b5e7cb-224d-4600-9957-e391a5432922",
    "APPLE_API_KEY_ID": "EXAMPLE123",
    "APPLE_API_KEY_P8": PEM,
}


@unittest.skipUnless(
    sys.platform == "darwin"
    and os.getenv("GITHUB_ACTIONS") == "true"
    and os.getenv("WORKBENCH_TEST_NOTARY_IMPORT") == "1",
    "dedicated macOS CI step",
)
class NativeNotaryTests(unittest.TestCase):
    def test_xcode_imports_from_encrypted_volume_without_contacting_apple(self):
        # This is an independent, throwaway key with no Apple privileges.
        key = signing.run("/usr/bin/openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:prime256v1")
        original = shlex.split(signing.run(signing.SECURITY, "list-keychains", "-d", "user"))
        with tempfile.TemporaryDirectory() as folder:
            chain = Path(folder) / "offline.keychain-db"
            password = secrets.token_hex(32)
            try:
                signing.run(signing.SECURITY, "create-keychain", "-p", password, chain)
                signing.run(signing.SECURITY, "unlock-keychain", "-p", password, chain)
                signing.store_credentials(
                    chain, key.encode("ascii"), INPUTS["APPLE_API_KEY_ID"], INPUTS["APPLE_API_ISSUER"], offline=True
                )
                self.assertFalse((chain.parent / "api-key").is_mount())
                self.assertFalse((chain.parent / "api-key.dmg").exists())
            finally:
                try:
                    signing.run(signing.SECURITY, "list-keychains", "-d", "user", "-s", *original)
                finally:
                    if chain.exists():
                        signing.run(signing.SECURITY, "delete-keychain", chain)


class SigningTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.private = self.temp / "workbench-apple-keychain"
        self.app = self.temp / "workbench-signing" / signing.APP
        self.receipt = self.app.parent / "notarization-id.txt"
        self.framework = self.app / "Contents/Frameworks/Python.framework"
        self.python = self.framework / "Versions/3.14/Python"
        self.extension = self.framework.parent / "module.so"
        self.executable = self.app / "Contents/MacOS/Library Workbench"
        for item in (self.executable, self.python, self.extension):
            item.parent.mkdir(parents=True, exist_ok=True)
            item.write_bytes(b"\xcf\xfa\xed\xfesynthetic")
        (self.app / "Contents/Info.plist").write_text("fixture")
        self.enterContext(patch.object(sys, "platform", "darwin"))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "GITHUB_ACTIONS": "true",
                    "GITHUB_REPOSITORY": "fantuz/rekordbox-migration-helper",
                    "GITHUB_EVENT_NAME": "workflow_dispatch",
                    "GITHUB_REF": "refs/heads/codex/workbench-developer-id",
                    "GITHUB_SHA": COMMIT,
                    "RUNNER_TEMP": str(self.temp),
                    **INPUTS,
                },
            )
        )
        self.enterContext(patch.object(signing, "CERT_SHA256", sha256(b"leaf").hexdigest()))
        self.enterContext(patch.object(signing, "ISSUER_SHA256", sha256(b"issuer").hexdigest()))
        self.tools = self.enterContext(patch.object(subprocess, "run", side_effect=self.tool))
        self.verdict = {"status": "Accepted", "id": SUBMISSION}
        self.assessment = "source=Notarized Developer ID\n"
        self.failure = None
        self.mounted = self.enterContext(patch.object(Path, "is_mount", return_value=False))

    def tool(self, command, **kwargs):
        self.assertFalse(any(key.startswith("APPLE_") for key in kwargs["env"]))
        tool, action, *args = command
        if "-stdinpass" not in command:
            self.assertIsNone(kwargs.get("input"))
        if action == self.failure or (args and args[0] == self.failure):
            raise subprocess.CalledProcessError(1, command, stderr="synthetic password")
        output = ""
        if tool == "/usr/bin/git":
            output = COMMIT
        elif tool == "/usr/bin/curl":
            args[args.index("--output") + 1].write_bytes(b"issuer")
        elif action == "list-keychains" and "-s" not in args:
            output = '    "/example/user keychain"\n'
        elif action == "create-keychain":
            args[-1].touch()
        elif action == "find-identity":
            output = f'1) {signing.IDENTITY} "Developer ID Application: Test ({signing.TEAM})"'
        elif action == "find-certificate":
            output = ssl.DER_cert_to_PEM_cert(b"leaf")
        elif tool == signing.HDIUTIL and action == "create":
            self.assertIn("AES-256", args)
            self.assertTrue(kwargs["input"].endswith("\0"))
            args[-1].touch()
        elif tool == signing.HDIUTIL and action == "attach":
            self.mounted.return_value = True
        elif tool == signing.HDIUTIL and action == "detach":
            self.assertFalse((args[0] / "notary.p8").exists())
            self.mounted.return_value = False
        elif action == "notarytool" and args[0] == "store-credentials":
            self.assertTrue(self.mounted.return_value)
            path = args[args.index("--key") + 1]
            self.assertEqual(path.parent, self.private / "api-key")
            self.assertEqual(path.read_bytes(), PEM.encode())
            self.assertNotIn("--no-validate", command)
            self.assertFalse(list(self.private.glob("*.p8")))
        elif action == "notarytool" and args[0] == "submit":
            output = json.dumps(self.verdict)
        elif action == "stapler":
            self.assertFalse(self.private.exists())
        elif tool == "/usr/sbin/spctl":
            output = self.assessment
        return subprocess.CompletedProcess(command, 0, stdout=output)

    def test_approved_events_require_exact_repo_and_head(self):
        for event, ref in (
            ("workflow_dispatch", "refs/heads/main"),
            ("push", "refs/tags/v1.12.1"),
            ("push", "refs/tags/v1.13.0-rc.2"),
        ):
            with patch.dict(os.environ, GITHUB_EVENT_NAME=event, GITHUB_REF=ref):
                self.assertEqual(signing.job_directory(), self.temp)
        for override in (
            {"GITHUB_EVENT_NAME": "pull_request"},
            {"GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main"},
            {"GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/tags/v-unreviewed"},
            {"GITHUB_REF": "refs/heads/experimental"},
            {"GITHUB_REPOSITORY": "other/repository"},
            {"GITHUB_SHA": "b" * 40},
        ):
            with (
                self.subTest(override=override),
                patch.dict(os.environ, override),
                self.assertRaisesRegex(RuntimeError, "checked-out"),
            ):
                signing.main(False)
        self.assertTrue(all(c.args[0][0] == "/usr/bin/git" for c in self.tools.call_args_list))
        self.assertFalse(self.private.exists())

    def test_bad_inputs_rejected_before_keychain_or_network(self):
        for key, value in (
            ("APPLE_TEAM_ID", "A" * 10),
            ("APPLE_SIGN_ID", "F" * 40),
            ("APPLE_CERTIFICATE_PASSWORD", ""),
            ("APPLE_API_KEY_P8", "incomplete"),
            ("APPLE_CERTIFICATE_P12", "AQ=="),
            ("APPLE_API_ISSUER", "invalid"),
            ("APPLE_API_KEY_ID", "short"),
        ):
            with self.subTest(key=key), patch.dict(os.environ, {key: value}), self.assertRaises(RuntimeError):
                signing.main(False)
        self.assertTrue(all(c.args[0][0] == "/usr/bin/git" for c in self.tools.call_args_list))

    def test_both_key_formats_sign_inside_out_and_cleanup_precedes_stapling(self):
        for key in (PEM.replace("\n", "\r\n"), base64.b64encode(PEM.encode()).decode()):
            self.tools.reset_mock()
            with self.subTest(encoded=not key.startswith("-")), patch.dict(os.environ, APPLE_API_KEY_P8=key):
                signing.main(False)
            self.assertEqual(self.receipt.read_text(), SUBMISSION + "\n")
            commands = [call.args[0] for call in self.tools.call_args_list]
            seals = [cmd for cmd in commands if "--sign" in cmd]
            targets = [cmd[-1] for cmd in seals]
            self.assertCountEqual(targets, [self.python, self.framework, self.extension, self.app])
            self.assertLess(targets.index(self.python), targets.index(self.framework))
            self.assertEqual(targets[-1], self.app)
            for cmd in seals:
                self.assertIn(signing.IDENTITY, cmd)
                self.assertIn("runtime", cmd)
                self.assertIn("--timestamp", cmd)
                self.assertNotIn("--deep", cmd)
                self.assertNotIn("--entitlements", cmd)
            self.assertIn([signing.SECURITY, "list-keychains", "-d", "user", "-s", "/example/user keychain"], commands)
            self.assertFalse(self.private.exists())
            self.receipt.unlink()

    def test_wrong_issuer_or_leaf_pin_rejects_before_signing(self):
        for pin in ("ISSUER_SHA256", "CERT_SHA256"):
            with (
                self.subTest(pin=pin),
                patch.dict(os.environ, INPUTS),
                patch.object(signing, pin, "0" * 64),
                self.assertRaises(RuntimeError),
            ):
                signing.main(False)
            self.assertFalse(self.private.exists())
        self.assertFalse(any("--sign" in call.args[0] for call in self.tools.call_args_list))

    def test_rejected_or_malformed_submission_and_gatekeeper_rejection_never_write_receipt(self):
        for status, submission, assessment in (
            ("Invalid", SUBMISSION, self.assessment),
            ("In Progress", SUBMISSION, self.assessment),
            ("Accepted", "bad-id", self.assessment),
            ("Accepted", SUBMISSION, "source=Developer ID"),
        ):
            self.verdict = {"status": status, "id": submission}
            self.assessment = assessment
            with self.subTest(status=status), patch.dict(os.environ, INPUTS), self.assertRaises(RuntimeError):
                signing.main(False)
            self.assertFalse(self.private.exists())
            self.assertFalse(self.receipt.exists())

    def test_command_failure_scrubs_private_inputs_and_never_echoes_arguments(self):
        for step in (
            "import",
            "create",
            "attach",
            "store-credentials",
            "--force",
            "submit",
            "staple",
            "validate",
            "--assess",
        ):
            self.failure = step
            with self.subTest(step=step), patch.dict(os.environ, INPUTS), self.assertRaises(RuntimeError) as caught:
                signing.main(False)
            self.assertNotIn("synthetic password", str(caught.exception))
            self.assertTrue(caught.exception.__suppress_context__)
            self.assertFalse(self.private.exists())
            self.assertFalse(self.receipt.exists())

    def test_no_plain_file_fallback_when_mount_is_missing(self):
        self.private.mkdir()
        with patch.object(signing, "run"), self.assertRaisesRegex(RuntimeError, "outside the encrypted"):
            with signing.encrypted_key(self.private, b"synthetic"):
                self.fail("unmounted directory accepted")
        self.assertFalse(list(self.private.rglob("*.p8")))

    def test_cleanup_without_secrets_is_idempotent_and_does_not_remove_staging(self):
        self.private.mkdir()
        (self.private / "identity.keychain-db").touch()
        with patch.dict(os.environ, dict.fromkeys(INPUTS, "")):
            signing.main(True)
            signing.main(True)
        self.assertFalse(self.private.exists())
        self.assertTrue(self.app.exists())

    def test_stale_receipt_refused(self):
        self.receipt.write_text("old")
        with self.assertRaisesRegex(RuntimeError, "fresh"):
            signing.main(False)
        self.assertEqual(self.receipt.read_text(), "old")
        self.assertFalse(self.private.exists())

    def test_universal_libraries_are_signed_but_non_native_files_are_left_intact(self):
        lib = self.framework.parent / "runtime.dylib"
        lib.write_bytes(bytes.fromhex("cafebabe00000002"))
        other = self.framework.parent / "example.class"
        other.write_bytes(bytes.fromhex("cafebabe00000034"))
        targets = signing.signing_order(self.app)
        self.assertIn(lib, targets)
        self.assertNotIn(other, targets)
        self.executable.write_bytes(b"unexpected")
        with self.assertRaisesRegex(RuntimeError, "native Workbench"):
            signing.main(False)
        self.assertFalse(self.private.exists())

    @unittest.skipIf(os.name == "nt", "Creating a link on Windows can require extra privileges")
    def test_framework_links_are_skipped_and_outside_links_rejected(self):
        link = self.framework / "Python"
        link.symlink_to(self.python)
        self.assertNotIn(link, signing.signing_order(self.app))
        outside = self.temp / "outside"
        outside.touch()
        (self.framework / "outside").symlink_to(outside)
        with self.assertRaisesRegex(RuntimeError, "external"):
            signing.main(False)
        self.assertFalse(self.private.exists())

    def test_timeout_cleanup_runs_before_returning(self):
        def timeout(command, **kwargs):
            if "submit" in command:
                raise subprocess.TimeoutExpired(command, 1920)
            return self.tool(command, **kwargs)

        self.tools.side_effect = timeout
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            signing.main(False)
        self.assertFalse(self.private.exists())
        self.assertFalse(self.receipt.exists())
