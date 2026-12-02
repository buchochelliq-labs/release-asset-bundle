"""release.py index: signed indexes (rab.yml's `indexes:`), in the rs-rich
marketplace's exact formats. Signatures are real minisign signatures made by
a fake signer (pure-Python Ed25519 below, no binary needed), checked by the
same verifier rab runs; the marketplace's own signed index is a fixture.
Time is a fake clock and GitHub is recorded responses."""

import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import release as r  # noqa: E402

KIT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "indexes"
GITHUB = json.loads((FIXTURES / "github.json").read_text())
UTC = datetime.timezone.utc
NOV_1 = datetime.datetime(2026, 11, 1, 21, 57, 23, tzinfo=UTC)  # the marketplace's serial 2
DAY = datetime.timedelta(days=1)


# A fake signer that makes real minisign signatures.

def _compress(point):
    inverse = pow(point[2], r._P - 2, r._P)
    x, y = point[0] * inverse % r._P, point[1] * inverse % r._P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def ed25519_sign(seed, message):
    digest = hashlib.sha512(seed).digest()
    a = int.from_bytes(digest[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    public = _compress(r._ed_mul(a, r._G))
    nonce = int.from_bytes(hashlib.sha512(digest[32:] + message).digest(), "little") % r._Q
    point = _compress(r._ed_mul(nonce, r._G))
    k = int.from_bytes(hashlib.sha512(point + public + message).digest(), "little") % r._Q
    return point + ((nonce + k * a) % r._Q).to_bytes(32, "little")


class Key:
    """A minisign key pair from a seed: its id, .pub line and signatures."""

    def __init__(self, label):
        self.seed = hashlib.sha256(label.encode()).digest()
        self.number = hashlib.sha256(b"id" + label.encode()).digest()[:8]
        digest = hashlib.sha512(self.seed).digest()
        a = (int.from_bytes(digest[:32], "little") & ((1 << 254) - 8)) | (1 << 254)
        self.raw_public = _compress(r._ed_mul(a, r._G))
        self.public = base64.b64encode(b"Ed" + self.number + self.raw_public).decode()
        self.id = r.key_id(self.number)

    def pub_file(self):
        return f"untrusted comment: minisign public key {self.id}\n{self.public}\n"

    def entry(self):
        return {"id": self.id, "public_key": self.public}

    def sign(self, data, comment):
        signature = ed25519_sign(self.seed, hashlib.blake2b(data, digest_size=64).digest())
        overall = ed25519_sign(self.seed, signature + comment.encode())
        return ("untrusted comment: signature from minisign secret key\n"
                + base64.b64encode(b"ED" + self.number + signature).decode() + "\n"
                + f"trusted comment: {comment}\n" + base64.b64encode(overall).decode() + "\n")


class FakeSigner:
    """The signer seam: what MinisignSigner does, with a key in memory."""

    name = "fake"

    def __init__(self, key):
        self.key, self.calls = key, []

    def sign(self, path, signature, comment):
        self.calls.append((Path(path).name, Path(signature).name, comment))
        Path(signature).write_text(self.key.sign(Path(path).read_bytes(), comment))


MAIN1, BACKUP1, MAIN2, BACKUP2, MAIN3 = (Key(n) for n in ("main1", "backup1", "main2", "backup2", "main3"))


def keys_json(generation, main, backup, revoked=()):
    return json.dumps({"schema_version": 1, "generation": generation, "main": main.entry(),
                       "backup": backup.entry(), "revoked": list(revoked)}, indent=2) + "\n"


CONFIG = """indexes:
  - name: plugins
    file: index.json
    keys: keys/
    comment_prefix: acme-plugins
    expires_after: 30d
    resign_every: 7d
    warn_before: 7d
    environment: plugins-signing
    url: https://plugins.example.org/index.json
"""


class Repo:
    """A repository with rab.yml, keys/keys-1.json and (optionally) a build."""

    def __init__(self, test, config=CONFIG, build=None):
        self.dir = tempfile.TemporaryDirectory()
        test.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name)
        if build is not None:
            config = config.replace("    file: index.json\n", f"    file: index.json\n    build: {json.dumps(build)}\n")
        (self.path / "rab.yml").write_text(config)
        (self.path / "keys").mkdir()
        self.write("keys/keys-1.json", keys_json(1, MAIN1, BACKUP1))
        self.index = r.indexes_of(r.parse_config(config))[0]

    def write(self, name, text):
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text) if isinstance(text, str) else path.write_bytes(text)
        return path

    def read(self, name):
        return (self.path / name).read_text()

    def rotate(self, generation, main, backup, signed_by, revoked=()):
        """keys-N.json signed by `signed_by` ((which, key) pairs)."""
        text = keys_json(generation, main, backup, revoked)
        self.write(f"keys/keys-{generation}.json", text)
        for which, key in signed_by:
            self.write(f"keys/keys-{generation}.json.{which}.minisig",
                       key.sign(text.encode(), f"acme-plugins keys generation={generation}"))

    def sign(self, key=MAIN1, now=NOV_1, **kw):
        return r.index_sign(self.index, self.path, FakeSigner(key), now=now, **kw)


