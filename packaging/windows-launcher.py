"""Start Cutline's Qt window on Windows with its bundled DLLs and tools."""
import os
from pathlib import Path
import sys

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root))
binary_dir = root / "native" / "bin"
os.add_dll_directory(str(binary_dir))
os.environ["PATH"] = str(binary_dir) + os.pathsep + os.environ.get("PATH", "")
os.environ["CUTLINE_LIBUSB"] = str(binary_dir / "libusb-1.0.dll")
os.environ.setdefault("CUTLINE_CONFIG", str(
    Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Cutline"))
if (root / "debug-build.json").is_file():
    os.environ.setdefault("CUTLINE_DEBUG", "1")
    os.environ.setdefault("CUTLINE_DEBUG_BUILD", "1")

from cutline.cli import main  # noqa: E402

raise SystemExit(main(sys.argv[1:] or ["gui", "--frontend", "qt"]))
