#!/bin/sh
# Prepares ddocGraph on macOS and Linux: makes sure uv is there, then runs `ddocgraph setup`.
#   ./setup.sh                                            check, offer to install, prepare projects
#   ./setup.sh --check                                    only report
#   ./setup.sh --config-dir <folder> <project> [...]      prepare one or more projects
set -eu

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)

if ! command -v uv >/dev/null 2>&1; then
    # The uv installer puts it here; an open terminal may not see it yet.
    PATH="$HOME/.local/bin:$PATH"
fi
if ! command -v uv >/dev/null 2>&1; then
    install='curl -LsSf https://astral.sh/uv/install.sh | sh'
    echo "[missing] uv: runs ddocGraph; it also downloads Python and the Python packages ddocGraph needs"
    echo "          $install"
    for argument in "$@"; do
        if [ "$argument" = "--check" ]; then
            echo "The other checks need uv."
            exit 1
        fi
    done
    if ! command -v curl >/dev/null 2>&1; then
        echo "curl is missing too. Install uv from https://docs.astral.sh/uv/getting-started/installation/"
        exit 1
    fi
    printf '          Install uv with the command above? [y/N] '
    read -r answer || answer=
    case "$answer" in
        [Yy]|[Yy][Ee][Ss]) sh -c "$install" ;;
        *) echo "ddocGraph cannot run without uv."; exit 1 ;;
    esac
    if ! command -v uv >/dev/null 2>&1; then
        echo "uv is not visible here yet: open a new terminal and run setup again."
        exit 1
    fi
fi

exec uv run --quiet --project "$here" ddocgraph setup "$@"
