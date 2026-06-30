#!/usr/bin/env python3
"""
Data Center (Steam) save editor.

Reads/writes the BinaryFormatter (.save) format used by the game, with a
byte-exact round trip when no edits are made.

Usage examples:
  python savedit.py mysave.save --info
  python savedit.py mysave.save --get playerData.coins
  python savedit.py mysave.save --set playerData.coins 999999 --out edited.save
  python savedit.py mysave.save --set balanceSheetData.totalMonthlySalary 0 \
                                 --set playerData.coins 500000 --out edited.save
  python savedit.py mysave.save --dump-balance
"""
import argparse
import sys
import json
import shutil

import graph
from graph import ClassNode, ArrayNode, BinaryArrayNode, StringNode, RefNode, NullNode


def resolve(p: graph.Parser, node):
    """Follow a RefNode to the actual object it points to."""
    if isinstance(node, RefNode):
        return p.objects_by_id[node.ref_id]
    return node


def get_path(p: graph.Parser, root: ClassNode, path: str):
    """Walk a dotted path of field names (and numeric array indices) from root."""
    cur = root
    for part in path.split('.'):
        cur = resolve(p, cur)
        if part.lstrip('-').isdigit():
            idx = int(part)
            if isinstance(cur, (ArrayNode, BinaryArrayNode)):
                cur = cur.items[idx]
            else:
                raise ValueError(f"cannot index into {type(cur)} with {idx}")
        else:
            if not isinstance(cur, ClassNode):
                raise ValueError(f"cannot get field '{part}' on {type(cur)}")
            if part not in cur.member_names:
                raise KeyError(f"field '{part}' not found on class {cur.class_name}; "
                                f"available: {cur.member_names}")
            cur = cur.values[cur.member_names.index(part)]
    return cur


def set_path(p: graph.Parser, root: ClassNode, path: str, new_value):
    """Walk to the parent of the final path component and overwrite the value there."""
    parts = path.split('.')
    *parent_parts, last = parts
    cur = root
    for part in parent_parts:
        cur = resolve(p, cur)
        if part.lstrip('-').isdigit():
            cur = cur.items[int(part)]
        else:
            cur = cur.values[cur.member_names.index(part)]
    cur = resolve(p, cur)
    if last.lstrip('-').isdigit():
        idx = int(last)
        old = cur.items[idx]
        cur.items[idx] = coerce_value(old, new_value)
    else:
        idx = cur.member_names.index(last)
        old = cur.values[idx]
        cur.values[idx] = coerce_value(old, new_value)


def coerce_value(old, new_str):
    """Coerce a CLI string into the right python type, matching the existing value's type."""
    if isinstance(old, bool):
        return new_str.lower() in ('1', 'true', 'yes', 'y', 'on')
    if isinstance(old, int):
        return int(float(new_str))
    if isinstance(old, float):
        return float(new_str)
    if isinstance(old, str):
        return new_str
    if isinstance(old, StringNode):
        old.value = new_str
        return old
    raise TypeError(f"don't know how to set a value of type {type(old)} (old value: {old!r}); "
                     f"edit nested object fields individually instead")


def to_jsonable(p: graph.Parser, node, seen=None, depth=0, maxdepth=6):
    seen = seen or set()
    node = resolve(p, node)
    if isinstance(node, ClassNode):
        if node.obj_id in seen or depth > maxdepth:
            return f"<{node.class_name}#{node.obj_id}>"
        seen = seen | {node.obj_id}
        return {"__class__": node.class_name,
                **{n: to_jsonable(p, v, seen, depth + 1, maxdepth)
                   for n, v in zip(node.member_names, node.values)}}
    if isinstance(node, (ArrayNode, BinaryArrayNode)):
        if depth > maxdepth:
            return f"<array len={len(node.items)}>"
        return [to_jsonable(p, it, seen, depth + 1, maxdepth) for it in node.items]
    if isinstance(node, StringNode):
        return node.value
    if isinstance(node, NullNode):
        return None
    return node


def main():
    ap = argparse.ArgumentParser(description="Data Center save file editor")
    ap.add_argument("save_file")
    ap.add_argument("--out", help="output path (default: overwrite in place after backup)")
    ap.add_argument("--info", action="store_true", help="print top-level field names")
    ap.add_argument("--get", action="append", default=[], metavar="PATH",
                     help="print the value at PATH (dotted field path)")
    ap.add_argument("--set", nargs=2, action="append", default=[], metavar=("PATH", "VALUE"),
                     help="set the value at PATH to VALUE")
    ap.add_argument("--dump-balance", action="store_true",
                     help="pretty-print money/balance related fields")
    ap.add_argument("--dump", metavar="PATH", help="pretty-print the subtree at PATH as JSON")
    ap.add_argument("--no-backup", action="store_true", help="skip writing a .bak backup file")
    args = ap.parse_args()

    with open(args.save_file, "rb") as f:
        data = f.read()
    p = graph.load(data)
    root = p.records[0]

    if args.info:
        print(f"Root class: {root.class_name}")
        print("Top-level fields:")
        for n in root.member_names:
            v = resolve(p, root.values[root.member_names.index(n)])
            kind = v.class_name if isinstance(v, ClassNode) else type(v).__name__
            print(f"  {n}: {kind}")

    if args.dump_balance:
        pd = resolve(p, get_path(p, root, "playerData"))
        bsd = resolve(p, get_path(p, root, "balanceSheetData"))
        print(json.dumps({
            "playerData.coins": pd.get("coins"),
            "playerData.xp": pd.get("xp"),
            "playerData.reputation": pd.get("reputation"),
            "balanceSheetData": to_jsonable(p, bsd, maxdepth=3),
        }, indent=2, default=str))

    if args.dump:
        node = get_path(p, root, args.dump)
        print(json.dumps(to_jsonable(p, node), indent=2, default=str))

    for path in args.get:
        v = get_path(p, root, path)
        v = resolve(p, v)
        if isinstance(v, StringNode):
            v = v.value
        elif isinstance(v, (ClassNode, ArrayNode, BinaryArrayNode)):
            v = to_jsonable(p, v, maxdepth=2)
        print(f"{path} = {v}")

    if args.set:
        for path, value in args.set:
            old = resolve(p, get_path(p, root, path))
            set_path(p, root, path, value)
            new = resolve(p, get_path(p, root, path))
            print(f"set {path}: {old} -> {new}")

        out_path = args.out or args.save_file
        if not args.out and not args.no_backup:
            backup = args.save_file + ".bak"
            shutil.copyfile(args.save_file, backup)
            print(f"backup written to {backup}")

        new_bytes = graph.dump(p)
        with open(out_path, "wb") as f:
            f.write(new_bytes)
        print(f"saved {out_path} ({len(new_bytes)} bytes)")


if __name__ == "__main__":
    main()
