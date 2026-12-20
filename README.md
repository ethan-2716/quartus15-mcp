# Quartus II 15 MCP Server

A Windows-focused Model Context Protocol (MCP) server for automating Intel Quartus II 15 and ModelSim-Altera from an MCP client.

The server runs locally over standard input/output and exposes 23 tools for project setup, compilation, reports, schematic generation, simulation, waveform rendering, Quartus window inspection, and FPGA programming.

## Features

### Environment and projects

- `detect_environment` - locate Quartus and ModelSim executables and read their versions.
- `create_project` - create a Quartus project with optional family and device settings.
- `get_project_info` - inspect project files, assignments, and source membership.
- `read_project_file` / `write_project_file` - read or update UTF-8 project text files inside a project directory.
- `add_source_file` - add Verilog, SystemVerilog, VHDL, Tcl, VWF, or constraint files to a project.
- `set_project_configuration` / `set_pin_assignments` - update project and pin assignments.

### Build, reports, and schematic generation

- `compile_project` - run a Quartus flow or selected stages.
- `read_project_reports` / `list_project_artifacts` - inspect generated reports and build outputs.
- `generate_symbol_file` - generate a Quartus `.bsf` symbol for an HDL file.
- `create_schematic_from_symbol` - build and validate a top-level block schematic (`.bdf`) around an HDL symbol.

### Desktop inspection

- `open_file_in_quartus` - open a project file in a visible Quartus window.
- `capture_window` / `crop_scale_image` - capture and prepare window screenshots.
- `send_window_keys` / `click_window` - send keys or clicks to a local window.

### Tcl, simulation, and waveforms

- `run_tcl` - execute Quartus Tcl automation.
- `run_simulation` - compile and run a design in ModelSim.
- `launch_simulation_gui` - open a simulation interactively.
- `render_vcd_waveform` - render selected signals from a VCD file as a PNG waveform image.

### Hardware

- `program_device` - program a device with a `.sof` or `.pof` file through `quartus_pgm`.

## Requirements

- Windows 10 or 11
- Python 3.11 or newer
- Intel Quartus II 15.0 or a compatible Quartus installation (validated locally with Quartus II 15.0.0 Build 145)
- ModelSim-Altera for simulation features (validated locally with ModelSim Starter Edition 10.3d)
- A local MCP client that supports stdio servers

The MCP server itself does not require NI LabVIEW. Quartus and ModelSim must be installed separately and covered by their own licenses.

## Installation

```powershell
git clone https://github.com/ethan-2716/quartus15-mcp.git
cd quartus15-mcp
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## Executable discovery

Quartus is discovered in this order:

1. `QUARTUS_BIN`, pointing directly to the directory containing `quartus_sh.exe`.
2. `QUARTUS_ROOTDIR\bin64`.
3. `quartus_sh.exe` or `quartus.exe` on `PATH`.
4. Standard `C:\intelFPGA_lite\15.0\quartus\bin64` and `C:\intelFPGA\15.0\quartus\bin64` locations.

ModelSim is discovered from `MODELSIM_BIN`, `vsim.exe` on `PATH`, the ModelSim directory beside Quartus, and the standard Intel FPGA 15.0 locations.

Set any of these variables for a non-standard installation:

```powershell
$env:QUARTUS_BIN = "C:\intelFPGA_lite\15.0\quartus\bin64"
$env:QUARTUS_ROOTDIR = "C:\intelFPGA_lite\15.0\quartus"
$env:MODELSIM_BIN = "C:\intelFPGA_lite\15.0\modelsim_ase\win32aloem"
```

## MCP client configuration

Register the virtual-environment Python executable and absolute path to `quartus_mcp_server.py` as a stdio MCP server. Example Codex `config.toml` entry:

```toml
[mcp_servers.quartus15]
command = "C:\\path\\to\\quartus15-mcp\\.venv\\Scripts\\python.exe"
args = ["C:\\path\\to\\quartus15-mcp\\quartus_mcp_server.py"]

[mcp_servers.quartus15.env]
QUARTUS_BIN = "C:\\intelFPGA_lite\\15.0\\quartus\\bin64"
QUARTUS_ROOTDIR = "C:\\intelFPGA_lite\\15.0\\quartus"
MODELSIM_BIN = "C:\\intelFPGA_lite\\15.0\\modelsim_ase\\win32aloem"
```

The `env` table is optional when automatic discovery works. A JSON example for clients that use the common `mcpServers` format is available in [mcp_config.example.json](mcp_config.example.json). Replace every placeholder path before use, and do not commit your local client configuration if it contains machine-specific information.

After registration, call `detect_environment` first. A healthy response has `ok: true`, executable paths in `tools`, Quartus version output in `quartus_version`, and ModelSim version output in `modelsim_version`.

## Typical workflow

1. Call `detect_environment` and resolve any missing executable reported in `tools`.
2. Call `create_project`, then `add_source_file` for the HDL and constraints.
3. Set the top-level entity, family, device, and pin assignments.
4. Call `compile_project`, then inspect `read_project_reports` and `list_project_artifacts`.
5. Use `run_simulation` for a batch ModelSim run and `render_vcd_waveform` for a PNG waveform.
6. Use `program_device` only after confirming the target project, build artifact, mode, and connected hardware.

All path arguments are local filesystem paths. Use one dedicated project directory with a single `.qpf` file when tools accept `project_dir`.

## Safety and limitations

- The server has the same local filesystem and process permissions as the Python process running it.
- `run_tcl`, `write_project_file`, and build operations can modify project files. Review commands and use trusted project directories.
- `capture_window`, `crop_scale_image`, `send_window_keys`, and `click_window` use local Windows desktop APIs and may observe or interact with visible desktop content.
- `program_device` changes hardware state and must only be used with the intended board and bitstream.
- Quartus Tcl options and ModelSim command-line behavior can vary by installation. Check tool output and reports instead of assuming a successful return code alone is sufficient evidence.
- Waveform rendering depends on Windows fonts and Pillow. GUI features are not available in headless environments.
- This community project is not affiliated with or endorsed by Intel or Altera.

## Development checks

```powershell
.\.venv\Scripts\python.exe -m py_compile quartus_mcp_server.py
.\.venv\Scripts\python.exe -c "import asyncio, quartus_mcp_server as q; print(asyncio.run(q.mcp.list_tools()))"
.\.venv\Scripts\python.exe -c "import json, quartus_mcp_server as q; print(json.dumps(q.detect_environment(), indent=2))"
```

## License

MIT. See [LICENSE](LICENSE).
