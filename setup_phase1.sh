#!/usr/bin/env bash
# setup_phase1.sh — Run from the repo root after unzipping contracts/ and agents/
#
# This script:
#   1. Creates the package directory tree from the ownership table
#   2. Moves existing driver files into instruments/
#   3. Copies agent definitions into .claude/agents/
#   4. Validates the contracts
#   5. Prints a summary of what to do next
#
# Usage:  bash setup_phase1.sh

set -euo pipefail

echo "=== Phase 1 setup ==="

# -- 1. Create package directories --
echo "Creating package directories..."
dirs=(
    instruments/adapters
    instruments/mocks
    executor
    ui/docks
    ui/plots
    ui/dialogs
    tests/unit
    tests/integration
)
for d in "${dirs[@]}"; do
    mkdir -p "$d"
    # Add __init__.py to every package directory
    init="$d/__init__.py"
    if [ ! -f "$init" ]; then
        touch "$init"
    fi
done

# -- 2. Move existing drivers into instruments/ --
echo "Moving existing drivers into instruments/..."
drivers=(
    smu200a.py
    fpl1000.py
    ele_ipc_controller.py
    srm_safety_logger.py
    fieldfox_data_collection.py
)
for f in "${drivers[@]}"; do
    if [ -f "$f" ] && [ ! -f "instruments/$f" ]; then
        cp "$f" "instruments/$f"
        echo "  copied $f → instruments/$f"
    elif [ -f "instruments/$f" ]; then
        echo "  instruments/$f already exists, skipping"
    else
        echo "  WARNING: $f not found in repo root"
    fi
done

# -- 3. Copy agent definitions --
echo "Copying agent definitions..."
mkdir -p .claude/agents
if [ -d "agents" ]; then
    cp agents/*.md .claude/agents/
    echo "  copied agents/*.md → .claude/agents/"
else
    echo "  WARNING: agents/ directory not found — unzip agents.zip first"
fi

# -- 4. Validate contracts --
echo ""
echo "Validating contracts..."
if [ -f "contracts/validate.py" ]; then
    python3 contracts/validate.py
else
    echo "  WARNING: contracts/validate.py not found — unzip contracts_v1.zip first"
fi

# -- 5. Summary --
echo ""
echo "=== Setup complete ==="
echo ""
echo "Directory structure:"
find . -name '__init__.py' -path '*/instruments/*' -o \
       -name '__init__.py' -path '*/executor/*' -o \
       -name '__init__.py' -path '*/ui/*' -o \
       -name '__init__.py' -path '*/tests/*' | sort
echo ""
echo "Agent definitions:"
ls -1 .claude/agents/*.md 2>/dev/null || echo "  (none found)"
echo ""
echo "Next steps:"
echo "  1. Paste contracts/CLAUDE_md_addendum.md into your root CLAUDE.md"
echo "  2. git add -A && git commit -m 'Phase 1 scaffold: contracts, agents, directory structure'"
echo "  3. Open Claude Code, verify CLAUDE.md is picked up"
echo "  4. Spawn the instruments agent:  branch feat/instruments-v1, isolation: worktree"
echo "  5. Spawn the tests agent:        branch feat/tests-v1, isolation: worktree"
echo "  6. When both finish, merge both branches, run pytest + validate.py"
echo "  7. Phase 2: spawn executor + ui agents against the merged result"
