# -*- coding: utf-8 -*-
"""
Carstrip · CRUD de Vehículos (Tkinter + MongoDB) con ttkbootstrap
Optimizado para recursos:
- Paginación por keyset (updatedAt DESC, placa ASC)
- Hilos + render incremental en Treeview
- Proyección, hint, batch_size configurable y maxTimeMS
- Prefetch de la siguiente página
- Perfiles ECO / BALANCED / TURBO

Layout corregido:
- Contenedor inferior fijo (form + paginador) para que no se corte
- Treeview es el único que expande
"""

import math
import threading
import queue
import tkinter as tk
from datetime import datetime
from tkinter import messagebox

import ttkbootstrap as tb
from ttkbootstrap.constants import PRIMARY, SECONDARY, SUCCESS, INFO, WARNING, DANGER
from pymongo import errors

DB_NAME   = "carstripDB"
VEHS_COLL = "Vehiculos"

TIPOS        = ["sedan", "suv", "hatchback", "pickup", "coupe", "van"]
COMBUSTIBLES = ["magna", "diesel", "premium", "electrico"]
SEGMENTOS    = ["gama baja", "gama media", "gama lujo"]

FIELDS = [
    ("placa", True),
    ("marca", True),
    ("tipo", True),
    ("color", False),
    ("combustible", True),
    ("segmento", False),
    ("modelo", False),
    ("precio_dia", True),
    ("disponible", False),
]

TABLE_PROJECTION = {
    "_id": 0,
    "placa": 1, "marca": 1, "tipo": 1, "color": 1, "combustible": 1,
    "segmento": 1, "modelo": 1, "precio_dia": 1, "disponible": 1, "updatedAt": 1
}

INDEX_HINT = [("updatedAt", -1), ("placa", 1)]  # crea este índice compuesto en Mongo

# -------- util threading decorator --------
def threaded(win):
    """Crea un decorador para ejecutar en hilo y reportar errores sin bloquear UI."""
    def deco(fn):
        def wrapper(*args, **kwargs):
            def worker():
                try:
                    fn(*args, **kwargs)
                except Exception as exc:
                    msg = f"{type(exc).__name__}: {exc}"
                    # capturamos msg antes del lambda para evitar NameError
                    win.after(0, lambda m=msg: messagebox.showerror("Error", m))
            threading.Thread(target=worker, daemon=True).start()
        return wrapper
    return deco

