"""Upload a converted panorama package to the web server via SFTP.

Safety rules:
  * dry run first: `--dry-run` shows every planned operation and checks the server,
    but changes nothing
  * never overwrites a panorama: if panos/<name>/ already exists on the server, it stops
  * the shared viewer.html is uploaded only if missing, or with --update-viewer
    (the old one is then kept as viewer_<timestamp>.html)
  * reference.hdr (comparison copy) is never uploaded
  * every real upload is appended to upload_log.jsonl
  * connects only to a server whose key is known (--trust-host, once per server)

Remote layout (below remote_root):
  viewer.html
  panos/<name>/index.html   short link page  ->  <base_url>panos/<name>/
  panos/<name>/pano.json, base.webp, gain.webp

Configuration: upload_config.json (copy upload_config.example.json and fill in).

Usage:
  .venv/Scripts/python upload.py web/<name> [--dry-run] [--update-viewer] [--offline]
  .venv/Scripts/python upload.py web/<name> --update-meta [--dry-run]   (only pano.json, e.g. new exposure)
  .venv/Scripts/python upload.py --trust-host                             (once per server: check and remember its key)
"""
import argparse
import base64
import datetime
import hashlib
import html
import json
import os
import posixpath
import socket
import stat
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.environ.get("HDRPANO_UPLOAD_CONFIG", os.path.join(ROOT, "upload_config.json"))  # override for tests
CFG_DIR = os.path.dirname(os.path.abspath(CONFIG))
LOG = os.path.join(CFG_DIR, "upload_log.jsonl")
VIEWER = os.path.join(ROOT, "viewer.html")
PACKAGE_FILES = ("pano.json", "base.webp", "gain.webp")


def load_config(path=CONFIG):
    if not os.path.exists(path):
        raise RuntimeError(f"{path} not found - copy upload_config.example.json to upload_config.json and fill it in")
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    for k in ("host", "username", "remote_root", "base_url"):
        if not cfg.get(k):
            raise RuntimeError(f"upload_config.json: '{k}' is missing")
    cfg.setdefault("port", 22)
    if not cfg["base_url"].endswith("/"):
        cfg["base_url"] += "/"
    if not cfg["base_url"].startswith("https://"):
        raise RuntimeError("base_url must start with https:// (WebGPU needs a secure context)")
    return cfg


def link_page(meta, name):
    """Small index.html inside the pano folder: nice URL + link preview image."""
    title = html.escape(meta.get("title") or name)
    target = f"../../viewer.html?src=panos/{name}/pano.json"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta property="og:title" content="{title}">
<meta property="og:image" content="../../thumbs/{html.escape(name)}.jpg">
<script>location.replace({json.dumps(target)} + location.search.replace(/^[?]/, '&'))</script>
<meta http-equiv="refresh" content="0; url={html.escape(target)}">
</head><body style="background:#000;color:#ccc;font-family:system-ui,sans-serif">
<p><a href="{html.escape(target)}" style="color:#c9a227">{title} – open HDR panorama</a></p>
</body></html>
"""


def plan(pkg_dir):
    """Local checks; returns (name, meta, list of (local_path_or_bytes, remote_rel_path, size))."""
    pkg_dir = os.path.abspath(pkg_dir)
    name = os.path.basename(pkg_dir.rstrip("\\/"))
    if not name.replace("-", "").replace("_", "").replace(".", "").isalnum():
        raise RuntimeError(f"package name '{name}' must only contain letters, digits, - _ .")
    for f in PACKAGE_FILES:
        if not os.path.isfile(os.path.join(pkg_dir, f)):
            raise RuntimeError(f"{pkg_dir}: {f} missing")
    with open(os.path.join(pkg_dir, "pano.json"), encoding="utf-8") as f:
        meta = json.load(f)
    if meta.get("format") != "hdrpano-gainmap":
        raise RuntimeError("pano.json is not an hdrpano-gainmap package")
    meta.pop("reference", None)          # reference.hdr stays local
    ops = []
    pj = json.dumps(meta, indent=2).encode()
    ops.append((pj, f"panos/{name}/pano.json", len(pj)))
    for f in PACKAGE_FILES[1:]:
        p = os.path.join(pkg_dir, f)
        ops.append((p, f"panos/{name}/{f}", os.path.getsize(p)))
    page = link_page(meta, name).encode()
    ops.append((page, f"panos/{name}/index.html", len(page)))
    return name, meta, ops


def _host_name(cfg):
    """The server as it is written in a known_hosts file."""
    return cfg["host"] if int(cfg["port"]) == 22 else f"[{cfg['host']}]:{int(cfg['port'])}"


def fingerprint(key):
    """SHA256 fingerprint of a server key, written like ssh and the web hosters do."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


