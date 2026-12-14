#!/usr/bin/env python3
"""Pull, decrypt and install the developer-bot token.

The private repo workflow encrypts DISCORD_DEVELOPER_BOT_TOKEN to
token-transfer/request.pem and commits only token-transfer/token.bin.b64.
The matching private key and installed token stay under
~/.config/developer-bot with mode 0600. Values are never printed.
"""
import base64, hashlib, json, os, subprocess, sys

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.expanduser("~/.config/developer-bot")
PRIVATE_KEY = os.path.join(CONFIG, "transfer-private.pem")
TOKEN_FILE = os.path.join(CONFIG, "token")
BLOB = os.path.join(ROOT, "token-transfer", "token.bin.b64")
MARKER = os.path.join(CONFIG, "token-transfer.json")

def _run(argv, **kw):
    return subprocess.run(argv, cwd=ROOT, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)

def pull():
    """Fast-forward this repo through its own transport. Returns (ok, detail)."""
    transport = os.path.join(ROOT, "git_transport.sh")
    result = _run([transport, "pull", "--ff-only", "origin", "main"], timeout=120)
    detail = (result.stdout + result.stderr).strip().splitlines()
    return result.returncode == 0, detail[-1] if detail else ""

def decrypt_blob(blob_path=BLOB, private_key=PRIVATE_KEY):
    ciphertext = base64.b64decode(open(blob_path, encoding="ascii").read().strip(),
                                   validate=True)
    result = subprocess.run(
        ["openssl", "pkeyutl", "-decrypt", "-inkey", private_key,
         "-pkeyopt", "rsa_padding_mode:oaep",
         "-pkeyopt", "rsa_oaep_md:sha256",
         "-pkeyopt", "rsa_mgf1_md:sha256"],
        input=ciphertext, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise RuntimeError("token blob decrypt failed")
    value = result.stdout.decode("utf-8").strip().strip("\"'")
    if value[:4].lower() == "bot ":
        value = value[4:].strip()
    if not value:
        raise RuntimeError("token blob decrypted to empty value")
    return value

def install(value, blob_path=BLOB, token_file=TOKEN_FILE, marker=MARKER):
    os.makedirs(os.path.dirname(token_file), exist_ok=True)
    os.chmod(os.path.dirname(token_file), 0o700)
    tmp = token_file + ".tmp-%d" % os.getpid()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, (value + "\n").encode())
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    os.replace(tmp, token_file)
    digest = hashlib.sha256(open(blob_path, "rb").read()).hexdigest()
    tmp = marker + ".tmp-%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"blob_sha256": digest}, fh)
    os.chmod(tmp, 0o600)
    os.replace(tmp, marker)
    return digest

def sync(do_pull=True):
    pulled, detail = (pull() if do_pull else (True, "pull skipped"))
    if not os.path.exists(BLOB):
        return {"ok": False, "pulled": pulled, "detail": detail,
                "reason": "encrypted blob not present yet"}
    digest = hashlib.sha256(open(BLOB, "rb").read()).hexdigest()
    try:
        marker = json.load(open(MARKER, encoding="utf-8"))
    except (OSError, ValueError):
        marker = {}
    if marker.get("blob_sha256") == digest and os.path.exists(TOKEN_FILE):
        return {"ok": True, "pulled": pulled, "installed": False,
                "reason": "already installed"}
    install(decrypt_blob())
    return {"ok": True, "pulled": pulled, "installed": True}

def main():
    result = sync(do_pull="--no-pull" not in sys.argv)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1

if __name__ == "__main__":
    sys.exit(main())
