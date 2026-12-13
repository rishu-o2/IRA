import sys
import pathlib
# Put backend/ on sys.path first so "ira" is backend/ira, not the top-level shim package
project_root = pathlib.Path(__file__).resolve().parents[1]
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))
