"""Only test DockerSW's shell delegation; CAD assertions live in SWCLI."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which("bash"), "Bash is required")
class SharedSmokeWrapperTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.evidence = self.directory / "evidence with spaces"
        self.evidence.mkdir()
        self.trace = self.directory / "command.json"
        self.workspace = self.directory / "wine drive C"
        self.mold = self.workspace / "Program Files/SOLIDWORKS/sldBenchmarking/Macro/Mold"
        (self.mold / "Moldbase").mkdir(parents=True)
        (self.mold / "bezel moldbase.slddrw").write_bytes(b"source drawing")
        (self.mold / "Moldbase/reference.SLDPRT").write_bytes(b"reference model")
        self.template = self.workspace / "Program Files/SOLIDWORKS/data/templates/gb.drwdot"
        self.template.parent.mkdir(parents=True)
        self.template.write_bytes(b"installed template")
        python = self.directory / "python3"
        python.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "args=sys.argv[1:]\n"
            "if args and args[0].endswith('/gate_support/drawing_template.py'):\n"
            f"    os.execv(sys.executable, [sys.executable, {str(ROOT / 'swcli/SWCLI/scripts/ci/gate_support/drawing_template.py')!r}, *args[1:]])\n"
            "fixture=Path(args[args.index('--drawing-work-dir')+1]) if '--drawing-work-dir' in args else None\n"
            "Path(os.environ['TRACE']).write_text(json.dumps({'args':args,'pythonpath':os.environ['PYTHONPATH'], 'reference':(fixture/'Moldbase/reference.SLDPRT').read_text() if fixture else None}))\n"
            "sys.stderr.write('native diagnostic stderr\\n')\n"
            "sys.exit(int(os.environ.get('EXIT_CODE','0')))\n",
            encoding="utf-8",
        )
        python.chmod(0o755)
        winepath = self.directory / "winepath"
        winepath.write_text(
            f"#!{sys.executable}\nimport sys\n"
            "assert sys.argv[1] == '-w' and len(sys.argv) == 3\n"
            "print('C:\\\\mapped' + sys.argv[2].replace('/', '\\\\'))\n",
            encoding="utf-8",
        )
        winepath.chmod(0o755)
        self.environment = {
            **os.environ,
            "PATH": str(self.directory) + os.pathsep + os.environ["PATH"],
            "TRACE": str(self.trace),
            "SW_SMOKE_EVIDENCE_DIR": str(self.evidence),
            "SWCLI_SOURCE": "/source with spaces/src",
            "SWCLI_DEPS": "/deps with spaces",
            "SWCLI_DRAWING_TEMPLATE": "",
        }

    def run_wrapper(self, name, *arguments, **environment):
        return subprocess.run(
            ["bash", str(ROOT / "smoke-test" / name), *arguments],
            env={**self.environment, **environment},
            capture_output=True,
            text=True,
            timeout=10,
        )

    def call(self):
        return json.loads(self.trace.read_text())

    def value(self, flag):
        arguments = self.call()["args"]
        return arguments[arguments.index(flag) + 1]

    def test_modeling_delegates_paths_and_samples_without_its_own_cad_logic(self):
        output = self.evidence / "modeling"
        result = self.run_wrapper("verify-swcli.sh", str(self.workspace), str(output))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.call()["args"][0], "/opt/swcli/scripts/ci/verify-runtime-sets.py"
        )
        self.assertEqual(self.value("--output-dir"), str(output))
        self.assertTrue(self.value("--host-output-dir").startswith("C:"))
        self.assertIn("wine drive C", self.value("--sample-part"))
        self.assertTrue(self.value("--sample-part").endswith("Paper Airplane.SLDPRT"))
        self.assertTrue(
            self.value("--sample-assembly").endswith("bezel moldbase.sldasm")
        )
        drawing = str(self.mold / "bezel moldbase.slddrw")
        self.assertEqual(self.value("--sample-drawing-local"), drawing)
        self.assertEqual(self.value("--sample-drawing"),
                         "C:\\mapped" + drawing.replace("/", "\\"))
        self.assertEqual(self.value("--drawing-template"),
                         "C:\\mapped" + str(self.template.resolve()).replace("/", "\\"))
        fixture = self.value("--fixture-work-dir")
        self.assertEqual(self.value("--host-fixture-work-dir"),
                         "C:\\mapped" + fixture.replace("/", "\\"))
        self.assertIsNone(self.call()["reference"])  # Shared runner copies per set.
        self.assertEqual(self.value("--mode"), "hidden")
        self.assertEqual(self.value("--wine-prefix"), "/root/.wine")
        self.assertFalse(Path(fixture).exists())
        self.assertEqual((self.mold / "bezel moldbase.slddrw").read_bytes(), b"source drawing")
        self.assertFalse((output / "Moldbase").exists())
        self.assertEqual(self.value("--cli-command"), "/usr/local/bin/swcli")
        self.assertEqual(
            self.call()["pythonpath"], "/source with spaces/src:/deps with spaces/linux"
        )
        arguments = self.call()["args"]
        paths = [arguments[index + 1] for index, value in enumerate(arguments) if value == "--python-path"]
        self.assertEqual(paths, ["/source with spaces/src", "/deps with spaces/linux"])
        self.assertEqual(output.stat().st_mode & 0o777, 0o755)
        self.assertIn("native diagnostic stderr", result.stderr)

    def test_property_failure_stops_before_full_sets_and_preserves_host_paths(self):
        fixtures = self.directory / "property fixtures"
        fixtures.mkdir()
        output = self.evidence / "runtime-sets"
        result = self.run_wrapper(
            "verify-swcli.sh", str(self.workspace), str(output),
            SWCLI_PROPERTY_FIXTURES=str(fixtures), EXIT_CODE="23",
        )
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertEqual(self.call()["args"][0], "/opt/swcli/scripts/ci/verify-properties.py")
        self.assertEqual(self.value("--fixture-dir"), str(fixtures))
        self.assertEqual(self.value("--host-fixture-dir"),
                         "C:\\mapped" + str(fixtures).replace("/", "\\"))
        self.assertIn("--save-copy", self.call()["args"])
        self.assertIn("native diagnostic stderr", result.stderr)

    def test_suite_is_forwarded_without_weakening_default_promotion(self):
        for suite in ("core", "full"):
            for script, args in (("verify-swcli.sh", (str(self.workspace),)),
                                 ("verify-driving.sh", ("/proof/modeling.json",))):
                with self.subTest(suite=suite, script=script):
                    result = self.run_wrapper(script, *args, SWCLI_RUNTIME_SUITE=suite)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(self.value("--suite"), suite)
                    if script == "verify-swcli.sh":
                        self.assertEqual("--drawing-template" in self.call()["args"], suite == "full")
        workflow = (ROOT / ".github/workflows/build.yml").read_text()
        self.assertIn("SWCLI_RUNTIME_SUITE: full", workflow)
        self.assertNotIn("runtime_suite:", workflow)
        publish = workflow.split("- name: Publish verified CLI images and verify release tags", 1)[1]
        self.assertIn("env.SWCLI_RUNTIME_SUITE == 'full'", publish.split("run:", 1)[0])
        self.assertIn("steps.smoke-visible.outcome == 'success'", publish.split("run:", 1)[0])

    def test_local_repeat_runs_use_distinct_directories(self):
        self.assertEqual(self.run_wrapper("verify-swcli.sh", str(self.workspace)).returncode, 0)
        first = Path(self.value("--output-dir"))
        model = first / "model.SLDPRT"
        model.write_bytes(b"previous evidence")
        self.assertEqual(self.run_wrapper("verify-swcli.sh", str(self.workspace)).returncode, 0)
        second = Path(self.value("--output-dir"))
        self.assertNotEqual(first, second)
        self.assertEqual(model.read_bytes(), b"previous evidence")
        self.assertEqual(first.parent, self.evidence)
        self.assertEqual(second.parent, self.evidence)

    def test_missing_fixture_never_calls_cli(self):
        (self.mold / "bezel moldbase.slddrw").unlink()
        result = self.run_wrapper("verify-swcli.sh", str(self.workspace))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("official drawing fixture is missing", result.stderr)
        self.assertFalse(self.trace.exists())

    def test_missing_host_template_stops_and_explicit_override_is_forwarded(self):
        self.template.unlink()
        missing = self.run_wrapper("verify-swcli.sh", str(self.workspace))
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("Explicit drawing template", missing.stderr)
        self.assertFalse(self.trace.exists())
        other = self.workspace / "ProgramData/SOLIDWORKS/SOLIDWORKS 2026/templates/gb_a4.drwdot"
        other.parent.mkdir(parents=True)
        other.write_bytes(b"another installed template")
        # A different available template is never silently selected.
        missing = self.run_wrapper("verify-swcli.sh", str(self.workspace))
        self.assertNotEqual(missing.returncode, 0)
        self.assertFalse(self.trace.exists())
        explicit = self.run_wrapper("verify-swcli.sh", str(self.workspace),
                                    SWCLI_DRAWING_TEMPLATE=str(other))
        self.assertEqual(explicit.returncode, 0, explicit.stderr)
        self.assertEqual(self.value("--drawing-template"),
                         "C:\\mapped" + str(other.resolve()).replace("/", "\\"))

    def test_driving_requires_and_forwards_predecessor_record(self):
        record = str(self.evidence / "modeling/modeling.json")
        result = self.run_wrapper("verify-driving.sh", record)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.value("--after-modeling"), record)
        self.assertEqual(
            self.call()["args"][0], "/opt/swcli/scripts/ci/verify-driving-dimensions.py"
        )
        self.assertTrue(Path(self.value("--output-dir")).is_dir())
        self.trace.unlink()
        missing = self.run_wrapper("verify-driving.sh")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("MODELING_JSON", missing.stderr)
        self.assertFalse(self.trace.exists())

    def test_shared_failure_propagates_without_retry_or_suppressing_stderr(self):
        for script, arguments in (
            ("verify-swcli.sh", (str(self.workspace),)),
            ("verify-driving.sh", ("/proof/modeling.json",)),
            ("verify-toolbox.sh", (str(self.evidence / "toolbox"), "/wine prefix")),
        ):
            with self.subTest(script=script):
                result = self.run_wrapper(script, *arguments, EXIT_CODE="23")
                self.assertEqual(result.returncode, 23)
                self.assertIn("native diagnostic stderr", result.stderr)
                if script == "verify-swcli.sh":
                    self.assertFalse(Path(self.value("--fixture-work-dir")).exists())

    def test_toolbox_delegates_configured_prefix_and_required_policy(self):
        output = self.evidence / "toolbox"
        result = self.run_wrapper("verify-toolbox.sh", str(output), "/actual wine prefix")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.call()["args"][0], "/opt/swcli/scripts/ci/verify-toolbox.py")
        self.assertEqual(self.value("--output-dir"), str(output))
        self.assertEqual(self.value("--wine-prefix"), "/actual wine prefix")
        self.assertEqual(self.value("--cli-command"), "/usr/local/bin/swcli")
        self.assertIn("--require-toolbox", self.call()["args"])
        self.assertNotIn("--inventory-only", self.call()["args"])
        self.assertNotIn("--data-dir", self.call()["args"])
        self.assertNotIn("--host-output-dir", self.call()["args"])


if __name__ == "__main__":
    unittest.main()
