#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import ttkbootstrap as tb
from ttkbootstrap.constants import PRIMARY, SUCCESS, DANGER
from tkinter import messagebox

def open_home(mongo_client, current_user="", parent=None):
    """Menú principal: CRUD y Reportes."""
    win = tb.Toplevel(parent) if parent else tb.Toplevel()
    tb.Style(theme="darkly")
    win.title(f"Carstrip · Inicio ({current_user})")
    win.geometry("520x300")
    win.resizable(False, False)

    # ======== Funciones ========
    def open_crud():
        win.withdraw()
        from crud_vehiculos import open_crud
        open_crud(mongo_client, current_user=current_user, parent=win)

    def open_reportes():
        win.withdraw()
        from reportes import open_reportes
        open_reportes(mongo_client, current_user=current_user, parent=win)

    def logout():
        """Cerrar sesión correctamente y volver al login."""
        try:
            if mongo_client:
                mongo_client.close()
        except Exception:
            pass
        if parent:
            # Reactiva y limpia el login
            parent.deiconify()
            try:
                parent.ent_user.delete(0, "end")
                parent.ent_pass.delete(0, "end")
                parent.ent_user.focus_set()
            except Exception:
                pass
        win.destroy()

    # ======== UI ========
    frm = tb.Frame(win, padding=20)
    frm.pack(fill="both", expand=True)

    tb.Label(
        frm, text=f"Bienvenido, {current_user}",
        bootstyle=PRIMARY, font=("-size", 14, "-weight", "bold")
    ).pack(pady=(0, 14))

    tb.Button(frm, text="CRUD de Vehículos", width=28,
              bootstyle=SUCCESS, command=open_crud).pack(pady=8)
    tb.Button(frm, text="Reportes y Cálculos", width=28,
              bootstyle=PRIMARY, command=open_reportes).pack(pady=8)

    tb.Button(frm, text="Cerrar sesión", width=18,
              bootstyle=DANGER, command=logout).pack(pady=(18, 0))

    def on_close():
        """Si cierra la ventana desde la X, vuelve al login."""
        logout()

    win.protocol("WM_DELETE_WINDOW", on_close)
