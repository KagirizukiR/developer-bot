import base64, os, stat, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import token_transfer

class TokenTransferTest(unittest.TestCase):
    def test_encrypt_decrypt_install_0600(self):
        with tempfile.TemporaryDirectory() as tmp:
            private = os.path.join(tmp, "private.pem")
            public = os.path.join(tmp, "public.pem")
            blob = os.path.join(tmp, "token.bin.b64")
            token_file = os.path.join(tmp, "config", "token")
            marker = os.path.join(tmp, "config", "marker.json")
            subprocess.run(["openssl", "genpkey", "-algorithm", "RSA",
                            "-pkeyopt", "rsa_keygen_bits:2048",
                            "-out", private], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["openssl", "pkey", "-in", private, "-pubout",
                            "-out", public], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            encrypted = subprocess.run(
                ["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", public,
                 "-pkeyopt", "rsa_padding_mode:oaep",
                 "-pkeyopt", "rsa_oaep_md:sha256",
                 "-pkeyopt", "rsa_mgf1_md:sha256"],
                input=b"dummy-token-value", stdout=subprocess.PIPE, check=True)
            with open(blob, "w", encoding="ascii") as fh:
                fh.write(base64.b64encode(encrypted.stdout).decode() + "\n")
            value = token_transfer.decrypt_blob(blob, private)
            self.assertEqual(value, "dummy-token-value")
            token_transfer.install(value, blob, token_file, marker)
            self.assertEqual(stat.S_IMODE(os.stat(token_file).st_mode), 0o600)
            self.assertEqual(open(token_file, encoding="utf-8").read().strip(),
                             "dummy-token-value")

if __name__ == "__main__":
    unittest.main()
