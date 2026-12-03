"""Check script (no data read): Python version and which analysis packages are installed.

Run in the TRE: python3 env_check.py
"""
import sys, importlib

print("python", sys.version.split()[0])
for pkg in ("pandas", "numpy", "scipy", "statsmodels", "matplotlib", "seaborn", "sklearn", "pyarrow", "openpyxl"):
    try:
        m = importlib.import_module(pkg)
        print("  %s %s" % (pkg, getattr(m, "__version__", "installed")))
    except Exception:
        print("  %s not installed" % pkg)
