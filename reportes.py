#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import csv
import math
import threading
import queue
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, filedialog

import ttkbootstrap as tb
from ttkbootstrap.constants import PRIMARY, SECONDARY, SUCCESS, INFO, WARNING
from pymongo import errors

DB_NAME   = "carstripDB"
VEHS_COLL = "Vehiculos"

TABLE_PROJECTION = {
    "_id": 0,
    "placa": 1, "marca": 1, "tipo": 1, "color": 1, "combustible": 1,
    "segmento": 1, "modelo": 1, "precio_dia": 1, "disponible": 1, "updatedAt": 1
}

INDEX_HINT = [("updatedAt", -1), ("placa", 1)]

def threaded(win):
    def deco(fn):
        def wrapper(*args, **kwargs):
            def worker():
                try:
                    fn(*args, **kwargs)
                except Exception as exc:
                    msg = f"{type(exc).__name__}: {exc}"
                    win.after(0, lambda m=msg: messagebox.showerror("Error", m))
            threading.Thread(target=worker, daemon=True).start()
        return wrapper
    return deco

def open_reportes(mongo_client, current_user="", parent=None):
    db   = mongo_client[DB_NAME]
    vehs = db[VEHS_COLL]

    tb.Style(theme="darkly")
    win = tb.Toplevel(parent) if parent else tb.Toplevel()
    win.title(f"Carstrip · Reportes (Usuario: {current_user})")
    win.geometry("1040x720")
    win.minsize(980, 680)

    deco = threaded(win)

    # ===== TOP BAR (Back + título) =====
    header = tb.Frame(win); header.pack(fill="x", padx=10, pady=(10,6))
    tb.Button(header, text="← Inicio", bootstyle=SECONDARY, command=lambda: go_home()).pack(side="left")
    tb.Label(header, text="Reportes y Cálculos", bootstyle=PRIMARY, font=("-size", 13, "-weight", "bold")).pack(side="left", padx=12)

    # ===== Panel de selección =====
    sel = tb.LabelFrame(win, text="Selecciona operación", bootstyle=INFO)
    sel.pack(fill="x", padx=10, pady=(6,6))

    # Definición de operaciones
    # id: {name, type: 'agg'|'find', build(params)->pipeline_or_filter, project, limit, needs}
    OPS = {
        "total": {
            "name": "1) Total de vehículos",
            "type": "agg",
            "build": lambda p: [
                {"$count": "total"}
            ],
            "columns": ["total"]
        },
        "disp": {
            "name": "2) Disponibles vs No disponibles (conteo)",
            "type": "agg",
            "build": lambda p: [
                {"$group": {"_id": "$disponible", "total": {"$sum": 1}}},
                {"$project": {"disponible": "$_id", "total": 1, "_id": 0}},
                {"$sort": {"disponible": -1}}
            ],
            "columns": ["disponible", "total"]
        },
        "avg_tipo": {
            "name": "3) Promedio de precio por tipo",
            "type": "agg",
            "build": lambda p: [
                {"$group": {"_id": "$tipo", "promedio_precio": {"$avg": "$precio_dia"}}},
                {"$project": {"tipo": "$_id", "promedio_precio": {"$round": ["$promedio_precio", 2]}, "_id": 0}},
                {"$sort": {"promedio_precio": -1}}
            ],
            "columns": ["tipo", "promedio_precio"]
        },
        "top_marcas": {
            "name": "4) Top N marcas por conteo",
            "needs": ["n_top"],
            "type": "agg",
            "build": lambda p: [
                {"$group": {"_id": "$marca", "total": {"$sum": 1}}},
                {"$project": {"marca": "$_id", "total": 1, "_id": 0}},
                {"$sort": {"total": -1}},
                {"$limit": int(p.get("n_top", 10))}
            ],
            "columns": ["marca", "total"]
        },
        "avg_marca": {
            "name": "5) Precio promedio por marca",
            "type": "agg",
            "build": lambda p: [
                {"$group": {"_id": "$marca", "promedio": {"$avg": "$precio_dia"}}},
                {"$project": {"marca": "$_id", "promedio": {"$round": ["$promedio", 2]}, "_id": 0}},
                {"$sort": {"promedio": -1}}
            ],
            "columns": ["marca", "promedio"]
        },
        "combustible_dist": {
            "name": "6) Conteo por combustible",
            "type": "agg",
            "build": lambda p: [
                {"$group": {"_id": "$combustible", "total": {"$sum": 1}}},
                {"$project": {"combustible": "$_id", "total": 1, "_id": 0}},
                {"$sort": {"total": -1}}
            ],
            "columns": ["combustible", "total"]
        },
        "por_decada": {
            "name": "7) Conteo por década (modelo)",
            "type": "agg",
            "build": lambda p: [
                {"$addFields": {"decada": {"$concat": [{"$substr": [{"$toString": "$modelo"}, 0, 3]}, "0s"]}}},
                {"$group": {"_id": "$decada", "total": {"$sum": 1}}},
                {"$project": {"decada": "$_id", "total": 1, "_id": 0}},
                {"$sort": {"decada": 1}}
            ],
            "columns": ["decada", "total"]
        },
        "rango_precio": {
            "name": "8) Vehículos por rango de precio",
            "needs": ["min_precio", "max_precio", "limit"],
            "type": "find",
            "build": lambda p: {
                "precio_dia": {
                    "$gte": float(p.get("min_precio", 0) or 0.0),
                    "$lte": float(p.get("max_precio", 1_000_000) or 1_000_000.0)
                }
            },
            "columns": list(TABLE_PROJECTION.keys() - {"_id"}),
            "limit": lambda p: int(p.get("limit", 200))
        },
        "rango_modelo_disp": {
            "name": "9) Disponibles por rango de modelo (año)",
            "needs": ["min_modelo", "max_modelo", "limit"],
            "type": "find",
            "build": lambda p: {
                "disponible": True,
                "modelo": {
                    "$gte": int(p.get("min_modelo", 2010) or 2010),
                    "$lte": int(p.get("max_modelo", 2026) or 2026),
                }
            },
            "columns": list(TABLE_PROJECTION.keys() - {"_id"}),
            "limit": lambda p: int(p.get("limit", 200))
        },
        "ultimos_actualizados": {
            "name": "10) Últimos N actualizados",
            "needs": ["n_top"],
            "type": "find",
            "build": lambda p: {},  # filtro vacío
            "columns": list(TABLE_PROJECTION.keys() - {"_id"}),
            "sort": [("updatedAt", -1), ("placa", 1)],
            "limit": lambda p: int(p.get("n_top", 200))
        },
    }

    op_ids = list(OPS.keys())
    op_names = [OPS[k]["name"] for k in op_ids]

    top = tb.Frame(sel); top.pack(fill="x", padx=10, pady=10)
    tb.Label(top, text="Operación:").pack(side="left", padx=(0,8))
    var_op = tk.StringVar(value=op_ids[0])
    cmb_op = tb.Combobox(top, values=op_names, state="readonly", width=42)
    cmb_op.current(0)
    cmb_op.pack(side="left")

    # --- Parámetros dinámicos ---
    params = {}
    param_frame = tb.Frame(sel); param_frame.pack(fill="x", padx=10, pady=(0,10))

    def rebuild_params(op_key):
        # limpia
        for w in param_frame.winfo_children():
            w.destroy()
        params.clear()

        needs = OPS[op_key].get("needs", [])
        if not needs:
            tb.Label(param_frame, text="(Esta operación no requiere parámetros.)", bootstyle=SECONDARY).pack(anchor="w")
            return

        row = 0
        def add_param(label, key, width=12):
            nonlocal row
            tb.Label(param_frame, text=label).grid(row=row, column=0, sticky="w", padx=(0,8), pady=4)
            e = tb.Entry(param_frame, width=width)
            e.grid(row=row, column=1, sticky="w", pady=4)
            params[key] = e
            row += 1

        # mapea nombres bonitos
        for n in needs:
            if n == "n_top":
                add_param("N (límite)", "n_top")
                params["n_top"].insert(0, "10")
            elif n == "min_precio":
                add_param("Precio mín.", "min_precio"); params["min_precio"].insert(0, "0")
            elif n == "max_precio":
                add_param("Precio máx.", "max_precio"); params["max_precio"].insert(0, "1000000")
            elif n == "limit":
                add_param("Límite", "limit"); params["limit"].insert(0, "200")
            elif n == "min_modelo":
                add_param("Modelo mín.", "min_modelo"); params["min_modelo"].insert(0, "2010")
            elif n == "max_modelo":
                add_param("Modelo máx.", "max_modelo"); params["max_modelo"].insert(0, "2026")

    def current_op_key():
        name = cmb_op.get()
        # buscar por nombre
        for k, v in OPS.items():
            if v["name"] == name:
                return k
        return op_ids[0]

    rebuild_params(current_op_key())

    def on_op_change(_e):
        rebuild_params(current_op_key())

    cmb_op.bind("<<ComboboxSelected>>", on_op_change)

    # ===== Resultados =====
    box = tb.LabelFrame(win, text="Resultados", bootstyle=INFO)
    box.pack(fill="both", expand=True, padx=10, pady=6)

    tree = tb.Treeview(box, columns=[], show="headings", height=20, bootstyle=INFO)
    tree.pack(side="left", fill="both", expand=True)
    vsb = tb.Scrollbar(box, orient="vertical", command=tree.yview, bootstyle=INFO)
    tree.configure(yscroll=vsb.set); vsb.pack(side="right", fill="y")

    footer = tb.Frame(win); footer.pack(fill="x", padx=10, pady=(0,10))
    btn_exec   = tb.Button(footer, text="Ejecutar", bootstyle=PRIMARY)
    btn_export = tb.Button(footer, text="Exportar CSV", bootstyle=SECONDARY)
    btn_back   = tb.Button(footer, text="← Inicio", bootstyle=SECONDARY, command=lambda: go_home())
    btn_exec.pack(side="left")
    btn_export.pack(side="left", padx=8)
    btn_back.pack(side="right")

    # ===== helpers =====
    def go_home():
        if parent: parent.deiconify()
        win.destroy()

    def render_table(rows, columns):
        tree.delete(*tree.get_children())
        tree["columns"] = columns
        for c in columns:
            tree.heading(c, text=c)
            tree.column(c, width=120, anchor="w")
        # incremental
        q = queue.Queue()
        for r in rows:
            # asegura orden de columnas
            values = [r.get(c, "") for c in columns]
            q.put(values)

        def pump():
            added = 0
            while not q.empty() and added < 300:
                tree.insert("", "end", values=q.get())
                added += 1
            if not q.empty():
                win.after(1, pump)
        pump()

    @deco
    def run_operation():
        key = current_op_key()
        spec = OPS[key]
        needs = spec.get("needs", [])
        p = {}
        for n in needs:
            p[n] = params[n].get().strip()

        try:
            if spec["type"] == "agg":
                pipeline = spec["build"](p)
                docs = list(
                    db[VEHS_COLL].aggregate(pipeline, allowDiskUse=True, maxTimeMS=8000)
                )
            else:  # find
                filtro = spec["build"](p)
                limit  = spec.get("limit", lambda _p: 200)(p) if callable(spec.get("limit")) else spec.get("limit", 200)
                sort   = spec.get("sort", [("updatedAt",-1),("placa",1)])
                cur = (db[VEHS_COLL].find(filtro, projection=TABLE_PROJECTION, max_time_ms=8000)
                                    .hint(INDEX_HINT)
                                    .sort(sort)
                                    .limit(int(limit))
                                    .batch_size(200))
                docs = list(cur)

            # columnas
            columns = spec["columns"]
            # normaliza boolean -> str para Treeview
            rows = []
            for d in docs:
                r = {}
                for c in columns:
                    val = d.get(c, "")
                    if isinstance(val, bool):
                        val = "True" if val else "False"
                    r[c] = val
                rows.append(r)

            win.after(0, lambda: render_table(rows, columns))

        except errors.PyMongoError as e:
            win.after(0, lambda m=str(e): messagebox.showerror("MongoDB", m))
        except Exception as e:
            win.after(0, lambda m=str(e): messagebox.showerror("Error", m))

    def export_csv():
        if not tree.get_children():
            messagebox.showinfo("Exportar", "No hay resultados para exportar.")
            return
        cols = tree["columns"]
        path = filedialog.asksaveasfilename(
            title="Guardar CSV",
            defaultextension=".csv",
            filetypes=[("CSV","*.csv")]
        )
        if not path: return
        try:
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(cols)
                for iid in tree.get_children():
                    w.writerow(tree.item(iid, "values"))
            messagebox.showinfo("Exportar", f"CSV guardado en:\n{path}")
        except Exception as e:
            messagebox.showerror("Exportar", f"No se pudo guardar:\n{e}")

    btn_exec.configure(command=run_operation)
    btn_export.configure(command=export_csv)

    def on_close():
        if parent: parent.deiconify()
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", on_close)
