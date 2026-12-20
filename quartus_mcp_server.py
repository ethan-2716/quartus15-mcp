from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from datetime import date
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP


APP_NAME = "quartus15"
SERVER_DIR = Path(__file__).resolve().parent

def _first_existing_dir(candidates: list[Path]) -> Path | None:
    for candidate in candidates:
        try:
            if candidate.is_dir():
                return candidate.resolve()
        except OSError:
            continue
    return None


def _discover_quartus_bin() -> Path:
    explicit = os.environ.get("QUARTUS_BIN", "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()

    candidates: list[Path] = []
    root = os.environ.get("QUARTUS_ROOTDIR", "").strip()
    if root:
        candidates.append(Path(root).expanduser() / "bin64")

    for executable in ("quartus_sh.exe", "quartus.exe"):
        found = shutil.which(executable)
        if found:
            candidates.append(Path(found).parent)

    install_roots = (
        Path(r"C:\intelFPGA_lite\15.0\quartus"),
        Path(r"C:\intelFPGA\15.0\quartus"),
    )
    candidates.extend(root_path / "bin64" for root_path in install_roots)

    discovered = _first_existing_dir(candidates)
    if discovered:
        return discovered
    if root:
        return (Path(root).expanduser() / "bin64").resolve()
    return install_roots[0].resolve() / "bin64"


def _discover_modelsim_bin(quartus_bin: Path) -> Path:
    explicit = os.environ.get("MODELSIM_BIN", "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()

    candidates: list[Path] = []
    found = shutil.which("vsim.exe")
    if found:
        candidates.append(Path(found).parent)

    install_root = quartus_bin.resolve().parent.parent
    candidates.append(install_root / "modelsim_ase" / "win32aloem")
    candidates.extend(
        (
            Path(r"C:\intelFPGA_lite\15.0\modelsim_ase\win32aloem"),
            Path(r"C:\intelFPGA\15.0\modelsim_ase\win32aloem"),
        )
    )
    return _first_existing_dir(candidates) or candidates[-2]


QUARTUS_BIN = _discover_quartus_bin()
_quartus_root_override = os.environ.get("QUARTUS_ROOTDIR", "").strip()
QUARTUS_ROOTDIR = (
    Path(_quartus_root_override).expanduser().resolve()
    if _quartus_root_override
    else QUARTUS_BIN.parent.resolve()
)
MODELSIM_BIN = _discover_modelsim_bin(QUARTUS_BIN)

ALLOWED_SOURCE_SUFFIXES = {
    ".v",
    ".sv",
    ".vh",
    ".svh",
    ".vhd",
    ".vhdl",
    ".qsf",
    ".qpf",
    ".sdc",
    ".tcl",
    ".vwf",
    ".vht",
    ".do",
}

SOURCE_TYPES = {
    ".v": "VERILOG_FILE",
    ".sv": "VERILOG_FILE",
    ".vh": "VERILOG_INCLUDE_FILE",
    ".svh": "VERILOG_INCLUDE_FILE",
    ".vhd": "VHDL_FILE",
    ".vhdl": "VHDL_FILE",
    ".sdc": "SDC_FILE",
    ".tcl": "SOURCE_TCL_SCRIPT_FILE",
    ".vwf": "VWF_FILE",
}

mcp = FastMCP(APP_NAME)


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _tail(text: str, limit: int = 30000) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return f"[output truncated to last {limit} characters]\n{text[-limit:]}"


def _env() -> dict[str, str]:
    env = os.environ.copy()
    path_parts = [str(QUARTUS_BIN), str(MODELSIM_BIN)]
    if env.get("PATH"):
        path_parts.append(env["PATH"])
    env["PATH"] = os.pathsep.join(path_parts)
    env["QUARTUS_ROOTDIR"] = str(QUARTUS_ROOTDIR)
    env["QUARTUS_ROOTDIR_OVERRIDE"] = str(QUARTUS_ROOTDIR)
    return env


def _run(
    args: list[str],
    *,
    cwd: Path,
    timeout_sec: int,
) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            args,
            cwd=str(cwd),
            env=_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_sec,
            check=False,
        )
        stdout = _decode(completed.stdout)
        stderr = _decode(completed.stderr)
        return {
            "ok": completed.returncode == 0,
            "exit_code": completed.returncode,
            "duration_sec": round(time.perf_counter() - started, 3),
            "command": args,
            "cwd": str(cwd),
            "stdout": _tail(stdout),
            "stderr": _tail(stderr),
        }
    except subprocess.TimeoutExpired as exc:
        stdout = _decode(exc.stdout or b"")
        stderr = _decode(exc.stderr or b"")
        return {
            "ok": False,
            "exit_code": None,
            "timed_out": True,
            "timeout_sec": timeout_sec,
            "duration_sec": round(time.perf_counter() - started, 3),
            "command": args,
            "cwd": str(cwd),
            "stdout": _tail(stdout),
            "stderr": _tail(stderr),
        }
    except OSError as exc:
        return {
            "ok": False,
            "exit_code": None,
            "duration_sec": round(time.perf_counter() - started, 3),
            "command": args,
            "cwd": str(cwd),
            "error": str(exc),
        }


def _tool(name: str) -> Path:
    candidate = QUARTUS_BIN / name
    if not candidate.exists() and name.lower().startswith(
        ("vlib", "vlog", "vcom", "vsim")
    ):
        candidate = MODELSIM_BIN / name
    return candidate


def _force_foreground(hwnd: int) -> None:
    try:
        import win32api
        import win32gui
        import win32process

        foreground = win32gui.GetForegroundWindow()
        current_thread = win32api.GetCurrentThreadId()
        foreground_thread = win32process.GetWindowThreadProcessId(foreground)[0]
        attached = current_thread != foreground_thread
        if attached:
            win32gui.AttachThreadInput(current_thread, foreground_thread, True)
        win32gui.BringWindowToTop(hwnd)
        win32gui.SetForegroundWindow(hwnd)
        win32gui.SetFocus(hwnd)
        if attached:
            win32gui.AttachThreadInput(current_thread, foreground_thread, False)
    except Exception:
        pass


def _resolve_project(project_dir: str) -> tuple[Path, Path]:
    path = Path(project_dir).expanduser().resolve()
    if not path.exists():
        raise ValueError(f"Project directory does not exist: {path}")
    if path.is_file():
        if path.suffix.lower() != ".qpf":
            raise ValueError(f"Expected a .qpf file or project directory: {path}")
        return path.parent, path
    qpf_files = sorted(path.glob("*.qpf"))
    if not qpf_files:
        raise ValueError(f"No .qpf project file found in: {path}")
    if len(qpf_files) > 1:
        names = ", ".join(item.name for item in qpf_files)
        raise ValueError(
            f"Multiple .qpf files found in {path}; pass the project directory "
            f"containing exactly one project, or create a dedicated project. Found: {names}"
        )
    return path, qpf_files[0]


def _resolve_file(root: Path, relative_path: str, create: bool = False) -> Path:
    target = (root / relative_path).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"Path escapes the project directory: {relative_path}") from exc
    if not create and not target.exists():
        raise ValueError(f"File does not exist: {target}")
    return target


