#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import string
from hashlib import sha256
from datetime import datetime

# UI
import ttkbootstrap as tb
from ttkbootstrap.constants import PRIMARY, SECONDARY, SUCCESS, DANGER
from tkinter import messagebox

# Mongo
from pymongo import MongoClient, errors

# ====== CONFIG ======
MONGO_URI  = "mongodb://localhost:27017/"
DB_NAME    = "carstripDB"
USERS_COLL = "usuarios"

def hash_pwd(pwd: str) -> str:
    return sha256(pwd.encode("utf-8")).hexdigest()

def is_sha256_hex(s: str) -> bool:
    hexdigits = set(string.hexdigits)
    return isinstance(s, str) and len(s) == 64 and all(c in hexdigits for c in s)

def mongo_connect():
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=3000)
    client.admin.command("ping")
    db = client[DB_NAME]
    users = db[USERS_COLL]
    users.create_index("usuario", unique=True)
    return client, db, users

class LoginApp(tb.Window):
    def __init__(self):
        super().__init__(title="Carstrip · Login", themename="darkly")
        self.geometry("420x270")
        self.resizable(False, False)

        # Conexión inicial
        self.client = self.db = self.users = None
        ok = self.ensure_mongo()

        # ===== UI =====
        frm = tb.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)

        self.lbl_status = tb.Label(frm, text=f"DB: {DB_NAME}.{USERS_COLL}",
                                   bootstyle=(SUCCESS if ok else DANGER))
        self.lbl_status.pack(anchor="w", pady=(0,8))

        card = tb.LabelFrame(frm, text="Acceso", bootstyle=PRIMARY)
        card.pack(fill="x")

        r1 = tb.Frame(card); r1.pack(fill="x", padx=8, pady=6)
        tb.Label(r1, text="Usuario").pack(side="left", padx=(0,8))
        self.ent_user = tb.Entry(r1, width=28)
        self.ent_user.pack(side="left", fill="x", expand=True)

        r2 = tb.Frame(card); r2.pack(fill="x", padx=8, pady=6)
        tb.Label(r2, text="Contraseña").pack(side="left", padx=(0,8))
        self.ent_pass = tb.Entry(r2, show="*", width=28)
        self.ent_pass.pack(side="left", fill="x", expand=True)

        r3 = tb.Frame(card); r3.pack(fill="x", padx=8, pady=10)
        self.btn_create = tb.Button(r3, text="Crear usuario", bootstyle=SUCCESS, command=self.create_user)
        self.btn_login  = tb.Button(r3, text="Iniciar sesión", bootstyle=PRIMARY, command=self.login)
        self.btn_create.pack(side="left")
        self.btn_login.pack(side="left", padx=8)

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, lambda: self.ent_user.focus_set())
        self.bind("<Return>", lambda _e: self.login())

    # --------- NUEVO: asegura conexión viva / reintenta si se cerró ---------
    def ensure_mongo(self) -> bool:
        try:
            if self.client is None:
                self.client, self.db, self.users = mongo_connect()
            else:
                # prueba que siga viva
                self.client.admin.command("ping")
            return True
        except Exception:
            # reintenta una vez creando nuevo cliente
            try:
                self.client, self.db, self.users = mongo_connect()
                return True
            except Exception as e2:
                self.client = self.db = self.users = None
                # si ya existe etiqueta, actualiza a rojo
                try:
                    self.lbl_status.configure(bootstyle=DANGER,
                                              text=f"DB: {DB_NAME}.{USERS_COLL} (sin conexión)")
                except Exception:
                    pass
                # muestra el error solo aquí en init; en acciones se mostrará por acción
                return False

    def _guard_connected(self) -> bool:
        """Úsalo al inicio de cada acción para reconectar si hace falta."""
        if self.ensure_mongo():
            # habilita botones y status en verde
            try:
                self.lbl_status.configure(bootstyle=SUCCESS, text=f"DB: {DB_NAME}.{USERS_COLL}")
                self.btn_create.configure(state="normal")
                self.btn_login.configure(state="normal")
            except Exception:
                pass
            return True
        else:
            messagebox.showerror("MongoDB", "No hay conexión a Mongo.")
            try:
                self.btn_create.configure(state="disabled")
                self.btn_login.configure(state="disabled")
            except Exception:
                pass
            return False

    def create_user(self):
        if not self._guard_connected():
            return
        u = self.ent_user.get().strip().lower()
        p = self.ent_pass.get()
        if len(u) < 3 or len(p) < 6:
            messagebox.showwarning("Validación", "Usuario (>=3) y contraseña (>=6).")
            return
        try:
            self.users.insert_one({
                "usuario": u,
                "password": hash_pwd(p),  # demo; en prod usa bcrypt
                "rol": "user",
                "createdAt": datetime.utcnow()
            })
            messagebox.showinfo("Carstrip", f"Usuario '{u}' creado.")
            self.ent_pass.delete(0, "end")
        except errors.DuplicateKeyError:
            messagebox.showerror("Carstrip", f"El usuario '{u}' ya existe.")
        except Exception as e:
            messagebox.showerror("MongoDB", f"Error insertando:\n{e}")

    def login(self):
        if not self._guard_connected():
            return
        u = self.ent_user.get().strip().lower()
        p = self.ent_pass.get()
        if not u or not p:
            messagebox.showwarning("Validación", "Captura usuario y contraseña.")
            return

        doc = self.users.find_one({"usuario": u})
        if not doc:
            messagebox.showerror("Carstrip", "Usuario no existe.")
            return

        stored = doc.get("password", "")
        if is_sha256_hex(stored):
            ok = (hash_pwd(p) == stored)
        else:
            ok = (p == stored)
            if ok:
                try:
                    self.users.update_one({"_id": doc["_id"]}, {"$set": {"password": hash_pwd(p)}})
                except Exception:
                    pass

        if ok:
            # Ocultamos login y abrimos HOME
            from home import open_home
            self.withdraw()
            open_home(self.client, current_user=u, parent=self)
        else:
            messagebox.showerror("Carstrip", "❌ Contraseña incorrecta.")

    def on_close(self):
        try:
            if self.client:
                self.client.close()
        finally:
            self.destroy()

if __name__ == "__main__":
    LoginApp().mainloop()
