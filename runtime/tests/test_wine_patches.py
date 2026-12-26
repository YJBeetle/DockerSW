import unittest
import shutil
import subprocess
import tempfile
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_ROOT = PROJECT_ROOT / "runtime"
PATCH_ROOT = RUNTIME_ROOT / "wine-patches"


class WinePatchBuildTests(unittest.TestCase):
    def test_com_activation_module_is_delivered(self) -> None:
        dockerfile = (RUNTIME_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("dlls/combase/x86_64-windows/combase.dll", dockerfile)
        self.assertIn("/opt/wine-devel/lib/wine/x86_64-windows/combase.dll", dockerfile)

    @unittest.skipUnless(shutil.which("cc"), "C compiler required")
    def test_com_activation_timeout_is_scoped_and_validated(self) -> None:
        patch = (PATCH_ROOT / "0007-combase-wait-solidworks-registration.patch").read_text()
        additions = "\n".join(line[1:] for line in patch.splitlines()
                              if line.startswith("+") and not line.startswith("+++"))
        helper = additions[:additions.index("    const unsigned int MAXTRIES")]
        source = r'''
#include <assert.h>
#include <string.h>
#include <wchar.h>
typedef unsigned int DWORD;
typedef int BOOL;
typedef wchar_t WCHAR;
typedef struct { unsigned int a; unsigned short b,c; unsigned char d[8]; } GUID;
typedef const GUID *REFCLSID;
#define FALSE 0
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define max(a,b) ((a)>(b)?(a):(b))
#define IsEqualGUID(a,b) (!memcmp(a,b,sizeof(GUID)))
static const WCHAR *setting;
static DWORD GetEnvironmentVariableW(const WCHAR *name, WCHAR *out, DWORD size) {
    assert(!wcscmp(name,L"WINE_SOLIDWORKS_STARTUP_TIMEOUT"));
    if (!setting) return 0;
    if (wcslen(setting)>=size) return wcslen(setting)+1;
    wcscpy(out,setting); return wcslen(setting);
}
''' + helper + r'''
int main(void) {
    const GUID sw={0x6af263bb,0xeb9f,0x4176,{0x89,0xe9,0x4f,0x89,0x2e,0xb0,0xca,0x3d}};
    const GUID other={0};
    assert(local_server_wait_seconds(&sw)==300);
    assert(local_server_wait_seconds(&other)==30);
    setting=L"120"; assert(local_server_wait_seconds(&sw)==120);
    setting=L"0"; assert(local_server_wait_seconds(&sw)==1);
    setting=L"12.01"; assert(local_server_wait_seconds(&sw)==13);
    setting=L"12.00"; assert(local_server_wait_seconds(&sw)==12);
    setting=L"3600"; assert(local_server_wait_seconds(&sw)==3600);
    const WCHAR *invalid[]={L"-1",L"abc",L"12s",L".5",L"12.",L"3600.1",L"3601",
        L"99999999999999999999999999999999999999999999999999999999999999999999"};
    for (unsigned int i=0;i<ARRAY_SIZE(invalid);i++) {
        setting=invalid[i]; assert(local_server_wait_seconds(&sw)==30);
    }
    setting=L"300"; assert(local_server_wait_seconds(&other)==30);
}
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "timeout.c").write_text(source)
            subprocess.run(["cc", "-std=c99", "-Wall", "-Werror", str(root / "timeout.c"),
                            "-o", str(root / "timeout")], check=True, capture_output=True)
            subprocess.run([str(root / "timeout")], check=True)

    def test_wine_source_and_patch_are_pinned(self) -> None:
        dockerfile = (RUNTIME_ROOT / "Dockerfile").read_text(encoding="utf-8")
        version_config = (RUNTIME_ROOT / "managed_com.env").read_text(
            encoding="utf-8"
        )

        self.assertNotIn("ARG WINE_VERSION", dockerfile)
        self.assertNotIn("ARG WINE_SOURCE_SHA256", dockerfile)
        self.assertIn('WINE_VERSION="11.23"', version_config)
        self.assertIn(
            'WINE_SOURCE_SHA256="'
            'b3eeee8837383b3eefb65e5b95851a2568d1dc54702cb100207dd0082b1a227f"',
            version_config,
        )
        self.assertIn("COPY runtime/managed_com.env /build/managed_com.env", dockerfile)
        self.assertIn("RUN . /build/managed_com.env &&", dockerfile)
        self.assertIn("COPY runtime/wine-patches/*.patch /patches/", dockerfile)
        self.assertIn("        gcc-mingw-w64-x86-64 \\", dockerfile.splitlines())
        self.assertIn("patch --directory=/build/source --strip=1 --dry-run", dockerfile)
        self.assertTrue(
            (PATCH_ROOT / "0000-win32u-fix-24bit-memory-dc.patch").is_file()
        )

    def test_wmi_summary_keeps_skips_and_requires_both_probes(self):
        recipe = (RUNTIME_ROOT / "Dockerfile").read_text()
        awk = recipe.split("    awk '", 1)[1].split("' /tmp/wmi.log", 1)[0]
        awk = awk.replace(chr(92) + "\n", "")
        skip = "SKIP: no IP-disabled adapter"
        normal = f"mode=null real=1\r\n{skip}\r\n"
        sw = f"mode=empty real=1\r\n{skip}\r\n"
        result = subprocess.run(["awk", awk], input=normal + sw, text=True, capture_output=True, check=True)
        self.assertEqual(1, result.stdout.count(skip))
        self.assertNotIn("real=", result.stdout)
        self.assertNotEqual(0, subprocess.run(["awk", awk], input=normal, text=True).returncode)

    def test_runtime_smoke_check_uses_the_shared_wine_version(self) -> None:
        workflow = (PROJECT_ROOT / ".github" / "workflows" / "build.yml").read_text(
            encoding="utf-8"
        )

        self.assertIn(". runtime/managed_com.env", workflow)
        self.assertIn('= "wine-${WINE_VERSION}"', workflow)
        self.assertNotIn('= "wine-11.23"', workflow)

    def test_wine_unix_modules_are_built_and_installed_as_one_abi_set(self) -> None:
        dockerfile = (RUNTIME_ROOT / "Dockerfile").read_text(encoding="utf-8")

        build_outputs = {
            "ntdll.so": "dlls/ntdll/ntdll.so",
            "win32u.so": "dlls/win32u/win32u.so",
            "winex11.so": "dlls/winex11.drv/winex11.so",
            "opengl32.so": "dlls/opengl32/opengl32.so",
        }
        self.assertIn("make -j\"$(nproc)\" dlls/win32u/win32u.so", dockerfile)
        for module, build_output in build_outputs.items():
            self.assertIn(build_output, dockerfile)
            self.assertIn(
                f"/opt/wine-devel/lib/wine/x86_64-unix/{module}", dockerfile
            )

    def test_solidworks_capture_fix_is_explicitly_scoped(self) -> None:
        patch = (
            PATCH_ROOT / "0003-win32u-no-capture-resend.patch"
        ).read_text(encoding="utf-8")
        registry = (RUNTIME_ROOT / "registry" / "headless_tweaks.reg").read_text(
            encoding="utf-8"
        )

        self.assertIn("previous != hwnd || !compat_no_capture_resend", patch)
        self.assertIn("WINE_NOCAPTURERESEND", patch)
        self.assertIn('"sldworks.exe"="WINE_NOCAPTURERESEND"', registry)

    def test_solidworks_document_caption_buttons_use_one_theme(self) -> None:
        registry = (RUNTIME_ROOT / "registry" / "headless_tweaks.reg").read_text(
            encoding="utf-8"
        )

        self.assertIn(
            "[HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\"
            "CurrentVersion\\ThemeManager]",
            registry,
        )
        self.assertIn('"ThemeActive"="0"', registry)

    def test_solidworks_uses_glx_for_front_buffer_rendering(self) -> None:
        patch = (
            PATCH_ROOT / "0004-winex11-flush-front-buffer.patch"
        ).read_text(encoding="utf-8")
        registry = (RUNTIME_ROOT / "registry" / "headless_tweaks.reg").read_text(
            encoding="utf-8"
        )

        self.assertIn('has_extension( glxExtensions, "GLX_OML_swap_method" )', patch)
        self.assertIn("swap_method == GLX_SWAP_COPY_OML", patch)
        self.assertIn("for(run=0; run < 3; run++)", patch)
        self.assertIn("if (!(flags & GL_FLUSH_FINISHED)) funcs->p_glFinish();", patch)
        self.assertIn("XFlush( gdi_display );", patch)
        self.assertIn(
            "[HKEY_CURRENT_USER\\Software\\Wine\\AppDefaults\\"
            "SLDWORKS.exe\\X11 Driver]",
            registry,
        )
        self.assertIn('"UseEGL"="N"', registry)

    def test_real_child_topmost_fix_preserves_desktop_combo_windows(self) -> None:
        patch = (
            PATCH_ROOT / "0005-win32u-ignore-child-topmost.patch"
        ).read_text(encoding="utf-8")

        self.assertIn("after == HWND_TOPMOST || after == HWND_NOTOPMOST", patch)
        self.assertIn("WS_CHILD | WS_POPUP", patch)
        self.assertIn("parent != get_desktop_window()", patch)
        self.assertIn("flags & SWP_NOZORDER", patch)

    def test_runtime_binary_rewriter_is_removed(self) -> None:
        self.assertFalse((RUNTIME_ROOT / "patch_win32u.pl").exists())
        for relative_path in (
            "runtime/Dockerfile",
            "runtime/init_wineprefix.sh",
            "runtime/entrypoint.sh",
            "runtime/bin/sw-install",
            ".github/workflows/build.yml",
        ):
            content = (PROJECT_ROOT / relative_path).read_text(encoding="utf-8")
            if relative_path == ".github/workflows/build.yml":
                self.assertIn("test ! -e /usr/local/lib/sw-runtime/patch_win32u.pl", content)
            else:
                self.assertNotIn("patch_win32u.pl", content)

    def test_wine_derived_patches_have_separate_license_notice(self) -> None:
        notice = (PATCH_ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("GNU Lesser General Public License", notice)
        self.assertIn("Wine-derived patches", notice)


if __name__ == "__main__":
    unittest.main()

class WineFailureTests(unittest.TestCase):
    def test_middle_patch_failure_aborts_build(self):
        recipe = (RUNTIME_ROOT / "Dockerfile").read_text()
        loop = recipe[recipe.index("for wine_patch in"):recipe.index("done &&", recipe.index("for wine_patch in"))] + "done && exit 0"
        with tempfile.TemporaryDirectory() as directory:
            for i in range(3):
                Path(directory, f"{i}.patch").write_text(str(i) + "\n")
            for stage in ("dry", "apply"):
                script = """
patch() {
    read number
    case "$*" in *--dry-run*) phase=dry;; *) phase=apply;; esac
    [ "$number:$phase" != "1:%s" ]
}
""" % stage + loop.replace("/patches/", "./")
                self.assertEqual(1, subprocess.run(["sh", "-c", script], cwd=directory).returncode)

    def test_template_survives_failed_or_incomplete_copy(self):
        script = (RUNTIME_ROOT / "init_wineprefix.sh").read_text()
        function = script[script.index("merge_template()"):script.index("merge_template /opt")]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory, "source")
            source.mkdir()
            (source / "core.dll").write_text("dll")
            Path(directory, "target").mkdir()
            for status in (1, 0):
                result = subprocess.run(["bash", "-ec", function + f"cp() {{ return {status}; }}\nmerge_template source target"],
                                        cwd=directory, capture_output=True)
                self.assertNotEqual(0, result.returncode)
                self.assertEqual("dll", (source / "core.dll").read_text())