def sftp_connect(cfg):
    """Connects only to a server whose key is known (./known_hosts or the user's ~/.ssh/known_hosts): the password is
    never sent to an unknown server. `upload.py --trust-host` shows a new server's key and remembers it."""
    import paramiko
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    known = os.path.join(CFG_DIR, "known_hosts")
    if os.path.exists(known):
        client.load_host_keys(known)
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    name = _host_name(cfg)
    try:
        client.connect(cfg["host"], port=int(cfg["port"]), username=cfg["username"],
                       password=cfg.get("password") or None,
                       key_filename=cfg.get("key_file") or None, timeout=20)
    except paramiko.BadHostKeyException as e:
        client.close()
        raise RuntimeError(f"the key of {name} has CHANGED (now {fingerprint(e.key)}). Nothing was sent. Ask the web hoster; "
                           f"if the new key is right, delete the old line in {known} and run: python upload.py --trust-host") from e
    except paramiko.SSHException as e:
        client.close()
        if "not found in known_hosts" in str(e):
            raise RuntimeError(f"the server {name} is not known yet, nothing was sent. Run once: python upload.py --trust-host") from e
        raise
    return client, client.open_sftp()


def trust_host(cfg, ask=input):
    """Shows the server's key and, after a yes, stores it in ./known_hosts. No user name or password is sent. -> True = known"""
    import paramiko
    known, name = os.path.join(CFG_DIR, "known_hosts"), _host_name(cfg)
    keys = paramiko.HostKeys()
    if os.path.exists(known):
        keys.load(known)
    with socket.create_connection((cfg["host"], int(cfg["port"])), timeout=20) as sock:
        t = paramiko.Transport(sock)
        try:
            t.start_client(timeout=20)
            key = t.get_remote_server_key()
        finally:
            t.close()
    print(f"Server       {name}\nKey type     {key.get_name()}\nFingerprint  {fingerprint(key)}")
    if keys.check(name, key):
        print("This key is already known.")
        return True
    if (keys.lookup(name) or {}).get(key.get_name()):
        raise RuntimeError(f"a DIFFERENT key is stored for this server. Ask the web hoster; if the new key is right, "
                           f"delete the old line in {known} and run this again")
    print("Compare the fingerprint with the one your web hoster shows.")
    try:
        yes = ask("Trust this server from now on? (yes / no) ").strip().lower() == "yes"
    except EOFError:
        yes = False
    if not yes:
        print("Not stored.")
        return False
    keys.add(name, key.get_name(), key)
    keys.save(known)
    print(f"Stored in {known}")
    return True


def exists(sftp, path):
    try:
        sftp.stat(path)
        return True
    except FileNotFoundError:
        return False


def mkdirs(sftp, path):
    parts, cur = path.strip("/").split("/"), "/" if path.startswith("/") else ""
    for p in parts:
        cur = posixpath.join(cur, p) if cur else p
        if not exists(sftp, cur):
            sftp.mkdir(cur)
        elif not stat.S_ISDIR(sftp.stat(cur).st_mode):
            raise RuntimeError(f"{cur} exists on the server and is not a folder")