class Config(unittest.TestCase):
    def errors(self, entry, extra=""):
        data = r.parse_config("indexes:\n  - " + entry + "\n" + extra)
        return r.index_errors(data)

    def test_the_marketplace_s_declaration_is_valid(self):
        data = r.parse_config((FIXTURES / "marketplace" / "rab.yml").read_text())
        reader = r.files_on_disk(FIXTURES / "marketplace")
        self.assertEqual(r.index_errors(data, reader), [])
        index = r.indexes_of(data)[0]
        self.assertEqual(index.signature, "index.json.minisig")
        self.assertEqual(index.index_comment(3), "rs-rich-marketplace index serial=3")
        self.assertEqual(index.keys_comment(2), "rs-rich-marketplace keys generation=2")
        self.assertEqual(index.signature_url,
                         "https://buchochelliq-labs.github.io/rs-rich-marketplace/index.json.minisig")
        self.assertEqual(index.expires_after, 30 * DAY)

    def test_defaults(self):
        index = r.indexes_of(r.parse_config("indexes:\n  - {name: idx, file: i.json, keys: k}\n"))[0]
        self.assertEqual((index.signer, index.serial, index.comment_prefix, index.deploy),
                         ("minisign", True, "idx", ()))
        self.assertEqual((index.expires_after, index.resign_every, index.warn_before), (30 * DAY, 7 * DAY, 7 * DAY))

    def test_each_refusal(self):
        cases = {
            "{name: Bad_Name, file: i.json, keys: k}": "name must be lower-case",
            "{name: a, keys: k}": "file must be a path relative",
            "{name: a, file: ../i.json, keys: k}": "file must be a path relative",
            "{name: a, file: i.json}": "keys must be a path relative",
            "{name: a, file: i.json, keys: k, signer: cosign}": "signer cosign is not supported yet",
            "{name: a, file: i.json, keys: k, signer: gpg}": "unknown signer 'gpg'",
            "{name: a, file: i.json, keys: k, expires: 30d}": "unknown key expires",
            "{name: a, file: i.json, keys: k, expires_after: 30}": "expires_after: 30 is not a duration",
            "{name: a, file: i.json, keys: k, expires_after: 30m}": "is not a duration",
            "{name: a, file: i.json, keys: k, expires_after: 400d}": "between 1h and 365d",
            "{name: a, file: i.json, keys: k, expires_after: 14d}": "must be less than expires_after",
            "{name: a, file: i.json, keys: k, serial: 'yes'}": "serial must be true or false",
            "{name: a, file: i.json, keys: k, url: 'http://x.org/i.json'}": "url must be the https:// URL",
            "{name: a, file: i.json, keys: k, deploy: [site]}": "deploy names site, but rab.yml has no sites:",
            "{name: a, file: i.json, keys: k, deploy: site}": "deploy must be a list of site names",
            "{name: a, file: i.json, keys: k, comment_prefix: ''}": "comment_prefix must be a non-empty string",
        }
        for entry, message in cases.items():
            with self.subTest(entry):
                self.assertTrue(any(message in e for e in self.errors(entry)), self.errors(entry))

    def test_names_are_unique_and_deploy_names_listed_sites(self):
        data = r.parse_config("indexes:\n  - {name: a, file: i.json, keys: k, deploy: [docs, www]}\n"
                              "  - {name: a, file: j.json, keys: k}\nsites:\n  - {name: www}\n")
        self.assertEqual(r.index_errors(data), ["indexes: a: deploy names site 'docs', which sites: does not list",
                                                "indexes: a: listed twice"])

    def test_check_accepts_a_rab_yml_with_only_indexes(self):
        repo = Repo(self)
        self.assertEqual(r.check(r.files_on_disk(repo.path)), [])
        (repo.path / "keys" / "keys-1.json").unlink()
        self.assertEqual(r.check(r.files_on_disk(repo.path)),
                         ["indexes: plugins: keys/keys-1.json is missing (the first key generation, which clients "
                          "trust as the root)"])

    def test_check_reports_index_errors_beside_the_packages(self):
        files = {"c/Cargo.toml": '[package]\nname = "core"\nversion = "0.1.0"\n',
                 "rab.yml": "packages:\n  - {name: core, registry: crates.io, manifest: c/Cargo.toml, "
                            "version: '0.1.0'}\nindexes:\n  - {name: a, file: i.json, keys: k, signer: cosign}\n"}
        errors = r.check(lambda path: files[path] if path in files else (_ for _ in ()).throw(FileNotFoundError()))
        self.assertTrue(any("signer cosign is not supported yet" in e for e in errors), errors)
        self.assertTrue(any("k/keys-1.json is missing" not in e for e in errors))

    def test_a_rab_yml_with_nothing_still_needs_packages(self):
        self.assertEqual(r.check(lambda path: "{}\n" if path == "rab.yml" else open("/nonexistent")),
                         ["rab.yml lists no packages"])

    def test_durations(self):
        self.assertEqual(r.duration("12h"), datetime.timedelta(hours=12))
        self.assertEqual(r.duration("2w"), 14 * DAY)
        self.assertEqual(r.human(datetime.timedelta(days=6, hours=3, minutes=5)), "6d 3h")
        self.assertEqual(r.human(datetime.timedelta(minutes=-90)), "-1h 30m")


class Minisign(unittest.TestCase):
    def test_ed25519_matches_a_reference_implementation(self):
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from cryptography.hazmat.primitives import serialization
        except ImportError:
            self.skipTest("cryptography is not installed")
        except BaseException as error:  # a broken install can panic in pyo3 instead
            if isinstance(error, (KeyboardInterrupt, SystemExit)):
                raise
            self.skipTest(f"cryptography cannot be loaded here: {type(error).__name__}")
        private = Ed25519PrivateKey.from_private_bytes(MAIN1.seed)
        public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.assertEqual(public, MAIN1.raw_public)
        self.assertEqual(private.sign(b"message"), ed25519_sign(MAIN1.seed, b"message"))
        self.assertTrue(r.ed25519_verify(public, b"message", private.sign(b"message")))
        self.assertFalse(r.ed25519_verify(public, b"messagf", private.sign(b"message")))

    def test_the_marketplace_s_own_signature_verifies(self):
        base = FIXTURES / "marketplace"
        index = r.indexes_of(r.parse_config((base / "rab.yml").read_text()))[0]
        state = r.index_state(index, base, now=NOV_1 + DAY)
        self.assertEqual((state["serial"], state["key_id"], state["generation"]), (2, "D22F9156C0C4E262", 1))
        self.assertEqual(state["expires"], NOV_1 + 30 * DAY)
        self.assertFalse(state["expired"])
        # 1 Dec 2026, 21:57:23 UTC: clients refused it from then on.
        self.assertTrue(r.index_state(index, base, now=NOV_1 + 30 * DAY)["expired"])

    def test_a_changed_byte_or_comment_is_refused(self):
        base = FIXTURES / "marketplace"
        index = r.indexes_of(r.parse_config((base / "rab.yml").read_text()))[0]
        data = (base / "index.json").read_bytes()
        signature = (base / "index.json.minisig").read_text()
        with self.assertRaisesRegex(r.IndexProblem, "does not match the file"):
            r.index_state(index, base, data=data.replace(b'"serial": 2', b'"serial": 3'), signature=signature)
        forged = signature.replace("serial=2", "serial=3")
        with self.assertRaisesRegex(r.IndexProblem, "trusted comment is not signed"):
            r.index_state(index, base, data=data, signature=forged)

    def test_legacy_and_malformed_signatures_are_refused(self):
        lines = MAIN1.sign(b"x", "c").split("\n")
        raw = base64.b64decode(lines[1])
        lines[1] = base64.b64encode(b"Ed" + raw[2:]).decode()
        with self.assertRaisesRegex(r.IndexProblem, "legacy unhashed"):
            r.minisign_signature("\n".join(lines))
        with self.assertRaisesRegex(r.IndexProblem, "not a minisign signature"):
            r.minisign_signature("hello")
        with self.assertRaisesRegex(r.IndexProblem, "not a minisign public key"):
            r.minisign_public("RWQ=")
        self.assertEqual(r.minisign_public(MAIN1.pub_file())[0], MAIN1.id)