def _normalize_slashes(path: Path) -> str:
    return path.resolve().as_posix()


def _qsf_update_assignment(
    qsf_path: Path,
    assignment_name: str,
    value: str,
    *,
    remove_existing: bool = True,
) -> None:
    lines = qsf_path.read_text(encoding="utf-8-sig").splitlines()
    new_line = f'set_global_assignment -name {assignment_name} "{value}"'
    if remove_existing:
        pattern = re.compile(
            rf"^\s*set_global_assignment\s+-name\s+{re.escape(assignment_name)}\b",
            re.IGNORECASE,
        )
        lines = [line for line in lines if not pattern.match(line)]
    if new_line not in lines:
        lines.append(new_line)
    qsf_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _qsf_append_line(qsf_path: Path, line: str) -> None:
    content = qsf_path.read_text(encoding="utf-8-sig").splitlines()
    if line not in content:
        content.append(line)
    qsf_path.write_text("\n".join(content).rstrip() + "\n", encoding="utf-8")


def _project_assignments(qsf_path: Path) -> dict[str, list[str]]:
    assignments: dict[str, list[str]] = {}
    pattern = re.compile(
        r'^\s*set_global_assignment\s+-name\s+(\S+)\s+"?([^"\r\n]+)"?',
        re.IGNORECASE,
    )
    for line in qsf_path.read_text(encoding="utf-8-sig").splitlines():
        match = pattern.match(line)
        if match:
            assignments.setdefault(match.group(1).upper(), []).append(match.group(2).strip())
    return assignments


def _location_assignments(qsf_path: Path) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    pattern = re.compile(
        r'^\s*set_location_assignment\s+(\S+)\s+-to\s+"?([^"\r\n]+?)"?\s*$',
        re.IGNORECASE,
    )
    for line in qsf_path.read_text(encoding="utf-8-sig").splitlines():
        match = pattern.match(line)
        if match:
            results.append({"pin": match.group(1), "signal": match.group(2).strip()})
    return results


def _diagnostics(text: str, limit: int = 100) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    pattern = re.compile(
        r"(?P<severity>Error|Warning|Critical Warning)\s*(?:\([^)]+\))?\s*:\s*"
        r"(?P<message>.+?)(?=(?:Error|Warning|Critical Warning)\s*(?:\([^)]+\))?\s*:|$)",
        re.IGNORECASE | re.DOTALL,
    )
    for match in pattern.finditer(text):
        message = re.sub(r"\s+", " ", match.group("message")).strip()
        if len(message) > 1000:
            message = message[:1000] + "..."
        results.append(
            {
                "severity": match.group("severity").title(),
                "message": message,
            }
        )
        if len(results) >= limit:
            break
    return results


def _artifact_list(root: Path, suffixes: set[str], limit: int = 100) -> list[str]:
    artifacts: list[tuple[float, Path]] = []
    for suffix in suffixes:
        for path in root.rglob(f"*{suffix}"):
            if any(part.lower() in {".quartus_mcp", "work", "__pycache__"} for part in path.parts):
                continue
            if path.is_file():
                artifacts.append((path.stat().st_mtime, path))
    artifacts.sort(reverse=True)
    return [str(path) for _, path in artifacts[:limit]]


def _extract_balanced_block(text: str, start: int) -> str:
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    raise ValueError("Unbalanced parentheses in Quartus symbol file")


def _parse_symbol_file(bsf_path: Path) -> tuple[str, int, int, list[dict[str, Any]]]:
    text = bsf_path.read_text(encoding="utf-8-sig")
    start = text.find("(symbol")
    if start < 0:
        raise ValueError(f"No symbol definition found in {bsf_path}")
    symbol = _extract_balanced_block(text, start)
    rect_match = re.search(
        r"\(symbol\s*\(rect\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\)",
        symbol,
        re.DOTALL,
    )
    if not rect_match:
        raise ValueError(f"No symbol rectangle found in {bsf_path}")
    x1, y1, x2, y2 = (int(value) for value in rect_match.groups())
    width, height = x2 - x1, y2 - y1
    ports: list[dict[str, Any]] = []
    port_pattern = re.compile(
        r'\(port\s*\(pt\s+(-?\d+)\s+(-?\d+)\)\s*\((input|output|bidir)\)'
        r'\s*\(text\s+"([^"]+)"',
        re.DOTALL,
    )
    for match in port_pattern.finditer(symbol):
        ports.append(
            {
                "x": int(match.group(1)),
                "y": int(match.group(2)),
                "direction": match.group(3),
                "name": match.group(4),
            }
        )
    return symbol, width, height, ports


def _scale_bdf_coordinates(block: str, scale: int) -> str:
    def replace(match: re.Match[str]) -> str:
        command = match.group(1)
        values = [int(match.group(index)) for index in range(2, 6) if match.group(index)]
        scaled = [str(value * scale) for value in values]
        return f"({command} {' '.join(scaled)})"

    return re.sub(
        r"\((pt|rect)\s+(-?\d+)\s+(-?\d+)(?:\s+(-?\d+)\s+(-?\d+))?\)",
        replace,
        block,
    )


def _bdf_input_pin(name: str, y: int, scale: int = 1) -> str:
    width = 176 * scale
    height = 16 * scale
    point_x = 168 * scale
    point_y = 8 * scale
    left = 32
    top = y - height // 2
    right = left + width
    text_size = max(8, 6 * scale)
    return f"""(pin
\t(input)
\t(rect {left} {top} {right} {top + height})
\t(text "INPUT" (rect {133 * scale} 0 {161 * scale} {10 * scale})(font "Arial" (font_size {text_size})))
\t(text "{name}" (rect {5 * scale} 0 {38 * scale} {12 * scale})(font "Arial" (font_size {text_size})))
\t(pt {point_x} {point_y})
\t(drawing
\t\t(line (pt {92 * scale} {12 * scale})(pt {117 * scale} {12 * scale})(line_width 1))
\t\t(line (pt {92 * scale} {4 * scale})(pt {117 * scale} {4 * scale})(line_width 1))
\t\t(line (pt {121 * scale} {8 * scale})(pt {168 * scale} {8 * scale})(line_width 1))
\t\t(line (pt {92 * scale} {12 * scale})(pt {92 * scale} {4 * scale})(line_width 1))
\t\t(line (pt {117 * scale} {4 * scale})(pt {121 * scale} {8 * scale})(line_width 1))
\t\t(line (pt {117 * scale} {12 * scale})(pt {121 * scale} {8 * scale})(line_width 1))
\t)
\t(text "VCC" (rect {136 * scale} {7 * scale} {156 * scale} {17 * scale})(font "Arial" (font_size {text_size})))
)"""


