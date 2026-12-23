#!/usr/bin/env python3
"""Sign one Release run's Windows app and installer, from the maintainer's Mac.

    python3 scripts/sign_windows.py --check     # does the login reach our certificate? Signs nothing we publish
    python3 scripts/sign_windows.py RUN_ID

The certificate's key stays in Certum's SimplySign cloud. The maintainer logs in to SimplySign Desktop with the
one-time code from their phone, when this script says so, and then tells the script (Enter, or a file it names). The
script never asks for, sees or stores the code, and does not look for the login before it is told. While
they are logged in, the key is reachable as a PKCS#11 token, so log out as soon as this script says so.

The Release run builds everything. It offers the app's .exe, waits, packs it into the .msi, offers that, and waits
again. This script downloads each file, signs it and sends back only the signature, on the branch
signing/RUN-ATTEMPT. The run attaches it to the file it built itself: a signature fits no other bytes. The script
waits for the run to end and deletes that branch.

Needs: brew install jsign osslsigncode; brew install --cask simplysign
"""
import argparse
import base64
import json
import os
import re
import select
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIBRARY = "/usr/local/lib/libSimplySignPKCS.dylib"
INTERMEDIATE = HERE / "certum-code-signing-2021-ca.pem"
TIMESTAMP = "http://time.certum.pl/"
KEYTOOLS = ("/opt/homebrew/opt/openjdk@21/bin/keytool", "/usr/local/opt/openjdk@21/bin/keytool",
            "/opt/homebrew/opt/openjdk/bin/keytool", "/usr/local/opt/openjdk/bin/keytool")
WAIT = 90 * 60


def run(*args, **kw):
    done = subprocess.run([str(a) for a in args], capture_output=True, text=True, **kw)
    if done.returncode:
        raise RuntimeError(f"{args[0]}: {(done.stderr or done.stdout).strip()[-600:]}")
    return done.stdout


def gh(path, *args):
    out = run("gh", "api", path, *args)
    return json.loads(out) if out.strip() else None


def approved_run(repo, run_id):
    """Only a Release run of a commit that is on main may be signed."""
    info = gh(f"repos/{repo}/actions/runs/{run_id}")
    if info["path"].split("@")[0] != ".github/workflows/release.yml" or info["head_repository"]["full_name"] != repo:
        raise RuntimeError("Not a run of this repository's Release workflow")
    if gh(f"repos/{repo}/compare/main...{info['head_sha']}")["status"] not in ("identical", "behind"):
        raise RuntimeError("The run's commit is not on main")
    return info


class NotLoggedIn(RuntimeError):
    pass


# What Java says when the library itself is the problem: logging in would not help.
UNLOADABLE = re.compile(r"incompatible architecture|dlopen|UnsatisfiedLinkError", re.I)


