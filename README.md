# Data Center Save Editor

A Python tool for reading and editing "Data Center" (Steam) save files.
The game uses .NET's `BinaryFormatter` serialization format (NRBF spec),
which this tool parses and rewrites **byte-exact** when no changes are made
(verified against your uploaded save).

## Files
- `nrbf.py` — low-level binary reader/writer for the NRBF format
- `graph.py` — parses the byte stream into an editable object graph (classes,
  arrays, strings, object references) and serializes it back
- `savedit.py` — command-line save editor built on top of `graph.py`

## Requirements
Python 3.8+, no external dependencies.

## Usage

Always make a copy of your real save before editing (the tool also writes a
`.bak` backup automatically unless you use `--out` or `--no-backup`).

```
# See top-level structure
python savedit.py mysave.save --info

# See money / balance sheet fields
python savedit.py mysave.save --dump-balance

# Read a single value
python savedit.py mysave.save --get playerData.coins

# Set your coin balance (writes a .bak backup, then overwrites mysave.save)
python savedit.py mysave.save --set playerData.coins 999999

# Set multiple fields, write to a new file instead of overwriting
python savedit.py mysave.save \
  --set playerData.coins 500000 \
  --set balanceSheetData.totalMonthlySalary 0 \
  --out edited.save
```

## Field paths
Paths are dotted field names, e.g. `playerData.coins`,
`balanceSheetData.currentRepairExpense`. Numeric path segments index into
lists/arrays, e.g. `balanceSheetData.currentRecords._items.0.revenue`.

Use `--dump PATH` to pretty-print any subtree as JSON to find the exact path
and current value of a field you want to edit (e.g.
`python savedit.py mysave.save --dump balanceSheetData`).

## Notes
- Known top-level save fields (from your save file) include: `playerData`
  (coins, xp, reputation), `balanceSheetData` (salary/repair/shop expenses,
  monthly history, current customer records), `technicianData`,
  `hiredTechnicians`, `rackMountObjectData`, `interactObjectData`,
  `shopItemUnlockStates`, `commandCenterLevel`, and more — run `--info` to
  see the full list for your save.
- The editor only changes the specific bytes for primitive values you set
  (numbers, bools, strings); it leaves everything else byte-identical, so
  there's minimal risk of corrupting the save.

## GUI version: save_editor_gui.py

A Tkinter graphical editor, built on the same `nrbf.py` / `graph.py` engine.

```
python save_editor_gui.py
```

Requires Python's built-in `tkinter` (on most systems this is included; on
Ubuntu/Debian if missing: `sudo apt install python3-tk`).

Features:
- **Player tab** — edit coins, XP, reputation directly.
- **Balance Sheet tab** — edit salary/repair/shop expenses, and double-click
  any revenue/penalties cell in the customer records table to edit it inline.
- **Field Browser tab** — generic expandable tree of the *entire* save file;
  double-click any leaf value (number/text/bool) to select it, type a new
  value in the box on the right, and click Apply.

File -> Open Save... to load a `.save` file, File -> Save (Ctrl+S) writes
back to the same path and automatically creates a `.bak` backup first;
File -> Save As... writes to a new file without touching the original.
