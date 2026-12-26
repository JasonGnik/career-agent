"""Passphrase encryption for desktop backups. Keep only the cipher for this login."""
import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

FORMAT = b'CareerAgent1'


class Backup:
    def __init__(self, owner, passphrase, salt=None):
        self.salt = salt or os.urandom(16)
        self.context = FORMAT + owner.encode()
        key = hashlib.scrypt(passphrase.encode(), salt=self.salt, n=2**17, r=8, p=1, dklen=32, maxmem=256 * 1024**2)
        self.cipher = AESGCM(key)
        self.checksum = None

    def seal(self, profile):
        nonce = os.urandom(12)
        return FORMAT + self.salt + nonce + self.cipher.encrypt(nonce, profile, self.context)

    @classmethod
    def open(cls, owner, passphrase, payload):
        if not payload.startswith(FORMAT) or len(payload) < len(FORMAT) + 44:
            raise ValueError('Unknown backup format.')
        data = payload[len(FORMAT):]
        backup = cls(owner, passphrase, data[:16])
        try:
            return backup.cipher.decrypt(data[16:28], data[28:], backup.context)
        except InvalidTag:
            raise ValueError('Check the backup passphrase. The backup could not be verified.') from None
