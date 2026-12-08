"""Linux USB permission (udev) rules and guided setup."""

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys

from . import graphtec

RULES_FILENAME = "70-cutline.rules"
SYSTEM_RULES_PATH = Path("/etc/udev/rules.d") / RULES_FILENAME
PACKAGE_RULES_PATH = Path("/usr/lib/udev/rules.d") / RULES_FILENAME

BLOCKED_STATUS_TEXT = "USB access blocked by Linux permissions."
MANUAL_DIALOG_TITLE = "USB Access"
MANUAL_DIALOG_BODY = (
    "Linux blocks USB access to cutters until a permission rule is installed. "
    "Run this command once in a terminal, then reconnect the cutter if needed."
)


@dataclass(frozen=True)
class InstallResult:
    status: str   # "installed", "cancelled", or "error"
    message: str


def known_usb_ids() -> dict[int, tuple[int, ...]]:
    """Return every known Silhouette/Graphtec vendor -> sorted product IDs."""
    from . import cutters

    by_vendor: dict[int, set[int]] = {}
    for device in graphtec.DEVICES:
        by_vendor.setdefault(device.vendor_id, set()).add(device.product_id)
    for _, ids in cutters.LEGACY.values():
        for vendor_id, product_id in ids:
            by_vendor.setdefault(vendor_id, set()).add(product_id)
    return {vendor: tuple(sorted(products)) for vendor, products in sorted(by_vendor.items())}


def udev_rules_text() -> str:
    """Render udev rules granting local desktop users (uaccess) access to known cutters."""
    lines = []
    for vendor_id, product_ids in known_usb_ids().items():
        products = "|".join(f"{pid:04x}" for pid in product_ids)
        lines.append(
            f'SUBSYSTEM=="usb", ENV{{DEVTYPE}}=="usb_device", '
            f'ATTR{{idVendor}}=="{vendor_id:04x}", ATTR{{idProduct}}=="{products}", '
            f'TAG+="uaccess"'
        )
    return "\n".join(lines) + "\n"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def in_flatpak() -> bool:
    return Path("/.flatpak-info").exists()


def can_install_via_pkexec() -> bool:
    return is_linux() and not in_flatpak() and shutil.which("pkexec") is not None


def action_label() -> str:
    return "Grant USB Access…" if can_install_via_pkexec() else "Set Up USB Access…"


def rules_installed() -> bool:
    """Return True if a system or distro-packaged rule file covers every known cutter."""
    expected_lines = [line for line in udev_rules_text().splitlines() if line.strip()]
    for path in (SYSTEM_RULES_PATH, PACKAGE_RULES_PATH):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if all(line in text for line in expected_lines):
            return True
    return False


def _trigger_commands(*, sudo: bool = False) -> list[str]:
    prefix = "sudo " if sudo else ""
    return [
        f"{prefix}udevadm trigger --subsystem-match=usb --attr-match=idVendor={vendor_id:04x}"
        for vendor_id in known_usb_ids()
    ]


def manual_setup_command() -> str:
    """Return a self-contained terminal command to install and apply the udev rules."""
    rules = udev_rules_text().rstrip("\n")
    triggers = " && ".join(_trigger_commands(sudo=True))
    return (
        f"sudo tee {SYSTEM_RULES_PATH} >/dev/null <<'EOF'\n"
        f"{rules}\n"
        f"EOF\n"
        f"sudo udevadm control --reload-rules && {triggers}"
    )


def _install_script() -> str:
    triggers = "\n".join(f"{cmd} || true" for cmd in _trigger_commands(sudo=False))
    return (
        f"install -Dm644 /dev/stdin {SYSTEM_RULES_PATH}\n"
        f"udevadm control --reload-rules\n"
        f"{triggers}\n"
    )


def install_udev_rules(*, method: str = "auto") -> InstallResult:
    """Install /etc/udev/rules.d/70-cutline.rules and reload udev."""
    if not is_linux():
        return InstallResult("error", "Linux USB rules are only used on Linux.")
    if in_flatpak():
        return InstallResult(
            "error",
            "Flatpak cannot install system USB rules directly. Run the setup command in a terminal.",
        )

    script = _install_script()
    rules_bytes = udev_rules_text().encode("utf-8")
    is_root = hasattr(os, "geteuid") and os.geteuid() == 0

    elevator: str | None
    if is_root:
        elevator = None
        argv = ["/bin/sh", "-eu", "-c", script]
    elif method == "pkexec":
        if shutil.which("pkexec") is None:
            return InstallResult("error", "pkexec is not available on this system.")
        elevator = "pkexec"
        argv = ["pkexec", "/bin/sh", "-eu", "-c", script]
    elif method == "sudo":
        if shutil.which("sudo") is None:
            return InstallResult("error", "sudo is not available on this system.")
        elevator = "sudo"
        argv = ["sudo", "/bin/sh", "-eu", "-c", script]
    elif method == "auto":
        if shutil.which("pkexec") is not None:
            elevator = "pkexec"
            argv = ["pkexec", "/bin/sh", "-eu", "-c", script]
        elif shutil.which("sudo") is not None:
            elevator = "sudo"
            argv = ["sudo", "/bin/sh", "-eu", "-c", script]
        else:
            return InstallResult("error", "Neither pkexec nor sudo is available to install USB rules.")
    else:
        raise ValueError(f"Unknown USB setup method: {method!r}")

    try:
        completed = subprocess.run(
            argv,
            input=rules_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE if elevator != "sudo" else None,
            check=False,
        )
    except OSError as exc:
        return InstallResult("error", f"Could not start USB setup: {exc}")

    if completed.returncode == 0:
        return InstallResult(
            "installed",
            "USB access granted. Reconnect the cutter if it still does not respond.",
        )
    if elevator == "pkexec" and completed.returncode == 126:
        return InstallResult("cancelled", "USB access setup was cancelled.")
    detail = ""
    if completed.stderr:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
    if detail:
        return InstallResult("error", f"Could not install USB rules: {detail}")
    return InstallResult("error", f"Could not install USB rules (exit code {completed.returncode}).")
