import os
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_ROOT = PROJECT_ROOT / "runtime"
SWCLI_ROOT = PROJECT_ROOT / "swcli"
SWCLI_SCRIPT = SWCLI_ROOT / "bin" / "swcli"
UTILS_SCRIPT = SWCLI_ROOT / "bin" / "swcli-daemon-utils"
TRANSLATOR_SCRIPT = SWCLI_ROOT / "bin" / "linux-to-wine-path"
RUNTIME_ENTRYPOINT = RUNTIME_ROOT / "entrypoint.sh"
CLI_ENTRYPOINT = SWCLI_ROOT / "entrypoint-cli.sh"


class RuntimeWrapperTests(unittest.TestCase):
    def test_scripts_are_executable_and_valid_bash(self):
        for script in (
            SWCLI_SCRIPT,
            UTILS_SCRIPT,
            TRANSLATOR_SCRIPT,
            RUNTIME_ENTRYPOINT,
            CLI_ENTRYPOINT,
        ):
            self.assertTrue(os.access(script, os.X_OK), f"not executable: {script}")
            result = subprocess.run(
                ["bash", "-n", str(script)], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((RUNTIME_ROOT / "bin" / "swclid").exists())

    def test_wrapper_leaves_typed_arguments_untouched_and_sets_translator(self):
        invocation = self._run_with_fake_wine(
            [
                "document",
                "export",
                "--document",
                "d-ab12cd",
                "/workspace/out.STEP",
                "--strict",
                "--json",
            ]
        )
        self.assertIn(
            "python3: TRANSLATOR=/usr/local/bin/linux-to-wine-path "
            "-m swcli document export --document d-ab12cd /workspace/out.STEP "
            "--strict --json",
            invocation,
        )
        self.assertNotIn("W:/workspace", invocation)

    def test_wrapper_does_not_hardcode_positional_path_translation(self):
        script = SWCLI_SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("option_takes_value", script)
        self.assertNotIn("translate_positional_path", script)
        self.assertNotIn("translate_first_positional", script)

    def test_public_commands_are_forwarded_unchanged_to_native_python(self):
        for args in (["doctor","--json"], ["daemon","status","--json"],
                     ["daemon","start","--json"], ["daemon","serve","--port","19000"],
                     ["--endpoint","127.0.0.1:19000","daemon","stop","--json"], ["mcp","serve"]):
            with self.subTest(args=args):
                invocation=self._run_with_fake_wine(args)
                self.assertIn("-m swcli " + " ".join(args),invocation)
                self.assertIn("python3:",invocation)
                self.assertNotIn("wine:",invocation)
                self.assertIn(f"UTILS={UTILS_SCRIPT}\n",invocation)

    def test_configured_daemon_utils_overrides_wrapper_default(self):
        invocation=self._run_with_fake_wine(["mcp","serve"],{"SWCLI_DAEMON_UTILS":"/custom/daemon utils"})
        self.assertIn("UTILS=/custom/daemon utils\n",invocation)

    def test_daemon_utils_selects_windows_runtime_without_public_argument_interception(self):
        for action in ("start","serve","restart","doctor"):
            with self.subTest(action=action):
                invocation=self._run_with_fake_wine([action,"--json"],backend=True)
                command="doctor" if action=="doctor" else "daemon "+action
                self.assertIn("C:\\Python311\\python.exe -m swcli "+command+" --json",invocation)
                self.assertIn("DELEGATED=1\n",invocation)
                self.assertIn("HOST_PLATFORM=linux-wine",invocation)
                self.assertIn("PYTHONPATH=Z:\\opt\\swcli\\src",invocation)
                self.assertNotIn("python3:",invocation)

    def test_typed_cli_does_not_manage_daemon_lifecycle(self):
        script = SWCLI_SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("start_daemon", script)
        self.assertIn("SWCLI_ENDPOINT", script)

    def test_wine_stderr_reopens_entrypoint_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp, "wine stderr")
            log.write_text("client\n")
            self._run_with_fake_wine(["start"], {"DOCKERSW_WINE_STDERR": str(log)}, backend=True)
            self.assertEqual(log.read_text(), "client\nwine diagnostic\n")

    def test_invalid_display_and_custom_program_path(self):
        script = RUNTIME_ENTRYPOINT.read_text()
        display = script[script.index("SCREEN_NUM="):script.index("# 2.")]
        result = subprocess.run(["bash", "-ec", """
DISPLAY=:99999
DISPLAY_RESOLUTION=800x600
Xvfb() { echo broken-display >&2; return 1; }
timeout() { return 1; }
""" + display], capture_output=True, text=True)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("broken-display", result.stderr)
        self.assertNotIn("已就绪", result.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp, "drive_c/Custom Folder/SLDWORKS.exe")
            exe.parent.mkdir(parents=True)
            exe.touch()
            Path(tmp, ".dockersw-exe").symlink_to(exe.relative_to(tmp))
            check = script[script.index("# 4."):script.index("# 5.")]
            subprocess.run(["bash", "-ec", check + '\ntest "$SOLIDWORKS_INSTALLED" = true'],
                           env=dict(os.environ, WINEPREFIX=tmp), check=True, capture_output=True)

    def _run_with_fake_wine(self, args, extra_env=None, backend=False):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            binary_dir = root / "bin"
            binary_dir.mkdir()
            wine_log = root / "wine.log"
            python_log = root / "python.log"
            wine = binary_dir / "wine"
            wine.write_text(
                "#!/usr/bin/env bash\n"
                "echo 'wine diagnostic' >&2\n"
                f"printf 'wine: PYTHONPATH=%s %s HOST_PLATFORM=%s\\n' "
                f"\"$PYTHONPATH\" \"$*\" \"$SWCLI_HOST_PLATFORM\" > '{wine_log}'\n"
                f"printf 'DELEGATED=%s\\n' \"${{SWCLI_DAEMON_UTILS_ACTIVE:-}}\" >> '{wine_log}'\n",
                encoding="utf-8",
            )
            wine.chmod(0o755)
            winepath = binary_dir / "winepath"
            winepath.write_text(
                "#!/usr/bin/env bash\nprintf '%s\\n' 'Z:\\opt\\swcli\\src'\n",
                encoding="utf-8",
            )
            winepath.chmod(0o755)
            python3 = binary_dir / "python3"
            python3.write_text(
                "#!/usr/bin/env bash\n"
                f"printf 'python3: TRANSLATOR=%s %s\\n' "
                "\"$SWCLI_PATH_TRANSLATE_CMD\" \"$*\" "
                f"> '{python_log}'\n"
                f"printf 'UTILS=%s\\n' \"${{SWCLI_DAEMON_UTILS:-}}\" >> '{python_log}'\n",
                encoding="utf-8",
            )
            python3.chmod(0o755)
            environment = dict(os.environ)
            environment["PATH"] = f"{binary_dir}:{environment['PATH']}"
            environment.pop("SWCLI_DAEMON_UTILS", None)
            environment.pop("SWCLI_DAEMON_UTILS_ACTIVE", None)
            environment.update(extra_env or {})
            result = subprocess.run(
                [str(UTILS_SCRIPT if backend else SWCLI_SCRIPT), *args],
                capture_output=True,
                text=True,
                env=environment,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            logs = []
            for log in (wine_log, python_log):
                if log.exists():
                    logs.append(log.read_text(encoding="utf-8"))
            return "".join(logs)


class LinuxToWinePathTests(unittest.TestCase):
    def test_unicode_directory_and_filename_are_preserved(self):
        value = "/workspace/中文 路径/垫片 导出.STEP"
        self.assertEqual(self._run([value]), "W:" + value + "\n")

    def test_posix_path_goes_through_winepath(self):
        output = self._run(["/workspace/model.SLDPRT"])
        self.assertEqual(output.strip(), "W:/workspace/model.SLDPRT")

    def test_windows_path_passes_through(self):
        output = self._run(["C:\\Program Files\\x.SLDPRT"])
        self.assertEqual(output, "C:\\Program Files\\x.SLDPRT\n")

    def test_relative_posix_path_goes_through_winepath(self):
        output = self._run(["./out.STEP"])
        self.assertEqual(output.strip(), "W:./out.STEP")

    def test_empty_input_produces_no_output(self):
        output = self._run([""])
        self.assertEqual(output, "")

    def _run(self, args):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            binary_dir = root / "bin"
            binary_dir.mkdir()
            winepath = binary_dir / "winepath"
            winepath.write_text(
                "#!/usr/bin/env bash\nprintf 'W:%s\\n' \"${@: -1}\"\n",
                encoding="utf-8",
            )
            winepath.chmod(0o755)
            environment = dict(os.environ)
            environment["PATH"] = f"{binary_dir}:{environment['PATH']}"
            result = subprocess.run(
                [str(TRANSLATOR_SCRIPT), *args],
                capture_output=True,
                text=True,
                env=environment,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout


class EntrypointTests(unittest.TestCase):
    def test_entrypoint_does_not_echo_runner_command_payload(self):
        for entrypoint_path in (RUNTIME_ENTRYPOINT, CLI_ENTRYPOINT):
            entrypoint = entrypoint_path.read_text(encoding="utf-8")
            self.assertNotIn('echo "[DockerSW] 执行指令: $@"', entrypoint)

    def test_runtime_entrypoint_has_no_swcli_lifecycle(self):
        entrypoint = RUNTIME_ENTRYPOINT.read_text(encoding="utf-8")
        self.assertIn("export SOLIDWORKS_INSTALLED=true", entrypoint)
        self.assertIn('exec "$@"', entrypoint)
        self.assertNotIn("SWCLI", entrypoint)
        self.assertNotIn("swcli", entrypoint)

    def test_cli_entrypoint_eagerly_starts_daemon_for_installed_solidworks(self):
        entrypoint = CLI_ENTRYPOINT.read_text(encoding="utf-8")
        self.assertIn('[ "${SOLIDWORKS_INSTALLED:-false}" != true ]', entrypoint)
        self.assertIn("SWCLID_START_ARGS=(", entrypoint)
        self.assertIn("daemon start", entrypoint)
        self.assertIn('swcli "${SWCLID_START_ARGS[@]}"', entrypoint)
        self.assertIn('--endpoint "${SWCLI_ENDPOINT}"', entrypoint)
        self.assertIn("当前镜像未安装 SOLIDWORKS", entrypoint)
        self.assertNotIn("daemon serve", entrypoint)
        self.assertNotIn("--attach-existing", entrypoint)

    def test_cli_entrypoint_delegates_readiness_to_daemon_start(self):
        entrypoint = CLI_ENTRYPOINT.read_text(encoding="utf-8")
        self.assertIn('--startup-timeout "${SWCLID_START_TIMEOUT}"', entrypoint)
        self.assertNotIn("SWCLID_READY_GRACE", entrypoint)
        self.assertNotIn("daemon status", entrypoint)

    def test_cli_entrypoint_makes_solidworks_visible_when_vnc_is_enabled(self):
        entrypoint = CLI_ENTRYPOINT.read_text(encoding="utf-8")
        self.assertIn('VNC_ENABLE="${VNC_ENABLE:-false}"', entrypoint)
        self.assertIn('SWCLID_VISIBLE="${SWCLID_VISIBLE:-${VNC_ENABLE}}"', entrypoint)
        self.assertIn('case "${SWCLID_VISIBLE}" in', entrypoint)
        self.assertIn('SWCLID_START_ARGS+=(--visible)', entrypoint)

    def test_cli_entrypoint_starts_once_before_typed_command(self):
        result, calls = self._run_cli_entrypoint()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 2)
        self.assertEqual(
            calls[0],
            "daemon start --endpoint 127.0.0.1:18495 --startup-timeout 1 --json",
        )
        self.assertEqual(calls[1], "document list --json")
        self.assertNotIn("--attach-existing", calls[0])
        self.assertIn("SWCLI daemon 与 SOLIDWORKS 已就绪", result.stdout)

    def test_cli_entrypoint_adds_visible_only_when_vnc_is_enabled(self):
        result, calls = self._run_cli_entrypoint(vnc_enable="true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--visible", calls[0])
        self.assertNotIn("--attach-existing", calls[0])

    def test_explicit_host_visibility_is_independent_from_vnc(self):
        for vnc, visible, expected in (
            ("false", "true", True), ("true", "false", False),
            ("false", "1", True), ("true", "0", False),
        ):
            with self.subTest(vnc=vnc, visible=visible):
                result, calls = self._run_cli_entrypoint(vnc_enable=vnc, visible=visible)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual("--visible" in calls[0], expected)
                self.assertNotIn("--attach-existing", calls[0])

    def test_invalid_host_visibility_fails_before_starting(self):
        result, calls = self._run_cli_entrypoint(visible="invalid")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SWCLID_VISIBLE", result.stderr)
        self.assertEqual(calls, [])

    def test_cli_entrypoint_surfaces_startup_failure_and_stops(self):
        result, calls = self._run_cli_entrypoint(
            start_failure=True, start_warning=True
        )
        self.assertEqual(result.returncode, 7)
        self.assertEqual(len(calls), 1)
        self.assertIn("SWCLI daemon 或 SOLIDWORKS 启动失败", result.stderr)
        self.assertIn("field __ImageBase warning", result.stderr)
        self.assertIn("WorkerStartupError", result.stderr)

    def test_cli_entrypoint_rejects_existing_daemon_with_disconnected_host(self):
        result, calls = self._run_cli_entrypoint(host_connected=False)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("SOLIDWORKS 宿主未连接", result.stderr)
        self.assertIn('"host_connected":false', result.stderr)

    def test_cli_entrypoint_keeps_runtime_stderr_out_of_start_json(self):
        result, calls = self._run_cli_entrypoint(start_warning=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 2)
        self.assertNotIn("__ImageBase", result.stderr)
        self.assertIn("SWCLI daemon 与 SOLIDWORKS 已就绪", result.stdout)

    def test_cli_entrypoint_does_not_wait_for_daemon_descendant_stdout(self):
        started_at = time.monotonic()
        result, calls = self._run_cli_entrypoint(hold_start_output=True)
        elapsed = time.monotonic() - started_at
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 2)
        self.assertLess(elapsed, 3.0)

    def test_runtime_log_keeps_background_stderr_after_startup_returns(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            runtime_log_dir = Path(temporary_directory) / "runtime logs"

            def after_startup(result, root):
                self.assertEqual(result.returncode, 0, result.stderr)
                logs = list(runtime_log_dir.glob("swclid-start-error.*"))
                self.assertEqual(len(logs), 1)
                self.assertEqual(logs[0].stat().st_mode & 0o777, 0o600)
                self.assertIn(str(logs[0]), result.stdout)
                self.assertEqual(result.stdout.count("runtime stderr log:"), 1)
                self.assertNotIn("__ImageBase", result.stdout + result.stderr)
                self.assertEqual(list((root / "capture").iterdir()), [])
                written = root / "stderr-written"
                self.assertFalse(written.exists())
                # The entrypoint has returned; let the inherited fd2 writer run now.
                (root / "write-stderr").touch()
                deadline = time.monotonic() + 2.0
                while not written.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(written.exists(), "background stderr writer stalled")
                self.assertIn(
                    "late native SEH diagnostic", logs[0].read_text(encoding="utf-8")
                )

            started_at = time.monotonic()
            result, calls = self._run_cli_entrypoint(
                runtime_log_dir=runtime_log_dir,
                start_warning=True,
                background_stderr=True,
                on_entrypoint_return=after_startup,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(calls), 2)
            self.assertLess(time.monotonic() - started_at, 3.0)

    def test_runtime_log_retains_failure_without_changing_exit_code(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            runtime_log_dir = Path(temporary_directory) / "logs"

            def after_startup(result, root):
                self.assertEqual(list((root / "capture").iterdir()), [])
                logs = list(runtime_log_dir.glob("swclid-start-error.*"))
                self.assertEqual(len(logs), 1)
                self.assertEqual(logs[0].stat().st_mode & 0o777, 0o600)
                self.assertIn("field __ImageBase warning", logs[0].read_text())

            result, calls = self._run_cli_entrypoint(
                runtime_log_dir=runtime_log_dir,
                start_failure=True,
                start_warning=True,
                on_entrypoint_return=after_startup,
            )
            self.assertEqual(result.returncode, 7)
            self.assertEqual(len(calls), 1)
            self.assertIn("field __ImageBase warning", result.stderr)
            self.assertIn("WorkerStartupError", result.stderr)

    def test_runtime_log_retains_disconnected_host_diagnostics(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            runtime_log_dir = Path(temporary_directory) / "logs"
            result, calls = self._run_cli_entrypoint(
                runtime_log_dir=runtime_log_dir,
                host_connected=False,
                start_warning=True,
            )
            self.assertEqual(result.returncode, 1)
            self.assertEqual(len(calls), 1)
            logs = list(runtime_log_dir.glob("swclid-start-error.*"))
            self.assertEqual(len(logs), 1)
            self.assertIn("field __ImageBase warning", logs[0].read_text())
            self.assertIn('"host_connected":false', result.stderr)

    def test_default_runtime_capture_files_are_still_removed(self):
        def after_startup(result, root):
            self.assertEqual(list((root / "capture").iterdir()), [])
            self.assertNotIn("runtime stderr log:", result.stdout)

        for options in ({}, {"start_failure": True}, {"host_connected": False}):
            with self.subTest(options=options):
                self._run_cli_entrypoint(**options, on_entrypoint_return=after_startup)

    def test_invalid_runtime_log_directory_fails_before_starting(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            runtime_log_dir = Path(temporary_directory) / "not-a-directory"
            runtime_log_dir.write_text("occupied", encoding="utf-8")

            def after_startup(result, root):
                self.assertEqual(list((root / "capture").iterdir()), [])

            for terse_mkdir_failure in (False, True):
                with self.subTest(terse_mkdir_failure=terse_mkdir_failure):
                    result, calls = self._run_cli_entrypoint(
                        runtime_log_dir=runtime_log_dir,
                        terse_mkdir_failure=terse_mkdir_failure,
                        on_entrypoint_return=after_startup,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    if terse_mkdir_failure:
                        self.assertEqual(result.returncode, 23)
                        self.assertIn("mkdir: Already exists", result.stderr)
                    self.assertEqual(calls, [])
                    self.assertIn(str(runtime_log_dir), result.stderr)

    def _run_cli_entrypoint(
        self,
        *,
        vnc_enable="false",
        visible=None,
        start_failure=False,
        start_warning=False,
        hold_start_output=False,
        host_connected=True,
        startup_timeout="1",
        runtime_log_dir=None,
        terse_mkdir_failure=False,
        background_stderr=False,
        on_entrypoint_return=None,
    ):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            fake_sw_cli = root / "swcli"
            call_log = root / "calls.log"
            descendant_pid_file = root / "descendant.pid"
            capture_dir = root / "capture"
            capture_dir.mkdir()
            if terse_mkdir_failure:
                fake_mkdir = root / "mkdir"
                fake_mkdir.write_text(
                    "#!/bin/sh\nprintf '%s\\n' 'mkdir: Already exists' >&2\nexit 23\n",
                    encoding="utf-8",
                )
                fake_mkdir.chmod(0o755)
            fake_sw_cli.write_text(
                "#!/usr/bin/env bash\n"
                "printf '%s\\n' \"$*\" >> \"$SWCLI_TEST_CALL_LOG\"\n"
                "if [ \"${1:-} ${2:-}\" = 'daemon start' ]; then\n"
                "  test \"$WINE_SOLIDWORKS_STARTUP_TIMEOUT\" = \"$SWCLID_START_TIMEOUT\" || exit 9\n"
                "  if [ \"${SWCLI_TEST_START_WARNING:-false}\" = true ]; then\n"
                "    printf '%s\\n' 'field __ImageBase warning' >&2\n"
                "  fi\n"
                "  if [ \"${SWCLI_TEST_BACKGROUND_STDERR:-false}\" = true ]; then\n"
                "    (\n"
                "      exec >/dev/null\n"
                "      until [ -f \"$SWCLI_TEST_WRITE_STDERR\" ]; do sleep 0.02; done\n"
                "      printf '%s\\n' 'late native SEH diagnostic' >&2\n"
                "      touch \"$SWCLI_TEST_STDERR_WRITTEN\"\n"
                "    ) &\n"
                "    printf '%s\\n' \"$!\" > \"$SWCLI_TEST_DESCENDANT_PID_FILE\"\n"
                "  fi\n"
                "  if [ \"${SWCLI_TEST_START_FAILURE:-false}\" = true ]; then\n"
                "    printf '%s\\n' "
                "'{\"success\":false,\"error\":{\"code\":\"WorkerStartupError\",\"message\":\"startup failed\"}}'\n"
                "    exit 7\n"
                "  fi\n"
                "  if [ \"${SWCLI_TEST_HOLD_START_OUTPUT:-false}\" = true ]; then\n"
                "    sleep 30 &\n"
                "    printf '%s\\n' \"$!\" > \"$SWCLI_TEST_DESCENDANT_PID_FILE\"\n"
                "  fi\n"
                "  printf '%s\\n' "
                "\"{\\\"success\\\":true,\\\"result\\\":{\\\"started\\\":true,"
                "\\\"health\\\":{\\\"host_connected\\\":${SWCLI_TEST_HOST_CONNECTED}}}}\"\n"
                "fi\n",
                encoding="utf-8",
            )
            fake_sw_cli.chmod(0o755)
            environment = dict(os.environ)
            environment.pop("SWCLID_VISIBLE", None)
            environment.pop("SWCLID_RUNTIME_LOG_DIR", None)
            environment.update(
                {
                    "PATH": f"{root}:{environment['PATH']}",
                    "SOLIDWORKS_INSTALLED": "true",
                    "SWCLID_START_TIMEOUT": startup_timeout,
                    "VNC_ENABLE": vnc_enable,
                    "SWCLI_TEST_CALL_LOG": str(call_log),
                    "SWCLI_TEST_START_FAILURE": "true" if start_failure else "false",
                    "SWCLI_TEST_START_WARNING": "true" if start_warning else "false",
                    "SWCLI_TEST_HOLD_START_OUTPUT": "true" if hold_start_output else "false",
                    "SWCLI_TEST_DESCENDANT_PID_FILE": str(descendant_pid_file),
                    "SWCLI_TEST_HOST_CONNECTED": "true" if host_connected else "false",
                    "TMPDIR": str(capture_dir),
                    "SWCLI_TEST_BACKGROUND_STDERR": (
                        "true" if background_stderr else "false"
                    ),
                    "SWCLI_TEST_WRITE_STDERR": str(root / "write-stderr"),
                    "SWCLI_TEST_STDERR_WRITTEN": str(root / "stderr-written"),
                }
            )
            if visible is not None:
                environment["SWCLID_VISIBLE"] = visible
            if runtime_log_dir is not None:
                environment["SWCLID_RUNTIME_LOG_DIR"] = str(runtime_log_dir)
            try:
                result = subprocess.run(
                    [str(CLI_ENTRYPOINT), "swcli", "document", "list", "--json"],
                    capture_output=True,
                    text=True,
                    env=environment,
                    timeout=5.0,
                )
                if on_entrypoint_return is not None:
                    on_entrypoint_return(result, root)
            finally:
                if descendant_pid_file.exists():
                    try:
                        os.kill(int(descendant_pid_file.read_text()), signal.SIGTERM)
                    except ProcessLookupError:
                        pass
            calls = (
                call_log.read_text(encoding="utf-8").splitlines()
                if call_log.exists() else []
            )
            return result, calls

    def test_startup_timeout_rejects_invalid_wine_registration_wait(self):
        for value in ("-1", "3601", "NaN", "invalid"):
            with self.subTest(value=value):
                result, calls = self._run_cli_entrypoint(startup_timeout=value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("0–3600", result.stderr)
                self.assertEqual(calls, [])

    def test_startup_timeout_preserves_valid_fractional_and_boundary_values(self):
        for value in ("0", "0.5", "3600"):
            with self.subTest(value=value):
                result, calls = self._run_cli_entrypoint(startup_timeout=value)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"--startup-timeout {value}", calls[0])
                self.assertEqual(len(calls), 2)

    def test_delivery_chains_runtime_then_cli_entrypoint(self):
        delivery = (PROJECT_ROOT / "swcli" / "Dockerfile.delivery").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            'ENTRYPOINT ["/usr/local/bin/entrypoint.sh", '
            '"/usr/local/bin/entrypoint-cli.sh"]',
            delivery,
        )

if __name__ == "__main__":
    unittest.main()
