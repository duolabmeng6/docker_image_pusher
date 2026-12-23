import unittest
from unittest.mock import patch

import mirror


def entry(arch, digest):
    return {"platform": {"os": "linux", "architecture": arch}, "digest": digest}


AMD = entry("amd64", "sha256:a")
ARM = entry("arm64", "sha256:b")
INDEX = {"manifests": [AMD, ARM]}
SOURCE = {"manifests": [ARM, entry("unknown", "sha256:c"), AMD]}
PLATFORMS = {"linux/amd64", "linux/arm64"}


class MirrorTests(unittest.TestCase):
    def test_config(self):
        lines = ["# comment", "", "MULTI_ARCH_GROUP:a/b:1",
                 "--platform linux/arm64 a/b:1", "--platform=linux/amd64 a/b:1"]
        self.assertEqual(mirror.read_images(lines), {"a/b:1": PLATFORMS})
        with self.assertRaises(ValueError):
            mirror.read_images(lines + ["--platform=linux/amd64 a-b:1"])

    @patch("mirror.subprocess.run")
    def test_unchanged(self, run):
        with patch("mirror.inspect", side_effect=[SOURCE, INDEX]):
            mirror.sync("a/b:1", PLATFORMS, "host/ns")
        run.assert_not_called()

    @patch("mirror.subprocess.run")
    def test_repair_and_verify(self, run):
        for old in [{}, {"manifests": [AMD]}, {"manifests": [AMD, entry("arm64", "old")]}]:
            with patch("mirror.inspect", side_effect=[SOURCE, old, INDEX]):
                mirror.sync("a/b:1", PLATFORMS, "host/ns")
            self.assertEqual(run.call_args.args[0][-3:],
                             ["host/ns/a-b:1", "a/b@sha256:a", "a/b@sha256:b"])
        with patch("mirror.inspect", side_effect=[SOURCE, {}, {}]):
            with self.assertRaises(RuntimeError):
                mirror.sync("a/b:1", PLATFORMS, "host/ns")

    @patch("mirror.subprocess.run")
    def test_missing_vs_denied(self, run):
        run.return_value.returncode = 1
        run.return_value.stderr = "ERROR: host/ns/a:1: not found"
        self.assertEqual(mirror.inspect("host/ns/a:1", allow_missing=True), {})
        run.return_value.stderr = "ERROR: unauthorized"
        with self.assertRaises(RuntimeError):
            mirror.inspect("host/ns/a:1", allow_missing=True)

    def test_attestations_are_not_platforms(self):
        proof = entry("unknown", "sha256:c")
        proof["annotations"] = {"vnd.docker.reference.type": "attestation-manifest"}
        wanted = mirror.select_digests(INDEX, PLATFORMS)
        self.assertTrue(mirror.matches_target({"manifests": [AMD, ARM, proof]}, wanted))
        extra = entry("arm", "sha256:d")
        self.assertFalse(mirror.matches_target({"manifests": [AMD, ARM, extra]}, wanted))

    def test_missing_platform(self):
        with self.assertRaises(ValueError):
            mirror.select_digests({"manifests": [AMD]}, PLATFORMS)


@patch.dict("os.environ", ALIYUN_REGISTRY="host", ALIYUN_NAME_SPACE="ns")
class PriorityTests(unittest.TestCase):
    @patch("mirror.subprocess.check_output")
    def test_push_uses_before_sha(self, output):
        output.return_value = "MULTI_ARCH_GROUP:x:1\n--platform=linux/amd64 x:1"
        with patch.dict("os.environ", BEFORE_SHA="a" * 40):
            self.assertEqual(mirror.previous_images({}), {"x:1": {"linux/amd64"}})
        self.assertEqual(output.call_args.args[0], ["git", "show", "a" * 40 + ":images.txt"])

    @patch("mirror.subprocess.check_output")
    def test_manual_run_and_missing_history(self, output):
        output.side_effect = ["b" * 40, mirror.subprocess.CalledProcessError(1, "git")]
        with patch.dict("os.environ", BEFORE_SHA=""):
            self.assertEqual(mirror.previous_images({}), {})
        self.assertEqual(output.call_args.args[0][-1], "b" * 40 + "^:images.txt")

    @patch("mirror.previous_images")
    @patch("mirror.Path.read_text")
    @patch("mirror.sync")
    def test_changed_first_and_failure_does_not_block_rest(self, sync, read, previous):
        previous.return_value = {"old:1": PLATFORMS, "app:1": PLATFORMS,
                                 "extra:1": {"linux/amd64"}}
        read.return_value = """MULTI_ARCH_GROUP:old:1
--platform=linux/arm64 old:1
--platform=linux/amd64 old:1
MULTI_ARCH_GROUP:extra:1
--platform=linux/amd64 extra:1
--platform=linux/arm64 extra:1
MULTI_ARCH_GROUP:app:2
--platform=linux/amd64 app:2"""
        sync.side_effect = [RuntimeError("denied"), None, None]
        with self.assertRaises(SystemExit):
            mirror.main()
        names = [call.args[0] for call in sync.call_args_list]
        self.assertCountEqual(names[:2], ["app:2", "extra:1"])
        self.assertEqual(names[2:], ["old:1"])

    @patch("mirror.subprocess.check_output")
    def test_script_only_push_prioritizes_latest_image_change(self, output):
        output.side_effect = ["MULTI_ARCH_GROUP:a:1\n--platform=linux/amd64 a:1",
                              "b" * 40, "MULTI_ARCH_GROUP:a:0\n--platform=linux/amd64 a:0"]
        with patch.dict("os.environ", BEFORE_SHA="a" * 40):
            old = mirror.previous_images({"a:1": {"linux/amd64"}})
        self.assertEqual(old, {"a:0": {"linux/amd64"}})
        self.assertEqual(output.call_args.args[0][-1], "b" * 40 + "^:images.txt")


class CompatibilityTests(unittest.TestCase):
    @patch("mirror.subprocess.run")
    def test_rejected_attestation(self, run):
        error = "unknown manifest class for application/vnd.oci.empty.v1+json"
        run.side_effect = [mirror.subprocess.CalledProcessError(1, "docker", stderr=error),
                           None, None, None]
        mirror.copy_platforms("host/ns/app:2", ["app@sha256:a", "app@sha256:b"])
        self.assertEqual(run.call_args_list[1].args[0],
                         ["skopeo", "copy", "--preserve-digests", "docker://app@sha256:a",
                          "docker://host/ns/app@sha256:a"])
        self.assertEqual(run.call_args.args[0][-2:],
                         ["host/ns/app@sha256:a", "host/ns/app@sha256:b"])

    @patch("mirror.subprocess.run")
    def test_no_fallback_on_auth_failure(self, run):
        run.side_effect = mirror.subprocess.CalledProcessError(1, "docker", stderr="denied")
        with self.assertRaises(mirror.subprocess.CalledProcessError):
            mirror.copy_platforms("host/ns/app:2", ["app@sha256:a"])
        run.assert_called_once()