class Sign(unittest.TestCase):
    LISTINGS = {"schema_version": 1, "listings": {"textcase": {"path": "packages/textcase.json", "sha256": "ab"}}}

    def test_the_first_signing_is_serial_1_in_the_marketplace_s_layout(self):
        repo = Repo(self)
        repo.write("index.json", json.dumps(self.LISTINGS))
        signer = FakeSigner(MAIN1)
        state = r.index_sign(repo.index, repo.path, signer, now=NOV_1)
        self.assertEqual(state["serial"], 1)
        self.assertEqual(signer.calls, [("index.json", "index.json.minisig", "acme-plugins index serial=1")])
        self.assertEqual(repo.read("index.json"), json.dumps(
            {"schema_version": 1, "serial": 1, "generated": "2026-11-01T21:57:23Z",
             "expires": "2026-12-01T21:57:23Z", "listings": self.LISTINGS["listings"]}, indent=2) + "\n")
        self.assertIn("trusted comment: acme-plugins index serial=1\n", repo.read("index.json.minisig"))

    def test_each_signing_bumps_the_serial_and_moves_the_expiry(self):
        repo = Repo(self)
        repo.write("index.json", json.dumps(self.LISTINGS))
        repo.sign()
        state = repo.sign(now=NOV_1 + 7 * DAY)
        self.assertEqual(state["serial"], 2)
        document = json.loads(repo.read("index.json"))
        self.assertEqual((document["generated"], document["expires"]),
                         ("2026-11-08T21:57:23Z", "2026-12-08T21:57:23Z"))
        self.assertEqual(list(document), ["schema_version", "serial", "generated", "expires", "listings"])

    def test_the_build_runs_without_the_signing_secrets(self):
        script = "import json, os; json.dump({'schema_version': 1, 'secret': os.environ.get('RAB_MINISIGN_KEY'), " \
                 "'listings': {}}, open('index.json', 'w'))"
        repo = Repo(self, build=f'python3 -c "{script}"')
        with mock.patch.dict(os.environ, {"RAB_MINISIGN_KEY": "SECRET", "RAB_MINISIGN_PASSWORD": "pw"}):
            repo.sign()
        self.assertIsNone(json.loads(repo.read("index.json"))["secret"])

    def test_the_marketplace_s_build_output_keeps_its_bytes_but_rab_s_serial(self):
        # build_index.py writes serial, generated and expires itself: rab's win, in place.
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shutil.copytree(FIXTURES / "marketplace", base, dirs_exist_ok=True)
        index = r.indexes_of(r.parse_config((base / "rab.yml").read_text()))[0]
        index = r.Index(**{**index.__dict__, "build": "true"})
        later = NOV_1 + 30 * DAY
        before = json.loads((base / "index.json").read_text())

        class Main1Signer:  # the marketplace's key is not ours: sign with ours, then trust ours
            def sign(self, path, signature, comment):
                FakeSigner(MAIN1).sign(path, signature, comment)

        (base / "keys" / "keys-1.json").write_text(keys_json(1, MAIN1, BACKUP1))
        state = r.index_sign(index, base, Main1Signer(), now=later)
        after = json.loads((base / "index.json").read_text())
        self.assertEqual(state["serial"], 3)
        self.assertEqual(list(after), list(before))
        self.assertEqual(after["listings"], before["listings"])
        self.assertEqual(after["expires"], "2026-12-31T21:57:23Z")

    def test_a_signature_by_another_key_is_refused_and_the_files_restored(self):
        repo = Repo(self)
        repo.write("index.json", json.dumps(self.LISTINGS))
        repo.sign()
        before = (repo.read("index.json"), repo.read("index.json.minisig"))
        with self.assertRaisesRegex(RuntimeError, "does not verify: .*not by generation 1's main key"):
            repo.sign(key=MAIN2, now=NOV_1 + DAY)
        self.assertEqual((repo.read("index.json"), repo.read("index.json.minisig")), before)

    def test_a_failed_build_changes_nothing(self):
        repo = Repo(self, build="false")
        repo.write("index.json", json.dumps(self.LISTINGS))
        with self.assertRaises(subprocess.CalledProcessError):
            repo.sign()
        self.assertEqual(repo.read("index.json"), json.dumps(self.LISTINGS))
        self.assertFalse((repo.path / "index.json.minisig").exists())

    def test_an_index_without_a_serial(self):
        repo = Repo(self, config=CONFIG.replace("    keys: keys/\n", "    keys: keys/\n    serial: false\n"))
        repo.write("index.json", "{}")
        state = repo.sign()
        self.assertIsNone(state["serial"])
        self.assertIn("trusted comment: acme-plugins index\n", repo.read("index.json.minisig"))
        self.assertNotIn("serial", json.loads(repo.read("index.json")))