def _bdf_output_pin(name: str, x: int, y: int, scale: int = 1) -> str:
    width = 176
    height = 16 * scale
    top = y - height // 2
    point_y = 8 * scale
    text_size = max(8, 6 * scale)
    return f"""(pin
\t(output)
\t(rect {x} {top} {x + width} {top + height})
\t(text "OUTPUT" (rect {scale} 0 {39 * scale} {10 * scale})(font "Arial" (font_size {text_size})))
\t(text "{name}" (rect {90 * scale} 0 {98 * scale} {12 * scale})(font "Arial" (font_size {text_size})))
\t(pt 0 {point_y})
\t(drawing
\t\t(line (pt 0 {8 * scale})(pt {52 * scale} {8 * scale})(line_width 1))
\t\t(line (pt {52 * scale} {4 * scale})(pt {78 * scale} {4 * scale})(line_width 1))
\t\t(line (pt {52 * scale} {12 * scale})(pt {78 * scale} {12 * scale})(line_width 1))
\t\t(line (pt {52 * scale} {12 * scale})(pt {52 * scale} {4 * scale})(line_width 1))
\t\t(line (pt {78 * scale} {4 * scale})(pt {82 * scale} {8 * scale})(line_width 1))
\t\t(line (pt {82 * scale} {8 * scale})(pt {78 * scale} {12 * scale})(line_width 1))
\t\t(line (pt {78 * scale} {12 * scale})(pt {82 * scale} {8 * scale})(line_width 1))
\t)
)"""


def _build_bdf_for_symbol(bsf_path: Path, scale: int = 1) -> str:
    if scale < 1 or scale > 4:
        raise ValueError("BDF scale must be between 1 and 4")
    symbol, width, height, ports = _parse_symbol_file(bsf_path)
    if not ports:
        raise ValueError(f"No ports found in symbol file {bsf_path}")
    symbol = _scale_bdf_coordinates(symbol, scale)
    origin_x, origin_y = 384 if scale >= 2 else 304, 64
    symbol = re.sub(
        r"\(symbol\s*\(rect\s+-?\d+\s+-?\d+\s+-?\d+\s+-?\d+\)",
        (
            f"(symbol\n\t(rect {origin_x} {origin_y} "
            f"{origin_x + width * scale} {origin_y + height * scale})"
        ),
        symbol,
        count=1,
        flags=re.DOTALL,
    )
    blocks: list[str] = ["(header \"graphic\" (version \"1.3\"))"]
    connectors: list[str] = []
    for port in ports:
        x = origin_x + port["x"] * scale
        y = origin_y + port["y"] * scale
        if port["direction"] == "input":
            blocks.append(_bdf_input_pin(port["name"], y, scale))
            if "[" in port["name"]:
                connectors.append(
                    f"(connector\n\t(pt {32 + 168 * scale} {y})\n\t(pt {x} {y})\n\t(bus)\n)"
                )
            else:
                connectors.append(
                    f"(connector (pt {32 + 168 * scale} {y})(pt {x} {y}))"
                )
        elif port["direction"] == "output":
            pin_x = origin_x + width * scale + (32 if scale >= 2 else 128)
            blocks.append(_bdf_output_pin(port["name"], pin_x, y, scale))
            if "[" in port["name"]:
                connectors.append(
                    f"(connector\n\t(pt {x} {y})\n\t(pt {pin_x} {y})\n\t(bus)\n)"
                )
            else:
                connectors.append(f"(connector (pt {x} {y})(pt {pin_x} {y}))")
    blocks.append(symbol)
    blocks.extend(connectors)
    return "\n".join(blocks) + "\n"


@mcp.tool()
def detect_environment() -> dict[str, Any]:
    """Detect the Quartus and ModelSim executables configured for this MCP server."""
    result = _run([str(_tool("quartus_sh.exe")), "--version"], cwd=SERVER_DIR, timeout_sec=60)
    versions: dict[str, Any] = {}
    tools: dict[str, str | None] = {}
    for name in (
        "quartus_sh.exe",
        "quartus_map.exe",
        "quartus_fit.exe",
        "quartus_asm.exe",
        "quartus_sta.exe",
        "quartus_pgm.exe",
        "quartus_cpf.exe",
        "vlib.exe",
        "vlog.exe",
        "vcom.exe",
        "vsim.exe",
    ):
        path = _tool(name)
        tools[name] = str(path) if path.exists() else None
    if _tool("vsim.exe").exists():
        versions["modelsim"] = _run(
            [str(_tool("vsim.exe")), "-version"], cwd=SERVER_DIR, timeout_sec=60
        )
    return {
        "ok": result["ok"],
        "quartus_bin": str(QUARTUS_BIN),
        "quartus_rootdir": str(QUARTUS_ROOTDIR),
        "modelsim_bin": str(MODELSIM_BIN),
        "tools": tools,
        "quartus_version": result,
        "modelsim_version": versions.get("modelsim"),
    }


@mcp.tool()
def create_project(
    project_dir: str,
    project_name: str,
    top_level_entity: str,
    family: str | None = None,
    device: str | None = None,
) -> dict[str, Any]:
    """Create a Quartus 15 .qpf/.qsf project. Existing project files are never overwritten."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", project_name):
        raise ValueError("project_name must start with a letter/underscore and contain only ASCII")
    root = Path(project_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    qpf = root / f"{project_name}.qpf"
    qsf = root / f"{project_name}.qsf"
    if qpf.exists() or qsf.exists():
        raise ValueError(f"Project files already exist in {root}; use get_project_info instead")
    qpf.write_text(
        "\n".join(
            [
                f'QUARTUS_VERSION = "15.0"',
                f'DATE = "{date.today().strftime("%Y-%m-%d")}"',
                f'PROJECT_REVISION = "{project_name}"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    lines = []
    if family:
        lines.append(f'set_global_assignment -name FAMILY "{family}"')
    if device:
        lines.append(f'set_global_assignment -name DEVICE "{device}"')
    lines.append(f'set_global_assignment -name TOP_LEVEL_ENTITY "{top_level_entity}"')
    qsf.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "ok": True,
        "qpf": str(qpf),
        "qsf": str(qsf),
        "project_name": project_name,
        "top_level_entity": top_level_entity,
        "family": family,
        "device": device,
    }


@mcp.tool()
def get_project_info(project_dir: str) -> dict[str, Any]:
    """Read a Quartus project's device, family, top level, source files, and pin assignments."""
    root, qpf = _resolve_project(project_dir)
    qsf = qpf.with_suffix(".qsf")
    if not qsf.exists():
        raise ValueError(f"Missing assignment file: {qsf}")
    assignments = _project_assignments(qsf)
    qpf_text = qpf.read_text(encoding="utf-8-sig")
    revision = re.search(r'PROJECT_REVISION\s*=\s*"([^"]+)"', qpf_text)
    return {
        "ok": True,
        "project_dir": str(root),
        "qpf": str(qpf),
        "qsf": str(qsf),
        "revision": revision.group(1) if revision else None,
        "family": (assignments.get("FAMILY") or [None])[-1],
        "device": (assignments.get("DEVICE") or [None])[-1],
        "top_level_entity": (assignments.get("TOP_LEVEL_ENTITY") or [None])[-1],
        "source_files": {
            key: assignments.get(key, [])
            for key in (
                "VERILOG_FILE",
                "VHDL_FILE",
                "VERILOG_INCLUDE_FILE",
                "SDC_FILE",
                "SOURCE_TCL_SCRIPT_FILE",
            )
        },
        "pin_assignments": _location_assignments(qsf),
    }