def open_crud(mongo_client, current_user="", parent=None):
    db   = mongo_client[DB_NAME]
    vehs = db[VEHS_COLL]
    vehs.create_index("placa", unique=True)

    tb.Style(theme="darkly")
    win = tb.Toplevel(parent) if parent else tb.Toplevel()
    win.title(f"Carstrip · Vehículos (Usuario: {current_user})")

    # Tamaño y mínimos un poco mayores para que no tape el footer (macOS)
    win.geometry("1120x780")
    win.minsize(1060, 740)

    # --- Barra superior: Back a Inicio ---
    top_header = tb.Frame(win)
    top_header.pack(fill="x", padx=10, pady=(10,6))
    tb.Button(top_header, text="← Inicio", bootstyle=SECONDARY,
              command=lambda: on_close()).pack(side="left")
    tb.Label(top_header, text="CRUD de Vehículos",
             bootstyle=PRIMARY, font=("-size", 13, "-weight", "bold")).pack(side="left", padx=12)

    # ===== Estados =====
    page_size_var   = tk.IntVar(value=100)      # tamaño de página (cuántos muestras)
    batch_size_var  = tk.IntVar(value=200)      # batch del cursor (rendimiento/red)
    total_var       = tk.IntVar(value=0)
    USE_KEYSET      = True
    current_anchor  = None                      # (updatedAt, placa)
    last_stack      = []                        # anclas anteriores (historial)
    last_filter     = {"__init__": True}

    # prefetch cache
    prefetch_cache  = {"rows": None, "anchor": None, "valid": False}
    prefetch_lock   = threading.Lock()

    # ===== Filtros =====
    topbar = tb.Frame(win)
    topbar.pack(fill="x", padx=10, pady=(0,6))

    tb.Label(topbar, text="Buscar (placa/marca/tipo)").pack(side="left", padx=(0,8))
    ent_q = tb.Entry(topbar, width=32); ent_q.pack(side="left")

    var_only_av = tk.BooleanVar(value=False)
    tb.Checkbutton(topbar, text="Solo disponibles", variable=var_only_av, bootstyle=SUCCESS).pack(side="left", padx=10)

    tb.Label(topbar, text="page_size").pack(side="left", padx=(16,6))
    cmb_size = tb.Combobox(topbar, state="readonly", width=7, values=[50,100,200,500,1000], textvariable=page_size_var, bootstyle=INFO)
    cmb_size.pack(side="left")

    tb.Label(topbar, text="batch_size").pack(side="left", padx=(16,6))
    cmb_batch = tb.Combobox(topbar, state="readonly", width=7, values=[50,100,200,500,1000], textvariable=batch_size_var, bootstyle=INFO)
    cmb_batch.pack(side="left")

    # perfiles de rendimiento
    def set_profile(name):
        if name == "ECO":
            page_size_var.set(100); batch_size_var.set(100)
        elif name == "BALANCED":
            page_size_var.set(200); batch_size_var.set(200)
        else:  # TURBO
            page_size_var.set(500); batch_size_var.set(500)
        recalc_total_and_first_page()

    tb.Label(topbar, text="Perfil:").pack(side="left", padx=(16,6))
    tb.Button(topbar, text="ECO", bootstyle=SECONDARY, command=lambda: set_profile("ECO")).pack(side="left", padx=2)
    tb.Button(topbar, text="BALANCED", bootstyle=PRIMARY,  command=lambda: set_profile("BALANCED")).pack(side="left", padx=2)
    tb.Button(topbar, text="TURBO", bootstyle=WARNING,    command=lambda: set_profile("TURBO")).pack(side="left", padx=2)

    btn_search = tb.Button(topbar, text="Buscar", bootstyle=PRIMARY)
    btn_clear  = tb.Button(topbar, text="Limpiar", bootstyle=SECONDARY)
    btn_search.pack(side="left", padx=8)
    btn_clear.pack(side="left", padx=4)

    # ===== Centro (solo la tabla expande) =====
    center = tb.Frame(win)
    center.pack(fill="both", expand=True, padx=10, pady=6)

    cols = ("placa","marca","tipo","color","combustible","segmento","modelo","precio_dia","disponible","updatedAt")
    box = tb.LabelFrame(center, text="Resultados", bootstyle=INFO)
    box.pack(fill="both", expand=True)

    # Altura menor para evitar empujar el footer
    tree = tb.Treeview(box, columns=cols, show="headings", height=18, bootstyle=INFO)
    for c in cols:
        tree.heading(c, text=c)
        tree.column(c, width=110 if c!="placa" else 130, anchor="w")
    tree.pack(side="left", fill="both", expand=True)

    vsb = tb.Scrollbar(box, orient="vertical", command=tree.yview, bootstyle=INFO)
    tree.configure(yscroll=vsb.set)
    vsb.pack(side="right", fill="y")

    # ===== Contenedor inferior fijo (form + pager) =====
    bottom = tb.Frame(win)
    bottom.pack(side="bottom", fill="x", padx=10, pady=(0,10))

    # ----- Formulario -----
    form = tb.LabelFrame(bottom, text="Datos del vehículo", bootstyle=SECONDARY)
    form.pack(fill="x")
    grid = tb.Frame(form); grid.pack(fill="x", padx=8, pady=8)

    vars_ = {}
    r = 0
    for key, required in FIELDS:
        tb.Label(grid, text=key).grid(row=r, column=0, sticky="w", padx=(0,8), pady=4)
        if key == "tipo":
            w = tb.Combobox(grid, values=TIPOS, state="readonly", bootstyle=INFO)
        elif key == "combustible":
            w = tb.Combobox(grid, values=COMBUSTIBLES, state="readonly", bootstyle=INFO)
        elif key == "segmento":
            w = tb.Combobox(grid, values=SEGMENTOS, state="readonly", bootstyle=INFO)
        elif key == "disponible":
            v = tk.BooleanVar(value=True)
            w = tb.Checkbutton(grid, variable=v, bootstyle=SUCCESS)
            vars_[key] = v
            w.grid(row=r, column=1, sticky="w", pady=4); r += 1; continue
        else:
            w = tb.Entry(grid)
        w.grid(row=r, column=1, sticky="ew", pady=4)
        vars_[key] = w
        r += 1
    grid.columnconfigure(1, weight=1)

    # ----- Botonera CRUD -----
    btns = tb.Frame(form); btns.pack(fill="x", padx=8, pady=(0,8))
    btn_new = tb.Button(btns, text="Nuevo",       bootstyle=INFO)
    btn_save = tb.Button(btns, text="Guardar",    bootstyle=SUCCESS)
    btn_upd  = tb.Button(btns, text="Actualizar", bootstyle=WARNING)
    btn_del  = tb.Button(btns, text="Eliminar",   bootstyle=DANGER)
    btn_new.pack(side="left"); btn_save.pack(side="left", padx=6)
    btn_upd.pack(side="left", padx=6); btn_del.pack(side="left", padx=6)

    # ----- Paginación (siempre visible) -----
    pager = tb.Frame(bottom)
    pager.pack(fill="x", pady=(8,0))
    btn_first = tb.Button(pager, text="⏮ Primera",   bootstyle=SECONDARY)
    btn_prev  = tb.Button(pager, text="◀ Anterior",  bootstyle=SECONDARY)
    btn_next  = tb.Button(pager, text="Siguiente ▶", bootstyle=PRIMARY)
    btn_last  = tb.Button(pager, text="Última ⏭",    bootstyle=PRIMARY)
    btn_first.pack(side="left"); btn_prev.pack(side="left", padx=(6,12))
    btn_next.pack(side="right"); btn_last.pack(side="right", padx=(12,0))
    lbl_info = tb.Label(pager, text="Página 1 · Total: 0"); lbl_info.pack(side="right")

    # ===== Helpers =====
    def build_filter():
        q = ent_q.get().strip()
        only = var_only_av.get()
        filtro = {}
        if q:
            filtro = {"$or":[
                {"placa": {"$regex": q, "$options":"i"}},
                {"marca": {"$regex": q, "$options":"i"}},
                {"tipo":  {"$regex": q, "$options":"i"}},
            ]}
        if only:
            filtro = {"$and":[filtro, {"disponible": True}]} if filtro else {"disponible": True}
        return filtro

    def update_pager_label(approx_page=None):
        total = total_var.get()
        size  = page_size_var.get()
        page  = (len(last_stack)+1) if approx_page is None else approx_page
        pages = max(1, math.ceil(total / max(1, size)))
        lbl_info.config(text=f"Página {page} de {pages} · Total: {total:,}")
        btn_first.config(state=("disabled" if len(last_stack)==0 else "normal"))
        btn_prev.config(state=("disabled" if len(last_stack)==0 else "normal"))

    # ---- render incremental para no congelar UI ----
    def render_rows_incremental(rows, chunk=200):
        tree.delete(*tree.get_children())
        q = queue.Queue()
        for r in rows:
            q.put(r)
        def pump():
            added = 0
            while not q.empty() and added < chunk:
                tree.insert("", "end", values=q.get())
                added += 1
            if not q.empty():
                win.after(1, pump)
        pump()

    # ---- consultas de página (keyset/skip-limit) ----
    def query_page_keyset(filtro, anchor, size, batch_size):
        keyset_filter = dict(filtro) if filtro else {}
        if anchor:
            au, ap = anchor
            extra = {"$or":[
                {"updatedAt": {"$lt": au}},
                {"$and":[ {"updatedAt": au}, {"placa": {"$gt": ap}} ]}
            ]}
            keyset_filter = {"$and":[keyset_filter, extra]} if keyset_filter else extra

        cur = (vehs.find(keyset_filter, projection=TABLE_PROJECTION, max_time_ms=8_000)
                    .hint(INDEX_HINT)
                    .sort([("updatedAt",-1),("placa",1)])
                    .limit(int(size))
                    .batch_size(int(batch_size)))

        docs = list(cur)
        rows = [(
            d.get("placa",""), d.get("marca",""), d.get("tipo",""), d.get("color",""),
            d.get("combustible",""), d.get("segmento",""), d.get("modelo",""),
            d.get("precio_dia",""), str(d.get("disponible", True)), d.get("updatedAt","")
        ) for d in docs]

        new_anchor = None
        if docs:
            ld = docs[-1]
            new_anchor = (ld.get("updatedAt"), ld.get("placa"))
        return rows, new_anchor, len(docs)

    def query_page_skiplimit(filtro, page, size, batch_size):
        size = int(size); page = max(1, int(page)); skip = (page-1) * size
        cur = (vehs.find(filtro, projection=TABLE_PROJECTION, max_time_ms=8_000)
                    .hint(INDEX_HINT)
                    .sort([("updatedAt",-1),("placa",1)])
                    .skip(skip).limit(size)
                    .batch_size(int(batch_size)))
        docs = list(cur)
        rows = [(
            d.get("placa",""), d.get("marca",""), d.get("tipo",""), d.get("color",""),
            d.get("combustible",""), d.get("segmento",""), d.get("modelo",""),
            d.get("precio_dia",""), str(d.get("disponible", True)), d.get("updatedAt","")
        ) for d in docs]
        return rows, None, len(docs)

    # ---- prefetch siguiente página ----
    def kick_prefetch(filtro, anchor, size, batch_size):
        def work():
            try:
                rows, na, got = query_page_keyset(filtro, anchor, size, batch_size) if USE_KEYSET \
                                else query_page_skiplimit(filtro, anchor or 1, size, batch_size)
                with prefetch_lock:
                    prefetch_cache["rows"]   = rows
                    prefetch_cache["anchor"] = na if USE_KEYSET else None
                    prefetch_cache["valid"]  = True if got > 0 else False
            except Exception:
                with prefetch_lock:
                    prefetch_cache["valid"] = False
        threading.Thread(target=work, daemon=True).start()

    def consume_prefetch():
        with prefetch_lock:
            if prefetch_cache.get("valid"):
                rows = prefetch_cache["rows"]
                na   = prefetch_cache["anchor"]
                prefetch_cache["valid"] = False
                return rows, na
        return None, None

    deco = threaded(win)

    @deco
    def recalc_total_and_first_page():
        nonlocal last_filter, current_anchor
        filtro = build_filter()
        # conteo más barato si no hay filtro
        if filtro and filtro != last_filter:
            total = vehs.count_documents(filtro)
        elif not filtro:
            total = vehs.estimated_document_count()
        else:
            total = total_var.get()

        last_filter = dict(filtro)
        current_anchor = None
        last_stack.clear()
        win.after(0, lambda: total_var.set(total))

        size  = page_size_var.get()
        batch = batch_size_var.get()
        rows, new_anchor, _ = query_page_keyset(filtro, None, size, batch) if USE_KEYSET \
                              else query_page_skiplimit(filtro, 1, size, batch)

        # render incremental
        win.after(0, lambda r=rows: render_rows_incremental(r))
        win.after(0, lambda: update_pager_label(approx_page=1))
        current_anchor = new_anchor

        # prefetch de siguiente página
        kick_prefetch(filtro, current_anchor, size, batch)

    # ========= CORREGIDO: avanzar incrementa página correctamente =========
    @deco
    def go_next_async():
        nonlocal current_anchor
        size  = page_size_var.get()
        batch = batch_size_var.get()
        filtro = build_filter()

        # siempre avanzamos el stack para que el label muestre la página correcta
        last_stack.append(current_anchor)

        # intenta consumir prefetch primero
        rows, na = consume_prefetch()
        if rows is None:
            # sin prefetch válido → consulta normal desde el anchor actual
            if USE_KEYSET:
                rows, na, got = query_page_keyset(filtro, current_anchor, size, batch)
            else:
                # si usaras skip/limit, calcularías page = len(last_stack)+1
                rows, _, got = query_page_skiplimit(filtro, len(last_stack)+1, size, batch)

            if got == 0:
                # no hay más → revertimos el push
                if last_stack:
                    last_stack.pop()
                return

        # Render y actualiza ancla
        win.after(0, lambda r=rows: render_rows_incremental(r))
        if USE_KEYSET:
            current_anchor = na
        win.after(0, update_pager_label)

        # prefetch de la próxima
        kick_prefetch(filtro, current_anchor if USE_KEYSET else None, size, batch)

    @deco
    def go_prev_async():
        nonlocal current_anchor
        size  = page_size_var.get()
        batch = batch_size_var.get()
        filtro = build_filter()

        if USE_KEYSET:
            if not last_stack:
                return
            prev_anchor = last_stack.pop()
            rows, new_anchor, _ = query_page_keyset(filtro, prev_anchor, size, batch)
            win.after(0, lambda r=rows: render_rows_incremental(r))
            current_anchor = new_anchor
            win.after(0, update_pager_label)
            kick_prefetch(filtro, current_anchor, size, batch)
        else:
            # en skip/limit llevarías contador de página
            pass

    @deco
    def go_first_async():
        nonlocal current_anchor, last_stack
        size  = page_size_var.get()
        batch = batch_size_var.get()
        filtro = build_filter()
        rows, new_anchor, _ = query_page_keyset(filtro, None, size, batch) if USE_KEYSET \
                              else query_page_skiplimit(filtro, 1, size, batch)
        win.after(0, lambda r=rows: render_rows_incremental(r))
        current_anchor = new_anchor
        last_stack.clear()
        win.after(0, lambda: update_pager_label(approx_page=1))
        kick_prefetch(filtro, current_anchor, size, batch)

    @deco
    def go_last_async():
        # Para keyset, avanzar por bloques hasta agotarse (cuidado en colecciones enormes)
        nonlocal current_anchor, last_stack
        size  = page_size_var.get()
        batch = batch_size_var.get()
        filtro = build_filter()
        total = total_var.get()
        pages = max(1, math.ceil(total / max(1, size)))

        anchor = None
        stack_tmp = []
        rows = []; new_anchor = None
        while True:
            rs, na, g = query_page_keyset(filtro, anchor, size, batch)
            if g == 0:
                break
            rows, new_anchor = rs, na
            stack_tmp.append(anchor)
            anchor = na
            if g < size:
                break

        if rows:
            win.after(0, lambda r=rows: render_rows_incremental(r))
            current_anchor = new_anchor
            last_stack = stack_tmp
            win.after(0, lambda: update_pager_label(approx_page=pages))
            kick_prefetch(filtro, current_anchor, size, batch)

    # ===== CRUD =====
    def get_form():
        data = {}
        for k, _ in FIELDS:
            if k == "disponible":
                data[k] = bool(vars_[k].get())
            else:
                val = vars_[k].get().strip() if hasattr(vars_[k], "get") else ""
                data[k] = val
        if data.get("placa"): data["placa"] = data["placa"].upper()
        if data.get("modelo"):
            try: data["modelo"] = int(data["modelo"])
            except ValueError: raise ValueError("Modelo debe ser numérico (año).")
        if data.get("precio_dia"):
            try: data["precio_dia"] = float(data["precio_dia"])
            except ValueError: raise ValueError("precio_dia debe ser numérico.")
        return data

    def clear_form():
        for k, _ in FIELDS:
            if k == "disponible":
                vars_[k].set(True)
            else:
                if hasattr(vars_[k], "delete"): vars_[k].delete(0, tk.END)
        tree.selection_remove(tree.selection())

    def fill_form_from_row(item_values):
        keys = ("placa","marca","tipo","color","combustible","segmento","modelo","precio_dia","disponible","updatedAt")
        row = dict(zip(keys, item_values))
        for k, _ in FIELDS:
            if k == "disponible":
                vars_[k].set(row.get(k) in (True, "True"))
            else:
                if hasattr(vars_[k], "delete"):
                    vars_[k].delete(0, tk.END)
                    vars_[k].insert(0, str(row.get(k,"")))

    tree.bind("<<TreeviewSelect>>", lambda _e: (tree.selection() and fill_form_from_row(tree.item(tree.selection()[0], "values"))))

    def refresh_current_page():
        # recarga la página actual desde el anchor previo (top de la pila)
        size  = page_size_var.get()
        batch = batch_size_var.get()
        filtro = build_filter()
        @threaded(win)
        def _r():
            nonlocal current_anchor
            anchor = last_stack[-1] if last_stack else None
            rows, new_anchor, _ = query_page_keyset(filtro, anchor, size, batch)
            win.after(0, lambda r=rows: render_rows_incremental(r))
            current_anchor = new_anchor
            win.after(0, update_pager_label)
            kick_prefetch(filtro, current_anchor, size, batch)
        _r()

    def save():
        try:
            data = get_form()
        except ValueError as e:
            messagebox.showwarning("Validación", str(e)); return
        required = [k for k, req in FIELDS if req]
        missing = [k for k in required if not data.get(k)]
        if missing:
            messagebox.showwarning("Validación", f"Faltan: {', '.join(missing)}"); return
        data.setdefault("createdAt", datetime.utcnow())
        data["updatedAt"] = datetime.utcnow()
        try:
            vehs.insert_one(data)
            messagebox.showinfo("Vehículos", "Vehículo guardado.")
            recalc_total_and_first_page()
            clear_form()
        except errors.DuplicateKeyError:
            messagebox.showerror("Vehículos", "Placa duplicada (ya existe).")
        except Exception as e:
            messagebox.showerror("MongoDB", f"Error guardando:\n{e}")

    def update():
        placa = vars_["placa"].get().strip().upper()
        if not placa:
            messagebox.showwarning("Validación", "Indica la placa a actualizar."); return
        try:
            data = get_form()
        except ValueError as e:
            messagebox.showwarning("Validación", str(e)); return
        data["updatedAt"] = datetime.utcnow()
        try:
            res = vehs.update_one({"placa": placa}, {"$set": data})
            if res.matched_count:
                messagebox.showinfo("Vehículos", "Vehículo actualizado.")
                refresh_current_page()
            else:
                messagebox.showwarning("Vehículos", "No se encontró esa placa.")
        except Exception as e:
            messagebox.showerror("MongoDB", f"Error actualizando:\n{e}")

    def delete():
        placa = vars_["placa"].get().strip().upper()
        if not placa:
            messagebox.showwarning("Validación", "Indica la placa a eliminar."); return
        if not messagebox.askyesno("Confirmar", f"¿Eliminar vehículo {placa}?"): return
        try:
            res = vehs.delete_one({"placa": placa})
            if res.deleted_count:
                messagebox.showinfo("Vehículos", "Vehículo eliminado.")
                recalc_total_and_first_page()
                clear_form()
            else:
                messagebox.showwarning("Vehículos", "No se encontró esa placa.")
        except Exception as e:
            messagebox.showerror("MongoDB", f"Error eliminando:\n{e}")

    # ===== Eventos =====
    btn_search.configure(command=recalc_total_and_first_page)
    btn_clear.configure(command=lambda: (ent_q.delete(0, "end"), var_only_av.set(False), recalc_total_and_first_page()))
    cmb_size.bind("<<ComboboxSelected>>", lambda _e: recalc_total_and_first_page())
    cmb_batch.bind("<<ComboboxSelected>>", lambda _e: recalc_total_and_first_page())

    btn_first.configure(command=go_first_async)
    btn_prev.configure(command=go_prev_async)
    btn_next.configure(command=go_next_async)
    btn_last.configure(command=go_last_async)

    btn_new.configure(command=clear_form)
    btn_save.configure(command=save)
    btn_upd.configure(command=update)
    btn_del.configure(command=delete)

    # carga inicial
    recalc_total_and_first_page()

    def on_close():
        if parent: parent.deiconify()
        win.destroy()
    win.protocol("WM_DELETE_WINDOW", on_close)
