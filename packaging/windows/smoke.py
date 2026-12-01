"""Exercise the installed backend and inspect the DLLs in the embedded process."""

import ctypes.util
import sys
from pathlib import Path

import cryptography
import django
import fido2
import numpy
import scipy
import waitress
import whitenoise
import xgboost
from psycopg import pq
from sklearn.tree import DecisionTreeClassifier


django.setup()
import bank.urls
import desktop.web
from bank.financial_deployment import deployment_policy

root = Path(sys.executable).resolve().parents[1]
modules = [Path(p) for p in ctypes.util.dllist() if p]
libpq = [p for p in modules if p.name.lower() == "libpq.dll"]
if pq.__impl__ != "python" or pq.version() != 180007 or libpq != [root / "postgres/bin/libpq.dll"]:
    raise RuntimeError(f"Unexpected Psycopg backend: {pq.__impl__}, {pq.version()}, {libpq}")
crt_names = {"msvcp140.dll", "vcomp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"}
crt = [p for p in modules if p.name.lower() in crt_names]
if {p.name.lower() for p in crt} != crt_names or any(not p.is_relative_to(root) for p in crt):
    raise RuntimeError(f"Unexpected Visual C++ runtime DLLs: {crt}")
if deployment_policy()["mode"] != "ml":
    raise RuntimeError("Bundled B179 model failed activation")
print("Verified packaged B179, Psycopg with libpq 18.7 and four application-local VC runtime DLLs.")
