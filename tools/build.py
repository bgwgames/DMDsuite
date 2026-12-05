"""Build a product from its checkbox file (spec layer 3).

    python tools/build.py first_call           validate + test + package to dist\
    python tools/build.py first_call --check   validate only, no packaging

A build that fails validation or tests is NOT packaged (spec rule 3).
"""
import json
import os
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

def load_product(name):
    with open(os.path.join(ROOT, "products", name, "product.json"), encoding="utf-8") as fh:
        return json.load(fh)

def add_dir(z, src, skip_pycache=True):
    for root, dirs, files in os.walk(src):
        if skip_pycache:
            dirs[:] = [d for d in dirs if d != "__pycache__"]
        for f in sorted(files):
            full = os.path.join(root, f)
            z.write(full, os.path.relpath(full, ROOT))

def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "first_call"
    check_only = "--check" in sys.argv
    product = load_product(name)
    from engine.plugins import PluginEngine, selected_plugins
    # The Plugin Engine checks the whole build BEFORE anything runs: unknown
    # plugins, declared dependencies, sub-plugins, plus every manifest against
    # the contract in engine/plugins/contract.py (tool cabinet, table/permission
    # namespacing, two plugins claiming one table). A plugin that breaks a rule
    # fails HERE - it can never reach a customer.
    # D14 scope: a product may carry its OWN plugins in products/<name>/
    # plugins/ - visible to that product only, same PLUGEN contract.
    extra_roots = []
    if os.path.isdir(os.path.join(ROOT, "products", name, "plugins")):
        extra_roots.append(os.path.join(ROOT, "products", name, "plugins"))
    probe = PluginEngine(None, None, product,
                          os.path.join(ROOT, "plugins"),
                          extra_roots=extra_roots)
    errors = probe.check()
    if errors:
        print("Invalid plugin combination - nothing packaged:")
        for e in errors:
            print("  " + e)
        sys.exit(1)
    sel = selected_plugins(product)
    print("Plugin combination OK: %s" % (", ".join(sorted(sel)) or "(none)"))
    for fid in sorted(sel):
        man = probe.discovered[fid][1]
        print("  %-16s tools: %-40s tables: %s" % (
            man["name"], ", ".join(man.get("capabilities", [])),
            ", ".join(man.get("tables", [])) or "(no data of its own)"))
    if check_only:
        return
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "tests"], cwd=ROOT)
    if r.returncode != 0:
        sys.exit("Tests failed - nothing packaged (spec rule 3).")
    dist = os.path.join(ROOT, "dist")
    os.makedirs(dist, exist_ok=True)
    out = os.path.join(dist, "%s-%s.zip" % (name, product.get("version", "0.1.0")))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        add_dir(z, os.path.join(ROOT, "engine"))
        z.write(os.path.join(ROOT, "plugins", "__init__.py"), "plugins/__init__.py")
        for fid in sel:
            add_dir(z, os.path.join(probe.root_for(fid),
                                    probe.discovered[fid][0]))
        z.write(os.path.join(ROOT, "run.py"), "run.py")
        z.write(os.path.join(ROOT, "products", name, "product.json"), "product.json")
    print("Packaged: %s" % out)

if __name__ == "__main__":
    main()