class Due(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self, build="python3 -c \"import json; json.dump({'schema_version': 1, 'listings': "
                                     "json.load(open('listings.json'))}, open('index.json', 'w'))\"")
        self.repo.write("listings.json", '{"a": 1}')
        self.repo.sign()

    def due(self, now):
        return r.index_due(self.repo.index, self.repo.path, now=now)

    def test_a_fresh_index_is_not_due(self):
        due, why = self.due(NOV_1 + DAY)
        self.assertFalse(due)
        self.assertIn("serial 1 signed 1d 0h ago, expires in 29d 0h; next re-sign in 6d 0h", why)

    def test_due_when_resign_every_has_passed(self):
        self.assertEqual(self.due(NOV_1 + 7 * DAY), (True, "it was signed 7d 0h ago; it is re-signed every 7d 0h"))

    def test_due_when_the_listings_change_and_the_check_changes_nothing(self):
        before = self.repo.read("index.json")
        self.repo.write("listings.json", '{"a": 2}')
        self.assertEqual(self.due(NOV_1 + DAY), (True, "its build changes it (the listings changed)"))
        self.assertEqual(self.repo.read("index.json"), before)

    def test_due_when_expired_or_not_verifying(self):
        self.assertEqual(self.due(NOV_1 + 31 * DAY), (True, "it expired 1d 0h ago"))
        self.repo.write("index.json", self.repo.read("index.json").replace('"a": 1', '"a": 3'))
        due, why = self.due(NOV_1 + DAY)
        self.assertTrue(due)
        self.assertIn("does not verify", why)


class KeyChain(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self)
        self.repo.write("index.json", '{"schema_version": 1, "listings": {}}')

    def chain(self):
        return r.key_chain(self.repo.index, self.repo.path)

    def test_a_planned_rotation_is_accepted_and_the_old_main_key_no_longer_signs(self):
        self.repo.sign()
        self.repo.rotate(2, MAIN2, BACKUP2, [("main", MAIN1), ("backup", BACKUP1)])
        chain = self.chain()
        self.assertEqual([(g.generation, g.accepted, g.main[0]) for g in chain],
                         [(1, "root", MAIN1.id), (2, "planned", MAIN2.id)])
        with self.assertRaisesRegex(r.IndexProblem, "generation 1's main key; generation 2 is newer"):
            r.index_state(self.repo.index, self.repo.path, now=NOV_1)
        state = self.repo.sign(key=MAIN2, now=NOV_1 + DAY)
        self.assertEqual((state["serial"], state["generation"], state["key_id"]), (2, 2, MAIN2.id))

    def test_verify_across_two_rotations_one_replacing_a_lost_main_key(self):
        self.repo.rotate(2, MAIN2, BACKUP1, [("main", MAIN1), ("backup", BACKUP1)])
        # Generation 2's main key is lost: the backup key alone signs 3, which revokes it.
        self.repo.rotate(3, MAIN3, BACKUP1, [("backup", BACKUP1)], revoked=[MAIN2.id])
        chain = self.chain()
        self.assertEqual(chain[-1].accepted, "main key replaced")
        self.assertEqual(chain[-1].revoked, (MAIN2.id,))
        self.assertEqual(self.repo.sign(key=MAIN3)["generation"], 3)
        with self.assertRaisesRegex(RuntimeError, "signed by .*, a revoked key"):
            self.repo.sign(key=MAIN2)

    def test_the_client_s_refusals(self):
        cases = [
            ("a rotation without the backup key", [("main", MAIN1)], MAIN2, BACKUP1, (),
             "keys-2.json.backup.minisig is missing"),
            ("a backup signature by another key", [("main", MAIN1), ("backup", MAIN2)], MAIN2, BACKUP1, (),
             "backup.minisig: signed by key"),
            ("no main signature and no revocation", [("backup", BACKUP1)], MAIN2, BACKUP1, (),
             "must revoke it"),
            ("the backup replaced without the main key", [("backup", BACKUP1)], MAIN2, BACKUP2, (MAIN1.id,),
             "cannot be replaced without the main key"),
        ]
        for what, signed_by, main, backup, revoked, message in cases:
            with self.subTest(what):
                for leftover in (self.repo.path / "keys").glob("keys-2.json*"):
                    leftover.unlink()
                self.repo.rotate(2, main, backup, signed_by, revoked)
                with self.assertRaisesRegex(r.IndexProblem, message):
                    self.chain()

    def test_a_revoked_key_never_comes_back_and_generations_have_no_gap(self):
        self.repo.rotate(2, MAIN2, BACKUP1, [("backup", BACKUP1)], revoked=[MAIN1.id])
        self.repo.rotate(3, MAIN1, BACKUP1, [("main", MAIN2), ("backup", BACKUP1)])
        with self.assertRaisesRegex(r.IndexProblem, f"main key {MAIN1.id} was revoked"):
            self.chain()
        for leftover in (self.repo.path / "keys").glob("keys-*.json*"):
            if not leftover.name.startswith("keys-1.json"):
                leftover.unlink()
        self.repo.write("keys/keys-3.json", keys_json(3, MAIN3, BACKUP1))
        with self.assertRaisesRegex(r.IndexProblem, r"generations \[1, 3\]"):
            self.chain()

    def test_a_keys_file_whose_id_lies_is_refused(self):
        document = json.loads(keys_json(1, MAIN1, BACKUP1))
        document["main"]["id"] = BACKUP1.id
        self.repo.write("keys/keys-1.json", json.dumps(document))
        with self.assertRaisesRegex(r.IndexProblem, "main.id is .*, but the key's own id is"):
            self.chain()