@mcp.tool()
def read_project_file(project_dir: str, relative_path: str, max_chars: int = 100000) -> dict[str, Any]:
    """Read a text source or assignment file inside a Quartus project directory."""
    root, _ = _resolve_project(project_dir)
    target = _resolve_file(root, relative_path)
    if target.suffix.lower() not in ALLOWED_SOURCE_SUFFIXES:
        raise ValueError(f"Unsupported text file type: {target.suffix}")
    text = target.read_text(encoding="utf-8-sig", errors="replace")
    return {
        "ok": True,
        "path": str(target),
        "truncated": len(text) > max_chars,
        "content": text[:max_chars],
    }


@mcp.tool()
def write_project_file(project_dir: str, relative_path: str, content: str) -> dict[str, Any]:
    """Create or replace a text source file inside a Quartus project directory."""
    root, _ = _resolve_project(project_dir)
    target = _resolve_file(root, relative_path, create=True)
    if target.suffix.lower() not in ALLOWED_SOURCE_SUFFIXES:
        raise ValueError(f"Unsupported text file type: {target.suffix}")
    if len(content.encode("utf-8")) > 4 * 1024 * 1024:
        raise ValueError("File content exceeds the 4 MiB limit")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {"ok": True, "path": str(target), "bytes": target.stat().st_size}


@mcp.tool()
def add_source_file(
    project_dir: str,
    relative_path: str,
    file_type: str | None = None,
    set_as_top: bool = False,
) -> dict[str, Any]:
    """Register a source file in the .qsf and optionally set it as the top-level entity."""
    root, qpf = _resolve_project(project_dir)
    source = _resolve_file(root, relative_path)
    inferred_type = SOURCE_TYPES.get(source.suffix.lower())
    selected_type = (file_type or inferred_type or "").upper()
    if not selected_type:
        raise ValueError(f"Cannot infer Quartus file type for: {source}")
    qsf = qpf.with_suffix(".qsf")
    _qsf_append_line(
        qsf, f'set_global_assignment -name {selected_type} "{_normalize_slashes(source)}"'
    )
    if set_as_top:
        _qsf_update_assignment(qsf, "TOP_LEVEL_ENTITY", source.stem)
    return {
        "ok": True,
        "qsf": str(qsf),
        "source": str(source),
        "file_type": selected_type,
        "set_as_top": set_as_top,
    }


@mcp.tool()
def set_project_configuration(
    project_dir: str,
    top_level_entity: str | None = None,
    family: str | None = None,
    device: str | None = None,
) -> dict[str, Any]:
    """Update the project's top level, FPGA family, or exact device part number."""
    _, qpf = _resolve_project(project_dir)
    qsf = qpf.with_suffix(".qsf")
    updated: dict[str, str] = {}
    if top_level_entity:
        _qsf_update_assignment(qsf, "TOP_LEVEL_ENTITY", top_level_entity)
        updated["TOP_LEVEL_ENTITY"] = top_level_entity
    if family:
        _qsf_update_assignment(qsf, "FAMILY", family)
        updated["FAMILY"] = family
    if device:
        _qsf_update_assignment(qsf, "DEVICE", device)
        updated["DEVICE"] = device
    if not updated:
        raise ValueError("Provide at least one of top_level_entity, family, or device")
    return {"ok": True, "qsf": str(qsf), "updated": updated}


@mcp.tool()
def set_pin_assignments(project_dir: str, assignments: dict[str, str]) -> dict[str, Any]:
    """Write signal-to-pin assignments such as {"clk": "PIN_E1", "led": "PIN_A2"}."""
    _, qpf = _resolve_project(project_dir)
    qsf = qpf.with_suffix(".qsf")
    lines = qsf.read_text(encoding="utf-8-sig").splitlines()
    for signal, pin in assignments.items():
        if not re.fullmatch(r"[A-Za-z0-9_\[\]\.]+", signal):
            raise ValueError(f"Invalid signal name: {signal}")
        if not re.fullmatch(r"PIN_[A-Za-z0-9_]+", pin):
            raise ValueError(f"Invalid pin name: {pin}")
        signal_pattern = re.escape(signal)
        remove = re.compile(
            rf'^\s*set_location_assignment\s+\S+\s+-to\s+"?{signal_pattern}"?\s*$',
            re.IGNORECASE,
        )
        lines = [line for line in lines if not remove.match(line)]
        lines.append(f"set_location_assignment {pin} -to {signal}")
    qsf.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return {"ok": True, "qsf": str(qsf), "assignments": assignments}


@mcp.tool()
def compile_project(
    project_dir: str,
    flow: str = "full",
    timeout_sec: int = 1200,
) -> dict[str, Any]:
    """Compile a project. flow is full, analysis, map, fit, asm, or sta."""
    root, qpf = _resolve_project(project_dir)
    revision = qpf.stem
    selected = flow.lower()
    if selected == "full":
        args = [str(_tool("quartus_sh.exe")), "--flow", "compile", revision]
    elif selected == "analysis":
        args = [
            str(_tool("quartus_map.exe")),
            "--analysis_and_elaboration",
            revision,
        ]
    elif selected == "map":
        args = [str(_tool("quartus_map.exe")), revision]
    elif selected == "fit":
        args = [str(_tool("quartus_fit.exe")), revision]
    elif selected == "asm":
        args = [str(_tool("quartus_asm.exe")), revision]
    elif selected == "sta":
        args = [str(_tool("quartus_sta.exe")), revision]
    else:
        raise ValueError("flow must be one of: full, analysis, map, fit, asm, sta")
    result = _run(args, cwd=root, timeout_sec=max(10, timeout_sec))
    combined = "\n".join([result.get("stdout", ""), result.get("stderr", "")])
    result["diagnostics"] = _diagnostics(combined)
    result["artifacts"] = _artifact_list(
        root,
        {
            ".sof",
            ".pof",
            ".rbf",
            ".jic",
            ".rpt",
            ".summary",
            ".sta",
            ".log",
        },
        limit=60,
    )
    return result


