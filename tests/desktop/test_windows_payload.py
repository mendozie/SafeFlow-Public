import hashlib
import os
import runpy
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[2] / "packaging/windows"
with patch.object(sys, "path", [str(TOOLS), *sys.path]):
    from verify import verify_paths


class WheelProvenanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.payload = self.root / "stage"
        self.site = self.payload / "python/Lib/site-packages"
        self.member = "vendor/native.pyd"
        self.file = self.site / self.member
        self.file.parent.mkdir(parents=True)
        self.cache = self.root / ".local/desktop-beta1/build/downloads/wheels"
        self.cache.mkdir(parents=True)
        self.wheel = self.cache / "vendor.whl"
        self.lock = self.root / "packaging/windows/wheels.lock"
        self.lock.parent.mkdir(parents=True)
        self.runner = r"C:\Users\runneradmin"
        self.original = (self.runner + r"\.cargo\source.rs").encode()
        self.package(self.original)

    def package(self, data):
        self.file.write_bytes(data)
        with zipfile.ZipFile(self.wheel, "w") as archive:
            archive.writestr(self.member, data)
        digest = hashlib.sha256(self.wheel.read_bytes()).hexdigest()
        self.lock.write_text(f"{digest}  https://example.invalid/vendor.whl\n", encoding="ascii")

    def check_file(self, path, home=None):
        with patch.object(Path, "home", return_value=Path(home or self.runner)):
            verify_paths(self.payload, [path], self.root)

    def test_exact_pinned_member_may_contain_hosted_runner_profile(self):
        self.check_file(self.file)

    def test_edit_preserving_profile_is_rejected(self):
        self.file.write_bytes(self.original.swapcase())
        with self.assertRaisesRegex(ValueError, "differs from pinned wheel"):
            self.check_file(self.file)

    def test_identical_bytes_at_other_vendor_or_app_path_are_rejected(self):
        for path in (self.site / "foreign.pyd", self.payload / "app/main.py"):
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(self.original)
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.check_file(path)

    def test_matching_unpinned_wheel_is_rejected(self):
        with self.wheel.open("ab") as archive:
            archive.write(b"altered archive")
        with self.assertRaisesRegex(ValueError, "Cached checksum differs"):
            self.check_file(self.file)

    def test_checkout_paths_are_rejected_even_in_exact_pinned_member(self):
        for path in (self.root, Path(__file__).resolve().parents[2]):
            self.package(self.original + str(path).replace("\\", "/").encode("utf-16le"))
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.check_file(self.file)

    def test_private_build_profile_cannot_be_exempted(self):
        home = r"C:\Users\private-builder"
        self.package(home.encode("utf-16le"))
        with self.assertRaises(ValueError):
            self.check_file(self.file, home)


class TaggedInputTests(unittest.TestCase):
    def test_application_uses_manifest_sources_and_licenses_from_selected_tree(self):
        with tempfile.TemporaryDirectory() as temp:
            tree = Path(temp) / "source"
            stage = Path(temp) / "stage"
            package = tree / "packaging/windows"
            package.mkdir(parents=True)
            (stage / "licenses").mkdir(parents=True)
            (package / "app-files.txt").write_text("tagged.py\n", encoding="utf-8")
            for name in ("tagged.py", "LICENSE", "NOTICE", "licenses/Lucide.txt",
                         "design/phase1/workspace/assets/OFL-Inter.txt",
                         "design/phase1/components/SHADCN-LICENSE.md",
                         "packaging/windows/sources.lock", "packaging/windows/wheels.lock",
                         "packaging/windows/corresponding-sources.lock",
                         "packaging/windows/SOURCES.md", "packaging/windows/VERSION"):
                path = tree / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())
            with patch.dict(os.environ, SAFEFLOW_BUILD_SOURCE=str(tree)):
                build = runpy.run_path(str(TOOLS / "build.py"))
                build["application"](stage)
            self.assertEqual((stage / "app/tagged.py").read_bytes(), b"tagged.py")
            self.assertEqual((stage / "app/VERSION").read_bytes(), b"packaging/windows/VERSION")
            self.assertEqual((stage / "licenses/wheels.lock").read_bytes(), b"packaging/windows/wheels.lock")