class Token:
    """The certificate named `signer` on the PKCS#11 token, and jsign's way to its key."""

    def __init__(self, folder, signer, library, pin):
        self.config, self.pin, self.signer = folder / "pkcs11.cfg", pin, signer
        self.keytool = next((k for k in KEYTOOLS if Path(k).exists()), None)
        if not self.keytool:
            raise RuntimeError("Java not found: brew install jsign")
        for slot in range(4):
            self.config.write_text(f"name = Signing\nlibrary = {library}\nslotListIndex = {slot}\n")
            for alias in self.aliases():
                pem = self.java("-exportcert", "-rfc", "-alias", alias)
                (folder / "leaf.pem").write_text(pem)
                if self.common_name(folder / "leaf.pem") == signer:
                    self.alias, self.chain = alias, folder / "chain.pem"
                    self.chain.write_text(self.with_issuer(folder / "leaf.pem", pem))
                    return
        raise NotLoggedIn(f"No certificate of '{signer}' is available")

    def command(self, *args):
        return (self.keytool, *args, "-keystore", "NONE", "-storetype", "PKCS11", "-storepass", self.pin,
                "-addprovider", "SunPKCS11", "-providerArg", self.config)

    def java(self, *args):
        return run(*self.command(*args), stdin=subprocess.DEVNULL)

    def aliases(self):
        """One call per slot: every call presents the PIN, and a card locks after a few wrong ones."""
        done = subprocess.run([str(a) for a in self.command("-list", "-v")], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if not done.returncode:
            entries = re.findall(r"^Alias name: (.+)\n(?:.*\n)*?Entry type: (\w+)", done.stdout, re.M)
            return [alias for alias, kind in entries if kind == "PrivateKeyEntry"]
        causes = re.findall(r"^Caused by: (.+)", done.stdout + done.stderr, re.M)       # keytool names the cause only with -v
        if any("CKR_PIN" in cause for cause in causes):
            raise RuntimeError(f"The card refused the PIN, so nothing more was tried. Find out if it has its own PIN: {causes[-1][:200]}")
        if any(UNLOADABLE.search(cause) for cause in causes):
            raise RuntimeError(f"Java cannot load the certificate library, and logging in will not help: {causes[-1][:400]}")
        return []                               # no such slot, or nobody is logged in

    @staticmethod
    def field(pem, option):
        return run("openssl", "x509", "-in", pem, "-noout", option, "-nameopt", "multiline,utf8,-esc_msb")

    def common_name(self, pem):
        found = re.search(r"commonName\s*= (.+)", self.field(pem, "-subject"))
        return found and found[1].strip()

    def with_issuer(self, leaf, pem):
        issuer, subject = self.field(leaf, "-issuer"), self.field(leaf, "-subject")
        if issuer.split("\n")[1:] == subject.split("\n")[1:]:
            return pem                          # self-signed: a rehearsal
        if issuer.split("\n")[1:] != self.field(INTERMEDIATE, "-subject").split("\n")[1:]:
            raise RuntimeError(f"The certificate's issuer is not the one in {INTERMEDIATE.name}; add the new one")
        return pem + INTERMEDIATE.read_text()

    def sign(self, file, *extra):
        run("jsign", "--storetype", "PKCS11", "--keystore", self.config, "--storepass", self.pin, "--alias", self.alias,
            "--certfile", self.chain, "--alg", "SHA-256", *extra, file,
            env={**os.environ, "JAVA_HOME": str(Path(self.keytool).parents[1])})      # the Java that listed the certificate

    def probe(self, folder):
        """The token stays listed after the session ends, so make the key answer before a real file is touched."""
        probe = folder / "probe.ps1"
        probe.write_text("'probe'\n")
        try:
            self.sign(probe)
        except RuntimeError as error:
            if "CKR_PIN" in str(error):
                raise RuntimeError(f"The card refused the PIN, so nothing more was tried: {error}")
            raise NotLoggedIn(f"The certificate is listed, but its key does not answer: {error}")


def connected(folder, deadline):
    """Wait for the maintainer to say they are logged in: Enter in this terminal, or the file named here."""
    signal = folder / "connected"
    signal.unlink(missing_ok=True)
    keys = sys.stdin is not None and sys.stdin.isatty()
    print(f"    Then {'press Enter here, or ' if keys else ''}run: touch {signal}", flush=True)
    while not signal.exists():
        if time.time() > deadline:
            raise RuntimeError("Nobody said they were logged in")
        if keys and select.select([sys.stdin], [], [], 0)[0]:
            if sys.stdin.readline():
                return
            keys = False                        # the terminal was closed; the file still works
        time.sleep(1)


def log_in(folder, signer, library, pin, deadline):
    """Look for the certificate only after the maintainer says so, once each time: while nobody is logged in, every
    look makes SimplySign Desktop open its login window over whatever they are doing."""
    why = ""
    while True:
        print(f"\a>>> In SimplySign Desktop's menu, choose \"Connect with cloud\" and log in.{why}", flush=True)
        connected(folder, deadline)
        try:
            token = Token(folder, signer, library, pin)
            token.probe(folder)
        except NotLoggedIn as error:
            why = f" The last look did not find it: {str(error)[:300]}"
            continue
        until = run("openssl", "x509", "-in", folder / "leaf.pem", "-noout", "-enddate").strip().split("=")[1]
        print(f"The certificate of {signer} answers. Valid until {until}.", flush=True)
        return token


def download(repo, run_id, name, folder, deadline):
    while time.time() < deadline:
        state = gh(f"repos/{repo}/actions/runs/{run_id}")
        found = [a for a in gh(f"repos/{repo}/actions/runs/{run_id}/artifacts?name={name}")["artifacts"] if not a["expired"]]
        if found:
            run("gh", "run", "download", run_id, "--repo", repo, "--name", name, "--dir", folder)
            files = [f for f in folder.rglob("*") if f.is_file()]
            if len(files) != 1:
                raise RuntimeError(f"Expected one file in {name}")
            return files[0]
        if state["status"] == "completed":
            raise RuntimeError(f"The run ended ({state['conclusion']}) without offering {name}")
        time.sleep(15)
    raise RuntimeError(f"Gave up waiting for {name}")


def deliver(repo, branch, base, name, signature):
    if not any(r["ref"] == f"refs/heads/{branch}" for r in gh(f"repos/{repo}/git/matching-refs/heads/{branch}")):
        gh(f"repos/{repo}/git/refs", "-f", f"ref=refs/heads/{branch}", "-f", f"sha={base}")
    gh(f"repos/{repo}/contents/{name}", "-X", "PUT", "-f", f"message=Signature: {name}", "-f", f"branch={branch}",
       "-f", "content=" + base64.b64encode(signature.read_bytes()).decode())


def finished(repo, run_id, deadline):
    while time.time() < deadline:
        try:
            state = gh(f"repos/{repo}/actions/runs/{run_id}")
            if state["status"] == "completed":
                return state["conclusion"]
        except RuntimeError:                    # the network, for a moment
            pass
        time.sleep(20)
    return "not yet; look at it on GitHub"


def forget(repo, branch):
    if any(r["ref"] == f"refs/heads/{branch}" for r in gh(f"repos/{repo}/git/matching-refs/heads/{branch}")):
        gh(f"repos/{repo}/git/refs/heads/{branch}", "-X", "DELETE")
        print(f"Deleted the branch {branch}.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_id", nargs="?")
    parser.add_argument("--check", action="store_true", help="only check that the login reaches the certificate")
    parser.add_argument("--signer", help="with --check: the name on the certificate, before WINDOWS_SIGNER is set")
    parser.add_argument("--repo", default=None)
    rehearsal = parser.add_argument_group("rehearsal with a throwaway certificate")
    rehearsal.add_argument("--rehearse-library", help="another PKCS#11 library, for example SoftHSM's")
    rehearsal.add_argument("--rehearse-signer")
    rehearsal.add_argument("--rehearse-pin", default="")
    a = parser.parse_args()
    rehearse = bool(a.rehearse_library)
    if rehearse != bool(a.rehearse_signer):
        parser.error("a rehearsal needs both --rehearse-library and --rehearse-signer")
    if bool(a.run_id) == a.check:
        parser.error("give a RUN_ID, or --check")
    if a.signer and not a.check:
        parser.error("--signer is only for --check; a run is signed as WINDOWS_SIGNER")
    library = a.rehearse_library or LIBRARY
    if not Path(library).exists():
        raise RuntimeError("SimplySign Desktop is not installed: brew install --cask simplysign")
    repo = a.repo or run("gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner", cwd=HERE).strip()
    signer = a.rehearse_signer or a.signer or run("gh", "variable", "get", "WINDOWS_SIGNER", "--repo", repo).strip()
    deadline = time.time() + WAIT
    if a.check:
        with tempfile.TemporaryDirectory(prefix="heocr-sign-") as tmp:
            log_in(Path(tmp), signer, library, a.rehearse_pin, time.time() + 15 * 60)
        return
    info = gh(f"repos/{repo}/actions/runs/{a.run_id}") if rehearse else approved_run(repo, a.run_id)
    tag = f"{info['id']}-{info['run_attempt']}"
    branch = f"signing/{tag}"
    print(f"{repo}\n  run     {info['html_url']}\n  commit  {info['head_sha']}  {info['display_title']}\n  signer  {signer}", flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix="heocr-sign-") as tmp:
            tmp = Path(tmp)
            token = None
            for kind in ("exe", "msi"):
                print(f"Waiting for the {kind} …", flush=True)
                folder = tmp / kind
                folder.mkdir()
                file = download(repo, a.run_id, f"to-sign-{kind}-{tag}", folder, deadline)
                if file.suffix.lower() != f".{kind}":
                    raise RuntimeError(f"Expected an .{kind}, got {file.name}")
                token = token or log_in(tmp, signer, library, a.rehearse_pin, deadline)
                token.sign(file, "--tsaurl", TIMESTAMP, "--tsmode", "RFC3161", "--detached")
                deliver(repo, branch, info["head_sha"], f"{kind}.sig", file.with_name(file.name + ".sig"))
                print(f"Signed {file.name}", flush=True)
        print("\a>>> Both signatures are sent. In SimplySign Desktop's menu, choose \"Disconnect from cloud\".", flush=True)
        print(f"The run ended: {finished(repo, a.run_id, time.time() + WAIT)}", flush=True)
    finally:                                    # also after a failure: the same command then starts afresh
        forget(repo, branch)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(f"Not signed: {error}")