@mcp.tool()
def read_project_reports(
    project_dir: str,
    max_chars_per_file: int = 30000,
    max_files: int = 8,
) -> dict[str, Any]:
    """Read recent Quartus report and log files, extracting errors and warnings."""
    root, _ = _resolve_project(project_dir)
    candidates = _artifact_list(
        root,
        {".rpt", ".summary", ".log", ".sta"},
        limit=max(1, max_files),
    )
    reports = []
    for path_str in candidates:
        path = Path(path_str)
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        reports.append(
            {
                "path": str(path),
                "modified": path.stat().st_mtime,
                "truncated": len(text) > max_chars_per_file,
                "diagnostics": _diagnostics(text, limit=50),
                "content": _tail(text, max_chars_per_file),
            }
        )
    return {"ok": True, "reports": reports}


@mcp.tool()
def list_project_artifacts(project_dir: str) -> dict[str, Any]:
    """List compiled bitstreams, reports, simulations, and waveform files."""
    root, _ = _resolve_project(project_dir)
    return {
        "ok": True,
        "project_dir": str(root),
        "artifacts": _artifact_list(
            root,
            {
                ".sof",
                ".pof",
                ".rbf",
                ".jic",
                ".rpt",
                ".summary",
                ".sta",
                ".log",
                ".vcd",
                ".wlf",
            },
        ),
    }


@mcp.tool()
def generate_symbol_file(
    project_dir: str,
    relative_path: str,
    timeout_sec: int = 300,
) -> dict[str, Any]:
    """Generate a Quartus .bsf block symbol for a Verilog or VHDL design file."""
    root, _ = _resolve_project(project_dir)
    source = _resolve_file(root, relative_path)
    result = _run(
        [str(_tool("quartus_map.exe")), f"--generate_symbol={source}"],
        cwd=root,
        timeout_sec=max(10, timeout_sec),
    )
    symbol = source.with_suffix(".bsf")
    result["source"] = str(source)
    result["symbol_file"] = str(symbol) if symbol.exists() else None
    return result


@mcp.tool()
def create_schematic_from_symbol(
    project_dir: str,
    source_file: str = "top.v",
    output_file: str = "schematic_generated.bdf",
    scale: int = 1,
    timeout_sec: int = 300,
) -> dict[str, Any]:
    """Create and validate a top-level BDF with pins connected to an HDL symbol."""
    root, _ = _resolve_project(project_dir)
    source = _resolve_file(root, source_file)
    symbol_result = generate_symbol_file(project_dir, source_file, timeout_sec)
    symbol_path = Path(symbol_result["symbol_file"] or "")
    if not symbol_result["ok"] or not symbol_path.exists():
        return {
            "ok": False,
            "stage": "generate_symbol",
            "symbol_result": symbol_result,
        }
    target = _resolve_file(root, output_file, create=True)
    bdf = _build_bdf_for_symbol(symbol_path, scale)
    target.write_text(bdf, encoding="utf-8")
    validation = _run(
        [str(_tool("quartus_map.exe")), f"--convert_bdf_to_verilog={target}"],
        cwd=root,
        timeout_sec=max(10, timeout_sec),
    )
    return {
        "ok": validation["ok"],
        "bdf": str(target),
        "symbol_file": str(symbol_path),
        "scale": scale,
        "validation": validation,
    }


@mcp.tool()
def open_file_in_quartus(
    project_dir: str,
    relative_path: str,
) -> dict[str, Any]:
    """Open a project file in a visible Quartus window for review or capture."""
    root, qpf = _resolve_project(project_dir)
    target = _resolve_file(root, relative_path)
    process = subprocess.Popen(
        [str(_tool("quartus.exe")), str(qpf), str(target)],
        cwd=str(root),
        env=_env(),
    )
    time.sleep(1.5)
    return {"ok": True, "pid": process.pid, "file": str(target)}


@mcp.tool()
def capture_window(
    title_contains: str,
    output_file: str,
    project_dir: str | None = None,
    wait_sec: float = 1.0,
    maximize: bool = True,
    zoom_in_steps: int = 0,
    fit_in_window: bool = False,
) -> dict[str, Any]:
    """Capture a Windows application window to PNG through Windows GDI."""
    try:
        import ctypes

        import win32api
        import win32con
        import win32gui
        import win32ui
        from PIL import Image
    except ImportError as exc:
        raise ValueError(f"Window capture dependency is unavailable: {exc}") from exc

    candidates: list[tuple[int, str]] = []

    def enum_callback(hwnd: int, _: Any) -> None:
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if title_contains.casefold() in title.casefold():
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            if right - left >= 200 and bottom - top >= 150:
                candidates.append((hwnd, title))

    win32gui.EnumWindows(enum_callback, None)
    if not candidates:
        raise ValueError(f"No visible window title contained: {title_contains}")
    hwnd, title = max(
        candidates,
        key=lambda item: (
            (win32gui.GetWindowRect(item[0])[2] - win32gui.GetWindowRect(item[0])[0])
            * (win32gui.GetWindowRect(item[0])[3] - win32gui.GetWindowRect(item[0])[1])
        ),
    )
    is_maximized = (
        win32gui.GetWindowPlacement(hwnd)[1] == win32con.SW_SHOWMAXIMIZED
    )
    if (maximize and not is_maximized) or (not maximize and is_maximized):
        win32gui.ShowWindow(
            hwnd, win32con.SW_MAXIMIZE if maximize else win32con.SW_RESTORE
        )
    _force_foreground(hwnd)
    time.sleep(max(0.0, wait_sec))
    if zoom_in_steps > 0:
        win32api.keybd_event(win32con.VK_CONTROL, 0, 0, 0)
        for _ in range(min(zoom_in_steps, 10)):
            win32api.keybd_event(win32con.VK_SPACE, 0, 0, 0)
            win32api.keybd_event(win32con.VK_SPACE, 0, win32con.KEYEVENTF_KEYUP, 0)
            time.sleep(0.12)
        win32api.keybd_event(
            win32con.VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0
        )
        time.sleep(0.25)
    if fit_in_window:
        win32api.keybd_event(win32con.VK_CONTROL, 0, 0, 0)
        win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
        win32api.keybd_event(ord("W"), 0, 0, 0)
        win32api.keybd_event(ord("W"), 0, win32con.KEYEVENTF_KEYUP, 0)
        win32api.keybd_event(
            win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0
        )
        win32api.keybd_event(
            win32con.VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0
        )
        time.sleep(0.25)
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width, height = right - left, bottom - top
    hwnd_dc = win32gui.GetWindowDC(hwnd)
    mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
    save_dc = mfc_dc.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    bitmap.CreateCompatibleBitmap(mfc_dc, width, height)
    save_dc.SelectObject(bitmap)
    rendered = ctypes.windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), 2)
    if not rendered:
        raise ValueError(f"PrintWindow failed for hwnd {hwnd}: {title}")
    info = bitmap.GetInfo()
    bits = bitmap.GetBitmapBits(True)
    image = Image.frombuffer(
        "RGB",
        (info["bmWidth"], info["bmHeight"]),
        bits,
        "raw",
        "BGRX",
        0,
        1,
    )
    if project_dir:
        root, _ = _resolve_project(project_dir)
        output = _resolve_file(root, output_file, create=True)
    else:
        output = Path(output_file).expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output)
    win32gui.DeleteObject(bitmap.GetHandle())
    save_dc.DeleteDC()
    mfc_dc.DeleteDC()
    win32gui.ReleaseDC(hwnd, hwnd_dc)
    return {
        "ok": True,
        "window_title": title,
        "output_file": str(output),
        "width": width,
        "height": height,
    }


