#!/usr/bin/env python3
"""
Data Center Save Editor — Tkinter GUI

A graphical editor built on top of graph.py / nrbf.py. Loads a .save file,
lets you edit common fields (player coins/xp/reputation, balance sheet
expenses, customer records) through a form, and a generic field tree for
everything else.
"""
import os
import shutil
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import graph
from graph import ClassNode, ArrayNode, BinaryArrayNode, StringNode, RefNode, NullNode


def resolve(p, node):
    if isinstance(node, RefNode):
        return p.objects_by_id[node.ref_id]
    return node


class SaveEditorApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Data Center Save Editor")
        self.geometry("980x680")

        self.filepath = None
        self.parser = None
        self.root_node = None
        self.dirty = False

        self._build_menu()
        self._build_layout()
        self._set_status("No file loaded. File -> Open Save...")

    # ---------------------------------------------------------- UI scaffolding
    def _build_menu(self):
        menubar = tk.Menu(self)
        filemenu = tk.Menu(menubar, tearoff=0)
        filemenu.add_command(label="Open Save...", command=self.open_file, accelerator="Ctrl+O")
        filemenu.add_command(label="Save", command=self.save_file, accelerator="Ctrl+S")
        filemenu.add_command(label="Save As...", command=self.save_file_as)
        filemenu.add_separator()
        filemenu.add_command(label="Exit", command=self.destroy)
        menubar.add_cascade(label="File", menu=filemenu)
        self.config(menu=menubar)
        self.bind("<Control-o>", lambda e: self.open_file())
        self.bind("<Control-s>", lambda e: self.save_file())

    def _build_layout(self):
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(8, 0))

        self.tab_overview = ttk.Frame(self.notebook)
        self.tab_balance = ttk.Frame(self.notebook)
        self.tab_browser = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_overview, text="Player")
        self.notebook.add(self.tab_balance, text="Balance Sheet")
        self.notebook.add(self.tab_browser, text="Field Browser")

        self._build_overview_tab()
        self._build_balance_tab()
        self._build_browser_tab()

        statusbar = ttk.Frame(self)
        statusbar.pack(fill="x", side="bottom")
        self.status_var = tk.StringVar()
        ttk.Label(statusbar, textvariable=self.status_var, anchor="w").pack(
            fill="x", padx=8, pady=4)

    def _set_status(self, text):
        self.status_var.set(text)

    # ---------------------------------------------------------- Player tab
    def _build_overview_tab(self):
        frm = ttk.Frame(self.tab_overview, padding=16)
        frm.pack(fill="x", anchor="n")

        self.player_vars = {}
        fields = [
            ("coins", "Coins (money)"),
            ("xp", "XP"),
            ("reputation", "Reputation"),
        ]
        for row, (field, label) in enumerate(fields):
            ttk.Label(frm, text=label, width=22).grid(row=row, column=0, sticky="w", pady=4)
            var = tk.StringVar()
            entry = ttk.Entry(frm, textvariable=var, width=20)
            entry.grid(row=row, column=1, sticky="w", pady=4)
            var.trace_add("write", lambda *a, f=field, v=var: self._on_player_field_change(f, v))
            self.player_vars[field] = var

        other = ttk.LabelFrame(self.tab_overview, text="Save info", padding=16)
        other.pack(fill="x", padx=16, pady=16, anchor="n")
        self.info_label = ttk.Label(other, text="", justify="left")
        self.info_label.pack(anchor="w")

    def _on_player_field_change(self, field, var):
        if self.parser is None:
            return
        pd = resolve(self.parser, self.root_node.get("playerData"))
        self._apply_numeric_field(pd, field, var)

    def _apply_numeric_field(self, class_node, field, var):
        text = var.get().strip()
        if text == "":
            return
        try:
            old = class_node.get(field)
            new_val = type(old)(float(text)) if not isinstance(old, bool) else bool(text)
            class_node.set(field, new_val)
            self.dirty = True
            self._set_status(f"Edited {class_node.class_name}.{field} = {new_val}  (unsaved changes)")
        except (ValueError, KeyError):
            pass  # ignore incomplete typing

    # ---------------------------------------------------------- Balance tab
    def _build_balance_tab(self):
        top = ttk.LabelFrame(self.tab_balance, text="Expenses", padding=16)
        top.pack(fill="x", padx=16, pady=16, anchor="n")

        self.balance_vars = {}
        fields = [
            ("totalMonthlySalary", "Total monthly salary"),
            ("currentSalaryExpense", "Current salary expense"),
            ("currentRepairExpense", "Current repair expense"),
            ("currentShopExpense", "Current shop expense"),
        ]
        for row, (field, label) in enumerate(fields):
            ttk.Label(top, text=label, width=24).grid(row=row, column=0, sticky="w", pady=4)
            var = tk.StringVar()
            ttk.Entry(top, textvariable=var, width=20).grid(row=row, column=1, sticky="w", pady=4)
            var.trace_add("write", lambda *a, f=field, v=var: self._on_balance_field_change(f, v))
            self.balance_vars[field] = var

        recs = ttk.LabelFrame(self.tab_balance, text="Current customer records (revenue / penalties)",
                               padding=16)
        recs.pack(fill="both", expand=True, padx=16, pady=(0, 16))

        cols = ("customerID", "customerName", "revenue", "penalties")
        self.records_tree = ttk.Treeview(recs, columns=cols, show="headings", height=8)
        for c in cols:
            self.records_tree.heading(c, text=c)
            self.records_tree.column(c, width=140, anchor="w")
        self.records_tree.pack(fill="both", expand=True, side="left")
        self.records_tree.bind("<Double-1>", self._edit_record_cell)

        scroll = ttk.Scrollbar(recs, orient="vertical", command=self.records_tree.yview)
        self.records_tree.configure(yscroll=scroll.set)
        scroll.pack(side="right", fill="y")

        ttk.Label(self.tab_balance,
                  text="Double-click a revenue or penalties cell to edit it.",
                  foreground="#555").pack(anchor="w", padx=16)

        self._current_records_nodes = []  # list of CustomerRecordSaveData ClassNode

    def _on_balance_field_change(self, field, var):
        if self.parser is None:
            return
        bsd = resolve(self.parser, self.root_node.get("balanceSheetData"))
        self._apply_numeric_field(bsd, field, var)

    def _edit_record_cell(self, event):
        item_id = self.records_tree.identify_row(event.y)
        col = self.records_tree.identify_column(event.x)
        if not item_id or col not in ("#3", "#4"):
            return
        col_index = int(col[1:]) - 1
        idx = int(item_id)
        node = self._current_records_nodes[idx]
        field = "revenue" if col_index == 2 else "penalties"
        old_value = node.get(field)

        def commit(new_text):
            try:
                new_val = float(new_text)
            except ValueError:
                return
            node.set(field, new_val)
            self.dirty = True
            self._refresh_records_tree()
            self._set_status(f"Edited record #{node.get('customerID')}.{field} = {new_val} "
                              f"(unsaved changes)")

        self._popup_edit(event, str(old_value), commit)

    def _popup_edit(self, event, initial, on_commit):
        x, y = event.x_root, event.y_root
        win = tk.Toplevel(self)
        win.geometry(f"160x30+{x}+{y}")
        win.overrideredirect(True)
        var = tk.StringVar(value=initial)
        entry = ttk.Entry(win, textvariable=var)
        entry.pack(fill="both", expand=True)
        entry.focus_set()
        entry.select_range(0, "end")

        def finish(_event=None):
            on_commit(var.get())
            win.destroy()

        entry.bind("<Return>", finish)
        entry.bind("<FocusOut>", finish)
        entry.bind("<Escape>", lambda e: win.destroy())

    def _refresh_records_tree(self):
        self.records_tree.delete(*self.records_tree.get_children())
        self._current_records_nodes = []
        if self.parser is None:
            return
        bsd = resolve(self.parser, self.root_node.get("balanceSheetData"))
        current_records = resolve(self.parser, bsd.get("currentRecords"))
        items_node = resolve(self.parser, current_records.get("_items"))
        size = current_records.get("_size")
        for i in range(size):
            rec = resolve(self.parser, items_node.items[i])
            if not isinstance(rec, ClassNode):
                continue
            self._current_records_nodes.append(rec)
            name_val = resolve(self.parser, rec.get("customerName"))
            if isinstance(name_val, StringNode):
                name_val = name_val.value
            self.records_tree.insert("", "end", iid=str(len(self._current_records_nodes) - 1),
                                      values=(rec.get("customerID"), name_val,
                                              rec.get("revenue"), rec.get("penalties")))

    # ---------------------------------------------------------- Field browser tab
    def _build_browser_tab(self):
        paned = ttk.Panedwindow(self.tab_browser, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=8, pady=8)

        left = ttk.Frame(paned)
        right = ttk.Frame(paned)
        paned.add(left, weight=1)
        paned.add(right, weight=1)

        self.tree = ttk.Treeview(left)
        self.tree.heading("#0", text="Field tree (double-click leaf values to edit)")
        self.tree.pack(fill="both", expand=True, side="left")
        scroll = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscroll=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewOpen>>", self._on_tree_expand)
        self.tree.bind("<Double-1>", self._on_tree_double_click)

        ttk.Label(right, text="Selected field", font=("", 11, "bold")).pack(anchor="w", pady=(0, 4))
        self.detail_label = ttk.Label(right, text="(nothing selected)", justify="left", wraplength=380)
        self.detail_label.pack(anchor="w", fill="x")

        editrow = ttk.Frame(right)
        editrow.pack(anchor="w", pady=12, fill="x")
        ttk.Label(editrow, text="New value:").pack(side="left")
        self.browser_edit_var = tk.StringVar()
        ttk.Entry(editrow, textvariable=self.browser_edit_var, width=30).pack(
            side="left", padx=6)
        ttk.Button(editrow, text="Apply", command=self._apply_browser_edit).pack(side="left")

        self._tree_node_map = {}

    def _node_label_and_children(self, node):
        node = resolve(self.parser, node) if self.parser else node
        if isinstance(node, ClassNode):
            children = [(n, v) for n, v in zip(node.member_names, node.values)]
            return f"{node.class_name}", children
        if isinstance(node, (ArrayNode, BinaryArrayNode)):
            children = [(str(i), it) for i, it in enumerate(node.items)]
            return f"[{len(node.items)} items]", children
        if isinstance(node, StringNode):
            return f'"{node.value}"', []
        if isinstance(node, NullNode):
            return "null", []
        return repr(node), []

    def _populate_tree_root(self):
        self.tree.delete(*self.tree.get_children())
        self._tree_node_map.clear()
        label, children = self._node_label_and_children(self.root_node)
        root_id = self.tree.insert("", "end", text=f"SaveData ({label})", open=True)
        self._tree_node_map[root_id] = (self.root_node, None)
        self._insert_children(root_id, children)

    def _insert_children(self, parent_id, children):
        for name, value in children:
            label, sub_children = self._node_label_and_children(value)
            is_leaf = not sub_children
            text = f"{name}: {label}" if is_leaf else f"{name} ({label})"
            item_id = self.tree.insert(parent_id, "end", text=text)
            self._tree_node_map[item_id] = (value, None)
            if sub_children:
                self.tree.insert(item_id, "end", text="...")

    def _on_tree_expand(self, event):
        item_id = self.tree.focus()
        children = self.tree.get_children(item_id)
        if len(children) == 1 and self.tree.item(children[0], "text") == "...":
            self.tree.delete(children[0])
            value, _ = self._tree_node_map[item_id]
            _, sub_children = self._node_label_and_children(value)
            self._insert_children(item_id, sub_children)

    def _on_tree_double_click(self, event):
        item_id = self.tree.identify_row(event.y)
        if not item_id or item_id not in self._tree_node_map:
            return
        value, _ = self._tree_node_map[item_id]
        resolved = resolve(self.parser, value) if self.parser else value
        is_leaf = isinstance(resolved, (int, float, bool, str, StringNode, NullNode))
        self._selected_item_id = item_id
        text = self.tree.item(item_id, "text")
        self.detail_label.config(text=text)
        if isinstance(resolved, StringNode):
            self.browser_edit_var.set(resolved.value)
        elif isinstance(resolved, NullNode):
            self.browser_edit_var.set("")
        elif isinstance(resolved, (int, float, bool)):
            self.browser_edit_var.set(str(resolved))
        else:
            self.browser_edit_var.set("")
        if not is_leaf:
            self._set_status("That field is a container (class/array) — expand it to see its "
                              "members; only leaf values (numbers/text/bool) can be edited here.")

    def _apply_browser_edit(self):
        item_id = getattr(self, "_selected_item_id", None)
        if not item_id or self.parser is None:
            return
        parent_item = self.tree.parent(item_id)
        if not parent_item:
            messagebox.showinfo("Cannot edit", "Cannot edit the root object directly.")
            return
        parent_node, _ = self._tree_node_map[parent_item]
        parent_node = resolve(self.parser, parent_node)
        text = self.tree.item(item_id, "text")
        field_name = text.split(":")[0].strip()
        new_text = self.browser_edit_var.get()
        try:
            if isinstance(parent_node, ClassNode):
                old = parent_node.get(field_name)
                old_resolved = resolve(self.parser, old)
                if isinstance(old_resolved, StringNode):
                    old_resolved.value = new_text
                else:
                    new_val = self._coerce(old_resolved, new_text)
                    parent_node.set(field_name, new_val)
            elif isinstance(parent_node, (ArrayNode, BinaryArrayNode)):
                idx = int(field_name)
                old = parent_node.items[idx]
                old_resolved = resolve(self.parser, old)
                if isinstance(old_resolved, StringNode):
                    old_resolved.value = new_text
                else:
                    parent_node.items[idx] = self._coerce(old_resolved, new_text)
            else:
                messagebox.showinfo("Cannot edit", "Unsupported container type.")
                return
        except (ValueError, KeyError) as e:
            messagebox.showerror("Invalid value", str(e))
            return
        self.dirty = True
        self._set_status(f"Edited {field_name} -> {new_text}  (unsaved changes)")
        self._populate_tree_root()

    def _coerce(self, old, text):
        if isinstance(old, bool):
            return text.strip().lower() in ("1", "true", "yes", "on")
        if isinstance(old, int):
            return int(float(text))
        if isinstance(old, float):
            return float(text)
        if isinstance(old, str):
            return text
        raise ValueError(f"Don't know how to set a value of type {type(old)}")

    # ---------------------------------------------------------- File ops
    def open_file(self):
        path = filedialog.askopenfilename(
            title="Open Data Center save",
            filetypes=[("Save files", "*.save"), ("All files", "*.*")])
        if not path:
            return
        try:
            with open(path, "rb") as f:
                data = f.read()
            self.parser = graph.load(data)
            self.root_node = self.parser.records[0]
        except Exception as e:
            messagebox.showerror("Failed to load save", str(e))
            return
        self.filepath = path
        self.dirty = False
        self._refresh_all()
        self._set_status(f"Loaded {os.path.basename(path)}")

    def _refresh_all(self):
        pd = resolve(self.parser, self.root_node.get("playerData"))
        for field, var in self.player_vars.items():
            var.set(str(pd.get(field)))

        bsd = resolve(self.parser, self.root_node.get("balanceSheetData"))
        for field, var in self.balance_vars.items():
            var.set(str(bsd.get(field)))
        self._refresh_records_tree()

        self.info_label.config(
            text=f"Save name: {resolve(self.parser, self.root_node.get('nameOfSave')).value}\n"
                 f"Version: {self.root_node.get('version')}\n"
                 f"Command center level: {self.root_node.get('commandCenterLevel')}")

        self._populate_tree_root()

    def save_file(self):
        if not self.filepath:
            return self.save_file_as()
        self._write_to(self.filepath, backup=True)

    def save_file_as(self):
        if not self.parser:
            messagebox.showinfo("Nothing to save", "Open a save file first.")
            return
        path = filedialog.asksaveasfilename(
            title="Save as", defaultextension=".save",
            filetypes=[("Save files", "*.save"), ("All files", "*.*")])
        if not path:
            return
        self._write_to(path, backup=False)
        self.filepath = path

    def _write_to(self, path, backup):
        try:
            if backup and os.path.exists(path):
                shutil.copyfile(path, path + ".bak")
            new_bytes = graph.dump(self.parser)
            with open(path, "wb") as f:
                f.write(new_bytes)
        except Exception as e:
            messagebox.showerror("Failed to save", str(e))
            return
        self.dirty = False
        self._set_status(f"Saved {os.path.basename(path)} "
                          f"({'backup written, ' if backup else ''}{len(new_bytes)} bytes)")


if __name__ == "__main__":
    app = SaveEditorApp()
    app.mainloop()
