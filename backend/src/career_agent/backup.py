"""Passphrase encryption for desktop backups. Keep only the cipher for this login."""
import hashlib
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PROFILE = b'CareerAgent1'
WITH_VAULT = b'CareerAgent2'


def validate(accounts):
    if not isinstance(accounts, dict) or not all(
        isinstance(record, dict) and all(isinstance(record.get(k), str) and record[k] for k in ('email', 'password', 'status'))
        for record in accounts.values()
    ):
        raise ValueError('Invalid password vault.')


class Backup:
    def __init__(self, owner, passphrase, salt=None):
        self.salt = salt or os.urandom(16)
        self.owner = owner.encode()
        key = hashlib.scrypt(passphrase.encode(), salt=self.salt, n=2**17, r=8, p=1, dklen=32, maxmem=256 * 1024**2)
        self.cipher = AESGCM(key)
        self.checksum = None
        self.hosts = set()

    def seal(self, profile, accounts):
        validate(accounts)
        if self.hosts.difference(accounts):
            raise ValueError('A Workday account is missing. Keep the previous backup.')
        version = WITH_VAULT if accounts else PROFILE
        if accounts:
            vault = json.dumps(accounts).encode()
            profile = len(vault).to_bytes(4) + vault + profile
        nonce = os.urandom(12)
        return version + self.salt + nonce + self.cipher.encrypt(nonce, profile, version + self.owner)

    @classmethod
    def open(cls, owner, passphrase, payload):
        version = payload[:len(PROFILE)]
        data = payload[len(PROFILE):]
        if version not in (PROFILE, WITH_VAULT) or len(data) < 44:
            raise ValueError('Unknown backup format.')
        backup = cls(owner, passphrase, data[:16])
        try:
            profile = backup.cipher.decrypt(data[16:28], data[28:], version + backup.owner)
        except InvalidTag:
            raise ValueError('Check the backup passphrase. The backup could not be verified.') from None
        if version == PROFILE:
            return profile, {}
        end = 4 + int.from_bytes(profile[:4])
        if not 4 < end < len(profile):
            raise ValueError("Invalid vault length.")
        accounts = json.loads(profile[4:end])
        validate(accounts)
        return profile[end:], accounts