class Rotate(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self)
        self.pub = {key.id: self.repo.write(f"{key.id}.pub", key.pub_file()) for key in (MAIN2, BACKUP2, MAIN1)}

    def test_writes_the_next_generation_in_the_marketplace_s_format_and_how_to_sign_it(self):
        path, lines = r.index_rotate(self.repo.index, self.repo.path, str(self.pub[MAIN2.id]))
        self.assertEqual(path.read_text(), keys_json(2, MAIN2, BACKUP1))
        text = "\n".join(lines)
        self.assertIn('minisign -S -s main.key -m keys/keys-2.json -x keys/keys-2.json.main.minisig '
                      '-t "acme-plugins keys generation=2"', text)
        self.assertIn("-x keys/keys-2.json.backup.minisig", text)
        self.assertIn("'plugins-signing''s RAB_MINISIGN_KEY", text.replace("environment ", ""))
        # Signed as the instructions say, the chain accepts it.
        for which, key in (("main", MAIN1), ("backup", BACKUP1)):
            self.repo.write(f"keys/keys-2.json.{which}.minisig",
                            key.sign(path.read_bytes(), "acme-plugins keys generation=2"))
        self.assertEqual(r.key_chain(self.repo.index, self.repo.path)[-1].main[0], MAIN2.id)

    def test_a_lost_main_key_is_revoked_and_only_the_backup_key_signs(self):
        path, lines = r.index_rotate(self.repo.index, self.repo.path, MAIN2.public, revoke_main=True)
        self.assertEqual(json.loads(path.read_text())["revoked"], [MAIN1.id])
        self.assertNotIn("main.key", "\n".join(lines))
        self.repo.write("keys/keys-2.json.backup.minisig",
                        BACKUP1.sign(path.read_bytes(), "acme-plugins keys generation=2"))
        self.assertEqual(r.key_chain(self.repo.index, self.repo.path)[-1].accepted, "main key replaced")

    def test_refusals(self):
        with self.assertRaisesRegex(ValueError, "same keys as generation 1"):
            r.index_rotate(self.repo.index, self.repo.path, MAIN1.public)
        with self.assertRaisesRegex(ValueError, "keeps the backup key"):
            r.index_rotate(self.repo.index, self.repo.path, MAIN2.public, BACKUP2.public, revoke_main=True)
        with self.assertRaisesRegex(ValueError, "--main-pub: not a minisign public key"):
            r.index_rotate(self.repo.index, self.repo.path, "RWnope")
        r.index_rotate(self.repo.index, self.repo.path, MAIN2.public)
        with self.assertRaisesRegex(ValueError, "keys-2.json already exists and is not signed yet"):
            r.index_rotate(self.repo.index, self.repo.path, MAIN2.public)


def minisign_secret_key(encrypted=True):
    raw = b"Ed" + (b"Sc" if encrypted else b"\0\0") + b"B2" + bytes(152)
    return "untrusted comment: minisign encrypted secret key\n" + base64.b64encode(raw).decode() + "\n"


class MinisignSignerTests(unittest.TestCase):
    def signer(self, key=None, password="correct horse", returncode=0, stderr=""):
        seen = {}

        def runner(command, **kw):
            secret = Path(command[command.index("-s") + 1])
            seen.update(command=command, input=kw["input"], env=kw["env"], key=secret.read_text(),
                        mode=stat.S_IMODE(secret.stat().st_mode), secret=secret)
            return subprocess.CompletedProcess(command, returncode, "", stderr)

        env = {"RAB_MINISIGN_KEY": minisign_secret_key() if key is None else key, "RAB_MINISIGN_PASSWORD": password}
        return r.MinisignSigner(env=env, runner=runner), seen

    def test_the_key_goes_to_a_private_file_the_password_to_stdin_and_neither_to_argv(self):
        signer, seen = self.signer(key="\r\n" + minisign_secret_key().replace("\n", "\r\n") + "\r\n")
        signer.sign("index.json", "index.json.minisig", "acme-plugins index serial=4")
        self.assertEqual(seen["command"][:2], ["minisign", "-S"])
        self.assertEqual(seen["command"][-2:], ["-t", "acme-plugins index serial=4"])
        self.assertEqual(seen["mode"], 0o600)
        self.assertEqual(seen["key"], minisign_secret_key())
        self.assertFalse(seen["secret"].exists(), "the key file is removed")
        self.assertEqual(seen["input"], "correct horse\n")
        self.assertNotIn("correct horse", " ".join(seen["command"]))
        self.assertNotIn("RAB_MINISIGN_KEY", seen["env"])

    def test_a_key_without_its_comment_line_is_accepted(self):
        signer, seen = self.signer(key=minisign_secret_key().split("\n")[1])
        signer.sign("i", "s", "c")
        self.assertTrue(seen["key"].startswith("untrusted comment:"))

    def test_refusals_describe_the_shape_never_the_key(self):
        key = minisign_secret_key()
        cases = [(MAIN1.pub_file(), "is not a minisign secret key: 2 non-empty line(s), comment line present, "
                                    "1 key line(s) of [56] characters"),
                 (minisign_secret_key(encrypted=False), "not encrypted with a password"),
                 ("", "RAB_MINISIGN_KEY is not set")]
        for given, message in cases:
            with self.subTest(message):
                signer, _ = self.signer(key=given)
                with self.assertRaises(RuntimeError) as caught:
                    signer.sign("i", "s", "c")
                self.assertIn(message, str(caught.exception))
                self.assertNotIn(key.split("\n")[1][:40], str(caught.exception))
        signer, _ = self.signer(password="")
        with self.assertRaisesRegex(RuntimeError, "RAB_MINISIGN_PASSWORD is not set"):
            signer.sign("i", "s", "c")

    def test_a_wrong_password_is_reported_without_it(self):
        signer, _ = self.signer(returncode=2, stderr="Password: Wrong password for that key (correct horse)\n")
        with self.assertRaises(RuntimeError) as caught:
            signer.sign("i", "s", "c")
        self.assertIn("Wrong password for that key (***)", str(caught.exception))
        self.assertNotIn("correct horse", str(caught.exception))

    def test_real_minisign_when_installed(self):
        if not shutil.which("minisign"):
            self.skipTest("minisign is not installed")
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        subprocess.run(["minisign", "-G", "-p", work / "k.pub", "-s", work / "k.key"], input="pw\npw\n",
                       text=True, check=True, capture_output=True)
        (work / "f").write_text("data")
        signer = r.MinisignSigner(env={"RAB_MINISIGN_KEY": (work / "k.key").read_text(),
                                       "RAB_MINISIGN_PASSWORD": "pw"})
        signer.sign(work / "f", work / "f.minisig", "acme index serial=1")
        self.assertEqual(r.minisign_verify((work / "k.pub").read_text(), b"data", (work / "f.minisig").read_text(),
                                           "acme index serial=1"), "acme index serial=1")


