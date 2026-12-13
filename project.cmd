@echo off
rem Run the `project` CLI without an installation. It needs uv (https://docs.astral.sh/uv/).
rem To install the CLI on the PATH: uv tool install --editable scripts/project_cli
uv run --quiet --project "%~dp0project_cli" project %*
