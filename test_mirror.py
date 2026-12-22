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
