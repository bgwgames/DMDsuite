"""Device move (spec 8b): one file carries a whole installation to another PC.

export_package() folds the WAL into the main database, then writes ONE zip
containing everything in data/, the product definition, and a manifest with
a SHA-256 hash of every file. import_package() checks EVERY hash before
writing anything - a corrupted or tampered file is refused and nothing
partial happens. The file travels by USB stick or email; no data touches
the internet.
"""
import hashlib
import json
import os
import time
import zipfile

MAGIC = "dispatch-engine-migration"
FORMAT_VERSION = 1

def _sha256(data):
    return hashlib.sha256(data).hexdigest()

def export_package(con, install_root, out_path):
    """Bundle data/ + product.json into one verified migration file."""
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # fold WAL into the main db first
    con.commit()
    data_dir = os.path.join(install_root, "data")
    manifest = {"magic": MAGIC, "format": FORMAT_VERSION,
                "created_at": time.time(), "files": {}}
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        if os.path.isdir(data_dir):
            for name in sorted(os.listdir(data_dir)):
                arc = "data/" + name
                with open(os.path.join(data_dir, name), "rb") as fh:
                    data = fh.read()
                z.writestr(arc, data)
                manifest["files"][arc] = _sha256(data)
        product_file = os.path.join(install_root, "product.json")
        if os.path.isfile(product_file):
            with open(product_file, "rb") as fh:
                data = fh.read()
            z.writestr("product.json", data)
            manifest["files"]["product.json"] = _sha256(data)
        z.writestr("manifest.json", json.dumps(manifest, indent=2))
    return out_path

def import_package(install_root, zip_path):
    """Verify every file's hash, then restore into a (new) installation folder."""
    with zipfile.ZipFile(zip_path) as z:
        manifest = json.loads(z.read("manifest.json"))
        if manifest.get("magic") != MAGIC or manifest.get("format") != FORMAT_VERSION:
            raise ValueError("Not a Dispatch Engine migration file, or an unknown format.")
        for arc in manifest["files"]:
            if _sha256(z.read(arc)) != manifest["files"][arc]:
                raise ValueError(
                    "File %s failed its integrity check - nothing was written." % arc)
        for arc, data in ((a, z.read(a)) for a in manifest["files"]):
            dest = os.path.join(install_root, arc)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(data)
    return sorted(manifest["files"])