@mcp.tool()
def crop_scale_image(
    project_dir: str,
    input_file: str,
    output_file: str,
    left: int,
    top: int,
    right: int,
    bottom: int,
    scale: float = 1.0,
) -> dict[str, Any]:
    """Crop and scale an existing software screenshot without generating new content."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError(f"Pillow is required for image processing: {exc}") from exc
    root, _ = _resolve_project(project_dir)
    source = _resolve_file(root, input_file)
    output = _resolve_file(root, output_file, create=True)
    image = Image.open(source)
    if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height):
        raise ValueError(
            f"Crop box {(left, top, right, bottom)} is outside image bounds "
            f"{image.width}x{image.height}"
        )
    result = image.crop((left, top, right, bottom))
    if scale != 1.0:
        result = result.resize(
            (round(result.width * scale), round(result.height * scale)),
            Image.Resampling.LANCZOS,
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    result.save(output)
    return {
        "ok": True,
        "source": str(source),
        "output_file": str(output),
        "width": result.width,
        "height": result.height,
    }


@mcp.tool()
def send_window_keys(
    title_contains: str,
    keys: list[str],
    delay_sec: float = 0.2,
    maximize: bool = True,
) -> dict[str, Any]:
    """Send a sequence of keyboard chords to the largest matching visible window."""
    try:
        import win32api
        import win32con
        import win32gui
    except ImportError as exc:
        raise ValueError(f"Window input dependency is unavailable: {exc}") from exc

    candidates: list[tuple[int, str]] = []

    def enum_callback(hwnd: int, _: Any) -> None:
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if title_contains.casefold() in title.casefold():
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            if right - left >= 200 and bottom - top >= 150:
                candidates.append((hwnd, title))

    win32gui.EnumWindows(enum_callback, None)
    if not candidates:
        raise ValueError(f"No visible window title contained: {title_contains}")
    hwnd, title = max(
        candidates,
        key=lambda item: (
            (win32gui.GetWindowRect(item[0])[2] - win32gui.GetWindowRect(item[0])[0])
            * (win32gui.GetWindowRect(item[0])[3] - win32gui.GetWindowRect(item[0])[1])
        ),
    )
    is_maximized = (
        win32gui.GetWindowPlacement(hwnd)[1] == win32con.SW_SHOWMAXIMIZED
    )
    if (maximize and not is_maximized) or (not maximize and is_maximized):
        win32gui.ShowWindow(
            hwnd, win32con.SW_MAXIMIZE if maximize else win32con.SW_RESTORE
        )
    _force_foreground(hwnd)
    time.sleep(0.25)

    names = {
        "ctrl": win32con.VK_CONTROL,
        "control": win32con.VK_CONTROL,
        "alt": win32con.VK_MENU,
        "shift": win32con.VK_SHIFT,
        "up": win32con.VK_UP,
        "down": win32con.VK_DOWN,
        "left": win32con.VK_LEFT,
        "right": win32con.VK_RIGHT,
        "enter": win32con.VK_RETURN,
        "return": win32con.VK_RETURN,
        "escape": win32con.VK_ESCAPE,
        "esc": win32con.VK_ESCAPE,
        "space": win32con.VK_SPACE,
        "home": win32con.VK_HOME,
        "end": win32con.VK_END,
    }
    for chord in keys:
        parts = [part.strip() for part in chord.split("+") if part.strip()]
        if not parts:
            continue
        virtual_keys: list[int] = []
        for part in parts:
            lower = part.lower()
            if lower in names:
                virtual_keys.append(names[lower])
            elif len(part) == 1:
                code = win32api.VkKeyScan(part)
                if code == -1:
                    raise ValueError(f"Unsupported key: {part}")
                virtual_keys.append(code & 0xFF)
            else:
                raise ValueError(f"Unsupported key name: {part}")
        for key_code in virtual_keys:
            win32api.keybd_event(key_code, 0, 0, 0)
            time.sleep(0.03)
        for key_code in reversed(virtual_keys):
            win32api.keybd_event(key_code, 0, win32con.KEYEVENTF_KEYUP, 0)
            time.sleep(0.03)
        time.sleep(max(0.02, delay_sec))
    return {"ok": True, "window_title": title, "keys_sent": keys}


@mcp.tool()
def click_window(
    title_contains: str,
    x: int,
    y: int,
    maximize: bool = True,
    double_click: bool = False,
) -> dict[str, Any]:
    """Click a window-relative coordinate in the largest matching visible window."""
    try:
        import win32api
        import win32con
        import win32gui
    except ImportError as exc:
        raise ValueError(f"Window input dependency is unavailable: {exc}") from exc

    candidates: list[tuple[int, str]] = []

    def enum_callback(hwnd: int, _: Any) -> None:
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if title_contains.casefold() in title.casefold():
            candidates.append((hwnd, title))

    win32gui.EnumWindows(enum_callback, None)
    if not candidates:
        raise ValueError(f"No visible window title contained: {title_contains}")
    hwnd, title = max(
        candidates,
        key=lambda item: (
            (win32gui.GetWindowRect(item[0])[2] - win32gui.GetWindowRect(item[0])[0])
            * (win32gui.GetWindowRect(item[0])[3] - win32gui.GetWindowRect(item[0])[1])
        ),
    )
    is_maximized = (
        win32gui.GetWindowPlacement(hwnd)[1] == win32con.SW_SHOWMAXIMIZED
    )
    if (maximize and not is_maximized) or (not maximize and is_maximized):
        win32gui.ShowWindow(
            hwnd, win32con.SW_MAXIMIZE if maximize else win32con.SW_RESTORE
        )
    _force_foreground(hwnd)
    time.sleep(0.25)
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    if not (0 <= x < right - left and 0 <= y < bottom - top):
        raise ValueError(
            f"Point {(x, y)} is outside window bounds {right - left}x{bottom - top}"
        )
    win32api.SetCursorPos((left + x, top + y))
    clicks = 2 if double_click else 1
    for _ in range(clicks):
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        time.sleep(0.12)
    return {"ok": True, "window_title": title, "x": x, "y": y}


@mcp.tool()
def run_tcl(
    project_dir: str,
    tcl_code: str,
    timeout_sec: int = 600,
) -> dict[str, Any]:
    """Run a Tcl script through quartus_sh. The script is saved under .quartus_mcp."""
    root, _ = _resolve_project(project_dir)
    state_dir = root / ".quartus_mcp"
    state_dir.mkdir(exist_ok=True)
    script = state_dir / "last_run.tcl"
    script.write_text(tcl_code, encoding="utf-8")
    result = _run(
        [str(_tool("quartus_sh.exe")), "-t", str(script)],
        cwd=root,
        timeout_sec=max(10, timeout_sec),
    )
    result["script"] = str(script)
    return result


@mcp.tool()
def run_simulation(
    project_dir: str,
    testbench_module: str,
    source_files: list[str] | None = None,
    timeout_sec: int = 600,
    use_systemverilog: bool = True,
) -> dict[str, Any]:
    """Compile HDL files with ModelSim and run a testbench in console mode."""
    root, qpf = _resolve_project(project_dir)
    if source_files:
        files = [_resolve_file(root, item) for item in source_files]
    else:
        assignments = _project_assignments(qpf.with_suffix(".qsf"))
        files = [
            Path(item)
            for key in ("VERILOG_FILE", "VHDL_FILE")
            for item in assignments.get(key, [])
        ]
    if not files:
        raise ValueError("No source files supplied and none found in the .qsf")
    missing = [str(path) for path in files if not path.exists()]
    if missing:
        raise ValueError(f"Missing source files: {missing}")

    verilog = [str(path) for path in files if path.suffix.lower() in {".v", ".sv"}]
    vhdl = [str(path) for path in files if path.suffix.lower() in {".vhd", ".vhdl"}]
    commands: list[dict[str, Any]] = []

    library_result = _run(
        [str(_tool("vlib.exe")), "work"], cwd=root, timeout_sec=min(timeout_sec, 120)
    )
    commands.append(library_result)
    if not library_result["ok"]:
        return {"ok": False, "stage": "vlib", "commands": commands}

    if verilog:
        vlog_args = [str(_tool("vlog.exe")), "-work", "work"]
        if use_systemverilog:
            vlog_args.append("-sv")
        vlog_args.extend(verilog)
        compile_result = _run(vlog_args, cwd=root, timeout_sec=min(timeout_sec, 300))
        commands.append(compile_result)
        if not compile_result["ok"]:
            return {"ok": False, "stage": "vlog", "commands": commands}

    if vhdl:
        vcom_result = _run(
            [str(_tool("vcom.exe")), "-work", "work", *vhdl],
            cwd=root,
            timeout_sec=min(timeout_sec, 300),
        )
        commands.append(vcom_result)
        if not vcom_result["ok"]:
            return {"ok": False, "stage": "vcom", "commands": commands}

    simulation_result = _run(
        [
            str(_tool("vsim.exe")),
            "-c",
            "-do",
            "run -all; quit -f",
            f"work.{testbench_module}",
        ],
        cwd=root,
        timeout_sec=max(10, timeout_sec),
    )
    commands.append(simulation_result)
    transcript_path = root / ".quartus_mcp" / "simulation_transcript.log"
    transcript_path.parent.mkdir(exist_ok=True)
    transcript_path.write_text(
        "\n\n".join(
            f"COMMAND: {json.dumps(item.get('command', []), ensure_ascii=False)}\n"
            f"EXIT: {item.get('exit_code')}\n"
            f"STDOUT:\n{item.get('stdout', '')}\n"
            f"STDERR:\n{item.get('stderr', '')}"
            for item in commands
        ),
        encoding="utf-8",
    )
    return {
        "ok": simulation_result["ok"],
        "stage": "simulation",
        "testbench_module": testbench_module,
        "source_files": [str(path) for path in files],
        "commands": commands,
        "transcript": str(transcript_path),
        "artifacts": _artifact_list(root, {".vcd", ".wlf", ".vcd.gz"}, limit=30),
    }


@mcp.tool()
def launch_simulation_gui(
    project_dir: str,
    testbench_module: str,
    source_files: list[str],
    use_systemverilog: bool = True,
    run_time_ns: int = 180,
    recursive_wave: bool = True,
) -> dict[str, Any]:
    """Launch ModelSim GUI with signals added and the simulation already run."""
    root, _ = _resolve_project(project_dir)
    files = [_resolve_file(root, item) for item in source_files]
    if not files:
        raise ValueError("At least one source file is required")
    do_file = root / ".quartus_mcp" / "wave_simulation.do"
    do_file.parent.mkdir(exist_ok=True)
    library_name = f"mcpwave_{int(time.time())}"
    transcript = root / ".quartus_mcp" / "modelsim_gui_transcript.txt"
    commands = [
        f'transcript file "{transcript.as_posix()}"',
        f"vlib {library_name}",
    ]
    verilog = [
        path.as_posix() for path in files if path.suffix.lower() in {".v", ".sv"}
    ]
    vhdl = [
        path.as_posix()
        for path in files
        if path.suffix.lower() in {".vhd", ".vhdl"}
    ]
    if verilog:
        vlog = f"vlog -work {library_name}"
        if use_systemverilog:
            vlog += " -sv"
        commands.append(vlog + " " + " ".join(f'"{path}"' for path in verilog))
    if vhdl:
        commands.append(
            f"vcom -work {library_name} "
            + " ".join(f'"{path}"' for path in vhdl)
        )
    commands.extend(
        [
            f"vsim -gui {library_name}.{testbench_module}",
            "add wave -r /*" if recursive_wave else f"add wave /{testbench_module}/*",
            f"run {max(1, run_time_ns - 1)}ns",
            "configure wave -timelineunits ns",
            f"wave zoom range 0 {max(1, run_time_ns)}ns",
            "wave refresh",
        ]
    )
    do_file.write_text("\n".join(commands) + "\n", encoding="utf-8")
    process = subprocess.Popen(
        [str(_tool("vsim.exe")), "-gui", "-do", str(do_file)],
        cwd=str(root),
        env=_env(),
    )
    time.sleep(2.0)
    return {
        "ok": True,
        "pid": process.pid,
        "do_file": str(do_file),
        "library": library_name,
        "testbench_module": testbench_module,
    }


@mcp.tool()
def render_vcd_waveform(
    project_dir: str,
    vcd_file: str,
    output_file: str = "waveform.png",
    signals: list[str] | None = None,
) -> dict[str, Any]:
    """Render a PNG waveform preview from an actual ModelSim-generated VCD."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise ValueError(f"Pillow is required for waveform rendering: {exc}") from exc

    root, _ = _resolve_project(project_dir)
    vcd_path = _resolve_file(root, vcd_file)
    output_path = _resolve_file(root, output_file, create=True)
    declarations: dict[str, tuple[int, str]] = {}
    changes: dict[str, list[tuple[int, str]]] = {}
    scope: list[str] = []
    current_time = 0
    id_to_name: dict[str, tuple[int, str]] = {}
    raw_text = vcd_path.read_text(encoding="utf-8", errors="replace")
    timescale_match = re.search(
        r"\$timescale\s+(\d+)\s*(fs|ps|ns|us|ms|s)\s+\$end",
        raw_text,
        re.IGNORECASE,
    )
    time_factor_ns = 1.0
    if timescale_match:
        multiplier = int(timescale_match.group(1))
        unit = timescale_match.group(2).lower()
        factors = {
            "fs": 1e-6,
            "ps": 1e-3,
            "ns": 1.0,
            "us": 1e3,
            "ms": 1e6,
            "s": 1e9,
        }
        time_factor_ns = multiplier * factors[unit]

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("$scope"):
            parts = line.split()
            if len(parts) >= 3 and parts[-1] == "$end":
                scope.append(parts[2])
            continue
        if line.startswith("$upscope"):
            if scope:
                scope.pop()
            continue
        if line.startswith("$var"):
            parts = line.split()
            if len(parts) >= 5:
                try:
                    width = int(parts[2])
                except ValueError:
                    continue
                identifier = parts[3]
                name = parts[4]
                # Nested bit slices such as "s [2]" must not replace the
                # top-level s[2:0] declaration.
                if (
                    scope
                    and len(parts) > 5
                    and parts[5].startswith("[")
                    and ":" not in parts[5]
                ):
                    continue
                id_to_name[identifier] = (width, name)
                declarations[name] = (width, identifier)
            continue
        if line.startswith("#"):
            try:
                current_time = int(line[1:])
            except ValueError:
                pass
            continue
        if line.startswith("b"):
            parts = line.split()
            if len(parts) == 2:
                identifier = parts[1]
                if identifier in id_to_name:
                    width, name = id_to_name[identifier]
                    display_time = int(round(current_time * time_factor_ns))
                    changes.setdefault(name, []).append(
                        (display_time, parts[0][1:].zfill(width))
                    )
            continue
        if line[:1] in {"0", "1", "x", "z", "X", "Z"}:
            identifier = line[1:].strip()
            if identifier in id_to_name:
                _, name = id_to_name[identifier]
                display_time = int(round(current_time * time_factor_ns))
                changes.setdefault(name, []).append(
                    (display_time, line[0].lower())
                )

    selected = signals or [name for name in declarations if name in changes]
    selected = [name for name in selected if name in changes]
    if not selected:
        raise ValueError("No requested signals with value changes were found in the VCD")
    end_time = max(
        (change_time for name in selected for change_time, _ in changes[name]),
        default=1,
    )
    end_time = max(1, end_time)

    width = 1800
    row_height = 82
    top = 170
    label_width = 300
    plot_left = 340
    plot_right = width - 80
    height = top + row_height * len(selected) + 120
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    title_font = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 46)
    label_font = ImageFont.truetype(r"C:\Windows\Fonts\msyhbd.ttc", 23)
    value_font = ImageFont.truetype(r"C:\Windows\Fonts\consola.ttf", 20)
    small_font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 19)
    navy = "#17324D"
    blue = "#176B87"
    green = "#198754"
    gold = "#D49A1A"
    grid = "#DCE5EA"

    draw.rectangle((0, 0, width, 12), fill=blue)
    draw.text((70, 38), "ModelSim 仿真波形", font=title_font, fill=navy)
    draw.text(
        (72, 98),
        f"数据源：{vcd_path.name}    仿真结束时间：{end_time} ns",
        font=small_font,
        fill="#607482",
    )
    for index in range(len(selected)):
        y = top + index * row_height
        draw.rounded_rectangle(
            (70, y + 16, label_width - 20, y + 58),
            radius=8,
            fill="#F4F8FA",
            outline=grid,
            width=2,
        )
        draw.text((90, y + 23), selected[index], font=label_font, fill=navy)
        draw.line((plot_left, y + 38, plot_right, y + 38), fill=grid, width=1)
        entries = sorted(changes[selected[index]])
        width_bits = declarations[selected[index]][0]
        if width_bits == 1:
            points: list[tuple[int, int]] = []
            previous_y: int | None = None
            for change_index, (change_time, value) in enumerate(entries):
                x = plot_left + int((plot_right - plot_left) * change_time / end_time)
                trace_y = y + 24 if value == "1" else y + 54
                if previous_y is not None and previous_y != trace_y:
                    points.extend([(x, previous_y), (x, trace_y)])
                elif not points:
                    points.append((x, trace_y))
                next_time = (
                    entries[change_index + 1][0]
                    if change_index + 1 < len(entries)
                    else end_time
                )
                next_x = plot_left + int(
                    (plot_right - plot_left) * next_time / end_time
                )
                points.append((next_x, trace_y))
                previous_y = trace_y
            if points:
                draw.line(points, fill=blue, width=4)
        else:
            for change_index, (change_time, value) in enumerate(entries):
                x1 = plot_left + int(
                    (plot_right - plot_left) * change_time / end_time
                )
                next_time = (
                    entries[change_index + 1][0]
                    if change_index + 1 < len(entries)
                    else end_time
                )
                x2 = plot_left + int(
                    (plot_right - plot_left) * next_time / end_time
                )
                if x2 - x1 >= 12:
                    draw.rectangle(
                        (x1 + 3, y + 18, x2 - 3, y + 58), fill="#FFF4D6"
                    )
                    draw.text(
                        (x1 + 10, y + 27), value, font=value_font, fill=gold
                    )
                if change_index + 1 < len(entries) and x2 - x1 >= 12:
                    draw.line((x2 - 5, y + 18, x2 + 5, y + 58), fill=gold, width=3)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path)
    return {
        "ok": True,
        "source_vcd": str(vcd_path),
        "output_file": str(output_path),
        "signals": selected,
        "end_time_ns": end_time,
    }