class FakeGitHub:
    """Recorded responses by (method, path); every call is kept."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        answer = self.routes.get((method, path))
        if answer is None:
            raise AssertionError(f"unexpected {method} {path}")
        status, data = answer(body) if callable(answer) else answer
        return status, json.loads(json.dumps(data))


REPO = "buchochelliq-labs/rs-rich-marketplace"
RUNS = f"repos/{REPO}/actions/workflows/7001/runs"


def run_routes(cancel=(202, GITHUB["cancelled"])):
    routes = {("GET", f"repos/{REPO}/actions/runs/103"): (200, GITHUB["run"])}
    for state in r.STALE_RUN_STATES:
        found = GITHUB.get(state, GITHUB["none"])
        routes[("GET", f"{RUNS}?status={state}&per_page=100&page=1")] = (200, found)
    for run_id in (101, 102, 104):
        routes[("POST", f"repos/{REPO}/actions/runs/{run_id}/cancel")] = cancel
    return routes


class CancelStale(unittest.TestCase):
    def test_older_waiting_and_queued_runs_are_cancelled_newer_ones_kept(self):
        gh = FakeGitHub(run_routes())
        cancelled, refused, lines = r.cancel_stale(gh, REPO, 103)
        self.assertEqual((cancelled, refused), ([101, 102], []))
        self.assertNotIn(("POST", f"repos/{REPO}/actions/runs/104/cancel", None), gh.calls)
        self.assertIn("cancelled run 101 (waiting, schedule, started 2026-11-02T06:17:11Z, "
                      "https://github.com/buchochelliq-labs/rs-rich-marketplace/actions/runs/101)", lines)

    def test_a_token_that_cannot_cancel_is_reported_with_the_fix(self):
        gh = FakeGitHub(run_routes(cancel=(403, GITHUB["not_accessible"])))
        cancelled, refused, lines = r.cancel_stale(gh, REPO, 103)
        self.assertEqual((cancelled, refused), ([], [101, 102]))
        self.assertIn("could not cancel run 101", lines[0])
        self.assertIn("HTTP 403 Resource not accessible by integration", lines[0])
        self.assertIn("Give the job `permissions: actions: write`", lines[-1])

    def test_a_run_that_finished_meanwhile_and_no_stale_runs(self):
        gh = FakeGitHub(run_routes(cancel=(409, GITHUB["already_completed"])))
        self.assertEqual(r.cancel_stale(gh, REPO, 103)[:2], ([], []))
        quiet = {k: ((200, GITHUB["none"]) if k[0] == "GET" and "status=" in k[1] else v)
                 for k, v in run_routes().items()}
        self.assertEqual(r.cancel_stale(FakeGitHub(quiet), REPO, 103)[2],
                         ["no older run of this workflow is waiting or queued (this is run 103)"])

    def test_the_command_warns_but_does_not_fail_the_job(self):
        gh = FakeGitHub(run_routes(cancel=(403, GITHUB["not_accessible"])))
        out = Path(self.enterContext(tempfile.TemporaryDirectory())) / "out"
        env = {"GITHUB_REPOSITORY": REPO, "GITHUB_RUN_ID": "103", "GITHUB_OUTPUT": str(out), "GITHUB_ACTIONS": "true"}
        with mock.patch.dict(os.environ, env), mock.patch("sys.stderr") as err, mock.patch("sys.stdout"):
            code = r.index_main(r_args("cancel-stale", run_id=None), gh=gh, base=".")
        self.assertEqual(code, 0)
        self.assertIn("cancelled=0\nrefused=2\n", out.read_text())
        self.assertIn("::warning::", "".join(c.args[0] for c in err.write.call_args_list))


def r_args(command, **values):
    import argparse
    return argparse.Namespace(index=command, **values)


class Alert(unittest.TestCase):
    """The live index decides; one issue is opened, updated, then closed."""

    def setUp(self):
        self.repo = Repo(self)
        self.repo.write("index.json", '{"schema_version": 1, "listings": {}}')
        self.repo.sign()
        self.served = {}
        self.serve()
        self.issues = list(GITHUB["issues"])
        self.gh = FakeGitHub({
            ("GET", f"repos/{REPO}/issues?state=open&per_page=100&page=1"): lambda _: (200, self.issues),
            ("POST", f"repos/{REPO}/issues"): self.create,
            ("PATCH", f"repos/{REPO}/issues/40"): self.patch,
            ("POST", f"repos/{REPO}/issues/40/comments"): lambda body: (201, GITHUB["comment_created"]),
        })

    def serve(self):
        self.served = {"https://plugins.example.org/index.json": (self.repo.path / "index.json").read_bytes(),
                       "https://plugins.example.org/index.json.minisig":
                           (self.repo.path / "index.json.minisig").read_bytes()}

    def fetch(self, url):
        if url not in self.served:
            raise OSError(f"HTTP Error 404: Not Found ({url})")
        return self.served[url]

    def create(self, body):
        self.issues.append({**GITHUB["issue_created"], **body})
        return 201, GITHUB["issue_created"]

    def patch(self, body):
        issue = next(i for i in self.issues if i["number"] == 40)
        issue.update(body)
        if body.get("state") == "closed":
            self.issues.remove(issue)
            return 200, GITHUB["issue_closed"]
        return 200, GITHUB["issue_updated"]

    def alert(self, now):
        return r.index_alert(self.repo.index, self.repo.path, self.gh, REPO, self.fetch, now)

    def test_nothing_while_the_live_index_is_fresh(self):
        self.assertEqual(self.alert(NOV_1 + 20 * DAY), ("ok", None))
        self.assertEqual([c[0] for c in self.gh.calls], ["GET"])

    def test_opened_within_warn_before_then_updated_then_closed_by_a_fresh_index(self):
        self.assertEqual(self.alert(NOV_1 + 24 * DAY), ("opened", None))
        issue = self.issues[-1]
        self.assertEqual(issue["title"], "Signed index plugins expires in 6d 0h")
        self.assertIn("<!-- rab-index-alert: plugins -->", issue["body"])
        self.assertIn("- serial: 1", issue["body"])
        self.assertIn("`plugins-signing` environment", issue["body"])
        self.assertEqual(self.alert(NOV_1 + 24 * DAY), ("unchanged", None))
        self.assertEqual(self.alert(NOV_1 + 25 * DAY), ("updated", None))
        self.assertEqual(issue["title"], "Signed index plugins expires in 5d 0h")
        # Expired: still the one issue, and the problem is reported.
        action, problem = self.alert(NOV_1 + 31 * DAY)
        self.assertEqual((action, problem), ("updated", "it expired 1d 0h ago"))
        self.assertEqual(issue["title"], "Signed index plugins: it expired 1d 0h ago")
        self.assertEqual(sum("rab-index-alert" in (i.get("body") or "") for i in self.issues), 1)
        # Signed and deployed: the issue is closed with a note.
        self.repo.sign(now=NOV_1 + 31 * DAY)
        self.serve()
        self.assertEqual(self.alert(NOV_1 + 31 * DAY + datetime.timedelta(hours=1)), ("closed", None))
        comment = next(c for c in self.gh.calls if c[1].endswith("/comments"))
        self.assertIn("A fresh index is live: plugins: serial 2", comment[2]["body"])
        self.assertEqual(self.gh.calls[-1], ("PATCH", f"repos/{REPO}/issues/40",
                                             {"state": "closed", "state_reason": "completed"}))
        self.assertEqual(self.alert(NOV_1 + 32 * DAY), ("ok", None))

    def test_a_live_index_that_does_not_verify_or_cannot_be_fetched(self):
        self.served["https://plugins.example.org/index.json"] += b" "
        action, problem = self.alert(NOV_1 + DAY)
        self.assertEqual(action, "opened")
        self.assertIn("it does not verify: https://plugins.example.org/index.json: the signature", problem)
        self.assertEqual(self.issues[-1]["title"], "Signed index plugins: it does not verify")
        del self.served["https://plugins.example.org/index.json.minisig"]
        action, problem = self.alert(NOV_1 + DAY)
        self.assertEqual(action, "updated")
        self.assertIn("could not fetch", problem)
        self.assertEqual(self.issues[-1]["title"], "Signed index plugins: it cannot be fetched")

    def test_a_stale_deploy_is_named(self):
        self.repo.sign(now=NOV_1 + 24 * DAY)  # committed serial 2; the site still serves 1
        self.alert(NOV_1 + 24 * DAY)
        self.assertIn("serial 2 is committed but the site serves 1", self.issues[-1]["body"])

    def test_a_token_without_issues_write_is_named(self):
        self.gh.routes[("POST", f"repos/{REPO}/issues")] = (403, GITHUB["not_accessible"])
        with self.assertRaisesRegex(RuntimeError, r"cannot open .*HTTP 403 Resource not accessible by integration "
                                                  r"\(give the job `permissions: issues: write`\)"):
            self.alert(NOV_1 + 24 * DAY)

    def test_the_command_fails_when_the_live_index_cannot_be_trusted(self):
        env = {"GITHUB_REPOSITORY": REPO, "GITHUB_OUTPUT": os.devnull}
        with mock.patch.dict(os.environ, env), mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            self.assertEqual(r.index_main(r_args("alert", name=None), gh=self.gh, fetch=self.fetch,
                                          now=NOV_1 + 24 * DAY, base=self.repo.path), 0)
            self.assertEqual(r.index_main(r_args("alert", name=None), gh=self.gh, fetch=self.fetch,
                                          now=NOV_1 + 31 * DAY, base=self.repo.path), 1)


class Commands(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self)
        self.repo.write("index.json", '{"schema_version": 1, "listings": {}}')
        self.repo.sign()

    def run_index(self, *argv, now=NOV_1 + DAY, **kw):
        import argparse
        import contextlib
        import io
        parser = argparse.ArgumentParser()
        r.index_parser(parser.add_subparsers(dest="command"))
        out, err = io.StringIO(), io.StringIO()
        output = Path(self.enterContext(tempfile.TemporaryDirectory())) / "github-output"
        with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = r.index_main(parser.parse_args(["index", *argv]), now=now, base=self.repo.path, **kw)
        return code, out.getvalue(), err.getvalue(), output.read_text() if output.exists() else ""

    def test_check_verify_status_and_due(self):
        code, out, _, _ = self.run_index("check")
        self.assertEqual(code, 0)
        self.assertIn(f"keys generation 1 (root): main {MAIN1.id}", out)
        self.assertIn("plugins: serial 1, signed 2026-11-01T21:57:23Z", out)
        self.assertEqual(self.run_index("verify")[0], 0)
        self.assertEqual(self.run_index("verify", now=NOV_1 + 30 * DAY)[0], 1)
        code, out, _, _ = self.run_index("status", fetch=lambda url: (_ for _ in ()).throw(OSError("offline")))
        self.assertEqual(code, 0)
        self.assertIn("live (https://plugins.example.org/index.json): plugins: could not fetch", out)
        self.assertIn("due: no:", out)
        self.assertEqual(self.run_index("due", now=NOV_1 + 8 * DAY)[3], "due=true\n")
        self.assertEqual(self.run_index("due")[3], "due=false\n")
        self.assertEqual(self.run_index("due", "--force")[3], "due=true\n")

    def test_sign_writes_its_outputs(self):
        with mock.patch.dict(r.SIGNERS, {"minisign": lambda: FakeSigner(MAIN1)}):
            code, out, _, output = self.run_index("sign", "--name", "plugins")
        self.assertEqual(code, 0)
        self.assertEqual(output, "serial=2\nfile=index.json\nsignature=index.json.minisig\n")

    def test_an_unknown_name_and_a_broken_chain_are_errors(self):
        code, _, err, _ = self.run_index("check", "--name", "nope")
        self.assertEqual((code, err), (1, "error: rab.yml declares no index 'nope' (it has plugins)\n"))
        self.repo.write("keys/keys-2.json", keys_json(2, MAIN2, BACKUP1))
        code, _, err, _ = self.run_index("check")
        self.assertEqual(code, 1)
        self.assertIn("keys-2.json.backup.minisig is missing", err)

    def test_deploy_calls_the_sites_hook(self):
        self.assertEqual(r.index_deploy(self.repo.index, self.repo.path), [])
        index = r.Index(**{**self.repo.index.__dict__, "deploy": ("www", "docs")})
        calls = []
        lines = r.index_deploy(index, self.repo.path, lambda name, base: calls.append((name, base)) or [name])
        self.assertEqual((lines, calls), (["www", "docs"], [("www", self.repo.path), ("docs", self.repo.path)]))
        self.assertIs(r.SITE_DEPLOY, r.deploy_index_site)

    def test_without_sites_support_deploy_says_so(self):
        index = r.Index(**{**self.repo.index.__dict__, "deploy": ("www",)})
        with mock.patch.dict(r.__dict__), self.assertRaisesRegex(RuntimeError, "no sites: support"):
            r.__dict__.pop("deploy_site", None)
            r.index_deploy(index, self.repo.path)

    def test_each_target_through_deploy_site_and_pages_left_to_its_workflow(self):
        site = mock.Mock(targets=({"kind": "cloudflare", "project": "mp"}, {"kind": "github-pages"}))
        site.name = "www"
        deployed = []
        fakes = {"find_site": lambda read, name: site if name == "www" else None,
                 "target_name": lambda target: target.get("name") or target["kind"],
                 "deploy_site": lambda s, target, base: deployed.append((s, target, base)) or "https://mp.example/"}
        with mock.patch.dict(r.__dict__, fakes):
            lines = r.deploy_index_site("www", self.repo.path)
        self.assertEqual(deployed, [(site, site.targets[0], self.repo.path)])
        self.assertEqual(lines[0], "site www (cloudflare): deployed, served at https://mp.example/")
        self.assertIn("site www (github-pages): GitHub Pages deploys from its own workflow", lines[1])

class Kit(unittest.TestCase):
    def test_install_ships_the_action_and_the_template_only_with_indexes(self):
        for config, expected in (("indexes:\n  - {name: a, file: i.json, keys: k}\n", True), (None, False)):
            with self.subTest(indexes=expected), tempfile.TemporaryDirectory() as d:
                repo = Path(d)
                subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
                if config:
                    (repo / "rab.yml").write_text(config)
                with mock.patch("sys.stdout"):
                    written = r.install(repo)
                self.assertIn(".github/rab/sign-index/action.yml", written)
                self.assertEqual(".github/workflows/sign-index.yml" in written, expected)
                self.assertEqual(r.vendored(repo), [])

    def test_the_template_keeps_least_privilege(self):
        import yaml
        workflow = yaml.safe_load((KIT / "templates" / "sign-index.yml").read_text())
        jobs = workflow["jobs"]
        self.assertEqual(workflow["permissions"], {})
        self.assertEqual(jobs["due"]["permissions"], {"contents": "read", "actions": "write"})
        self.assertNotIn("environment", jobs["due"])
        self.assertEqual(jobs["sign"]["permissions"], {"contents": "read"})
        self.assertEqual(jobs["sign"]["environment"], "index-signing")
        self.assertEqual(jobs["sign"]["concurrency"], {"group": "sign-index", "cancel-in-progress": False})
        self.assertEqual(jobs["alert"]["permissions"], {"contents": "read", "issues": "write"})
        self.assertNotIn("secrets.", json.dumps(jobs["due"]) + json.dumps(jobs["alert"]))
        triggers = workflow[True]  # YAML 1.1 reads `on` as true
        self.assertEqual(set(triggers), {"push", "schedule", "workflow_dispatch"})

    def test_the_action_passes_secrets_only_through_the_environment(self):
        import yaml
        action = yaml.safe_load((KIT / "sign-index" / "action.yml").read_text())
        for step in action["runs"]["steps"]:
            self.assertNotIn("inputs.minisign", step.get("run", ""))
            self.assertNotIn("inputs.push-token", step.get("run", ""))
        sign = next(s for s in action["runs"]["steps"] if s.get("id") == "sign")
        self.assertEqual(sign["env"]["RAB_MINISIGN_KEY"], "${{ inputs.minisign-key }}")
        self.assertIn("index sign", sign["run"])

    def test_an_app_s_commit_is_its_bot_user_s_with_the_id_looked_up(self):
        import yaml
        action = yaml.safe_load((KIT / "sign-index" / "action.yml").read_text())
        push = next(s for s in action["runs"]["steps"] if s.get("id") == "push")["run"]
        self.assertIn('gh api "/users/${bot}" --jq .id', push)
        self.assertIn('COMMITTER_EMAIL="${bot_id}+${bot}@users.noreply.github.com"', push)
        template = yaml.safe_load((KIT / "templates" / "sign-index.yml").read_text())
        step = next(s for s in template["jobs"]["sign"]["steps"] if s.get("uses") == "./.github/rab/sign-index")
        self.assertEqual(step["with"]["app-slug"], "${{ steps.app-token.outputs.app-slug }}")
        self.assertNotIn("committer-email", step["with"])


if __name__ == "__main__":
    unittest.main()