def upload(pkg_dir, dry_run=True, update_viewer=False, offline=False, log=print):
    name, meta, ops = plan(pkg_dir)
    total = sum(s for _, _, s in ops)
    cfg = load_config() if not offline else dict(remote_root="<remote_root>", base_url="https://<your-site>/")
    root = cfg["remote_root"].rstrip("/") or "/"
    url = f"{cfg['base_url']}panos/{name}/"
    log(f"Package '{name}': {len(ops)} files, {total/1e6:.2f} MB -> {root}/panos/{name}/")
    for _, rel, size in ops:
        log(f"  upload  {rel:40s} {size/1e6:8.2f} MB")

    if offline:
        log("  (offline: server not checked)")
        log(f"  viewer: {root}/viewer.html would be uploaded if missing")
        log(f"Result URL would be: {url}")
        return dict(ok=True, dry_run=True, url=url)

    client, sftp = sftp_connect(cfg)
    try:
        remote_pkg = f"{root}/panos/{name}"
        if exists(sftp, remote_pkg):
            raise RuntimeError(f"{remote_pkg} already exists on the server - not overwriting. "
                               "Rename the local package folder to upload it as a new panorama.")
        viewer_remote = f"{root}/viewer.html"
        viewer_action = None
        if not exists(sftp, viewer_remote):
            viewer_action = "upload"
        elif update_viewer:
            viewer_action = "replace"
        log(f"  viewer: {viewer_remote} -> "
            + {None: "present, kept", "upload": "missing, will upload",
               "replace": "will replace (old copy kept as viewer_<timestamp>.html)"}[viewer_action])
        if dry_run:
            log("DRY RUN - nothing was changed on the server.")
            log(f"Result URL would be: {url}")
            return dict(ok=True, dry_run=True, url=url)

        mkdirs(sftp, remote_pkg)
        done = []
        for src, rel, size in ops:
            dst = f"{root}/{rel}"
            if isinstance(src, bytes):
                with sftp.open(dst, "wb") as f:
                    f.write(src)
            else:
                sftp.put(src, dst)
            if sftp.stat(dst).st_size != size:
                raise RuntimeError(f"size mismatch after upload: {dst}")
            done.append(rel)
            log(f"  ok  {rel}")
        if viewer_action == "replace":
            ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            sftp.rename(viewer_remote, f"{root}/viewer_{ts}.html")
            log(f"  kept old viewer as viewer_{ts}.html")
        if viewer_action:
            sftp.put(VIEWER, viewer_remote)
            done.append("viewer.html")
            log("  ok  viewer.html")
        entry = dict(time=datetime.datetime.now().isoformat(timespec="seconds"), name=name,
                     host=cfg["host"], remote=remote_pkg, url=url, files=done, bytes=total)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        log(f"Done: {url}")
        return dict(ok=True, dry_run=False, url=url)
    finally:
        sftp.close()
        client.close()


def update_meta(pkg_dir, dry_run=True, log=print):
    """Replace only pano.json of an already uploaded panorama (e.g. new viewExposure).
    The previous remote file is kept as pano_<timestamp>.json."""
    name, meta, ops = plan(pkg_dir)
    data = ops[0][0]
    cfg = load_config()
    root = cfg["remote_root"].rstrip("/") or "/"
    remote = f"{root}/panos/{name}/pano.json"
    log(f"Update settings of '{name}': {remote} (viewExposure = {meta.get('viewExposure')})")
    client, sftp = sftp_connect(cfg)
    try:
        if not exists(sftp, remote):
            raise RuntimeError(f"{remote} not found on the server - upload the panorama first")
        if dry_run:
            log("DRY RUN - nothing was changed on the server.")
            return dict(ok=True, dry_run=True, url=f"{cfg['base_url']}panos/{name}/")
        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        sftp.rename(remote, f"{root}/panos/{name}/pano_{ts}.json")
        with sftp.open(remote, "wb") as f:
            f.write(data)
        log(f"  ok  pano.json replaced (old copy kept as pano_{ts}.json)")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(time=datetime.datetime.now().isoformat(timespec="seconds"), name=name,
                                    host=cfg["host"], remote=remote, url=f"{cfg['base_url']}panos/{name}/",
                                    files=["pano.json"], action="update-meta")) + "\n")
        return dict(ok=True, dry_run=False, url=f"{cfg['base_url']}panos/{name}/")
    finally:
        sftp.close()
        client.close()


def uploaded_names():
    """Names recorded in upload_log.jsonl -> url."""
    out = {}
    if os.path.exists(LOG):
        with open(LOG, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                    out[e["name"]] = e["url"]
                except (ValueError, KeyError):
                    pass
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("package", nargs="?", help="package folder, e.g. web/kirche_hd")
    ap.add_argument("--trust-host", action="store_true", help="first use: show the server's key and remember it (nothing is uploaded)")
    ap.add_argument("--dry-run", action="store_true", help="check and show the plan, change nothing")
    ap.add_argument("--update-viewer", action="store_true", help="replace viewer.html on the server")
    ap.add_argument("--offline", action="store_true", help="local plan only, no server connection")
    ap.add_argument("--update-meta", action="store_true",
                    help="only replace pano.json of an already uploaded panorama (e.g. new viewExposure)")
    a = ap.parse_args()
    if not a.package and not a.trust_host:
        ap.error("package folder missing")
    try:
        if a.trust_host:
            sys.exit(0 if trust_host(load_config()) else 1)
        if a.update_meta:
            return update_meta(a.package, dry_run=a.dry_run)
        upload(a.package, dry_run=a.dry_run or a.offline, update_viewer=a.update_viewer, offline=a.offline)
    except Exception as e:
        print(f"ERROR: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
