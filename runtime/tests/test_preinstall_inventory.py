"""Exercise the same isolated inventory gate used before caching preinstall."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class PreinstallInventoryTests(unittest.TestCase):
    def test_incomplete_toolbox_rejected_without_launching_cad(self):
        recipe = (ROOT / "preinstall/Dockerfile").read_text()
        self.assertIn("--inventory-only --require-toolbox", recipe)
        self.assertLess(recipe.index("--inventory-only"), recipe.index("from=solidworks-fonts"))
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp)
            data = prefix / "drive_c" / "SWData"
            (prefix / "dosdevices").mkdir()
            (prefix / "dosdevices/c:").symlink_to("../drive_c")
            (prefix / "system.reg").write_text(
                r"[Software\\SolidWorks\\SOLIDWORKS 2025\\General]" + "\n"
                r'"Toolbox Data Location"="C:\\SWData"' + "\n")
            model = data / "browser/GB/bolt.SLDPRT"
            model.parent.mkdir(parents=True)
            database = data / "lang/english/swbrowser.sldedb"
            database.parent.mkdir(parents=True)
            database.write_bytes(b"db")
            (data / "ToolboxStandards.xml").write_text(
                "<ToolboxStandards><Standard><Name>GB</Name><Source>GB.zip</Source>"
                "<Install>yes</Install></Standard></ToolboxStandards>")
            index = data / "browser/ToolboxFiles.index"
            for stage, expected in (("missing-index", 1), ("missing-model", 1), ("complete", 0)):
                result = subprocess.run([
                    sys.executable, "-I", str(ROOT / "swcli/SWCLI/scripts/ci/verify-toolbox.py"),
                    "--inventory-only", "--require-toolbox", "--wine-prefix", tmp,
                    "--output-dir", str(prefix / stage),
                ], capture_output=True, text=True)
                self.assertEqual(result.returncode, expected, result.stderr)
                if stage == "missing-index":
                    index.write_bytes(b"index")
                elif stage == "missing-model":
                    model.write_bytes(b"part")