@mcp.tool()
def program_device(project_dir: str, programming_mode: str = "jtag", timeout_sec: int = 600) -> dict[str, Any]:
    """Program an FPGA using quartus_pgm. programming_mode is jtag or as."""
    root, qpf = _resolve_project(project_dir)
    assignments = _project_assignments(qpf.with_suffix(".qsf"))
    top = (assignments.get("TOP_LEVEL_ENTITY") or [None])[-1]
    if not top:
        raise ValueError("TOP_LEVEL_ENTITY is not configured")
    mode = programming_mode.lower()
    suffix = ".sof" if mode == "jtag" else ".pof"
    candidates = [
        root / f"{qpf.stem}{suffix}",
        root / f"{top}{suffix}",
    ]
    bitstream = next((path for path in candidates if path.exists()), None)
    if bitstream is None:
        found = _artifact_list(root, {suffix}, limit=1)
        if not found:
            raise ValueError(f"No {suffix} programming file found; compile the project first")
        bitstream = Path(found[0])
    operation = f"p;{_normalize_slashes(bitstream)}"
    result = _run(
        [str(_tool("quartus_pgm.exe")), "-m", mode, "-o", operation],
        cwd=root,
        timeout_sec=max(10, timeout_sec),
    )
    result["bitstream"] = str(bitstream)
    result["programming_mode"] = mode
    return result


def main() -> None:
    """Run the MCP server over standard input/output."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
