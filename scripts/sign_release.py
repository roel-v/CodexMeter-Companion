"""Sign the final manifest on the release workstation. Never export the private key."""
from pathlib import Path
import os
import sys
import hashlib
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from codexmeter.ipc import _dpapi
from codexmeter.auto_update import PUBLIC_KEY
from codexmeter.updates import CURRENT_RELEASE, APP_VERSION, REPOSITORY


def sign(directory):
    key_path = Path(os.environ["LOCALAPPDATA"]) / "CodexMeterRelease" / "ed25519-v1.dpapi"
    key = Ed25519PrivateKey.from_private_bytes(_dpapi(key_path.read_bytes(), decrypt=True))
    if key.public_key().public_bytes_raw() != PUBLIC_KEY:
        raise ValueError("Wrong signing key")
    raw = (directory / "manifest.json").read_bytes()
    info = json.loads(raw)
    binary = (directory / "CodexMeter.exe").read_bytes()
    if (info["release_tag"] != CURRENT_RELEASE or info["version"] != APP_VERSION
            or info["platform"] != "windows-x64" or info["repository"] != REPOSITORY
            or info["artifacts"]["CodexMeter.exe"] != {
                "bytes": len(binary), "sha256": hashlib.sha256(binary).hexdigest()}):
        raise ValueError("Manifest does not match release inputs")
    with (directory / "manifest.sig").open("xb") as output:
        output.write(key.sign(raw))


if __name__ == "__main__":
    sign(Path(sys.argv[1]))
